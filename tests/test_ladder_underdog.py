"""Stake ladder (size follows an arm's measured CLV) and the underdog arm
(the touch, side priced under 0.35, $0.50, its own fixed budget)."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from sportsbot.bot.executor import Executor
from sportsbot.bot.ladder import LadderConfig, arm_stake, step_below
from sportsbot.bot.portfolio import (AllocationConfig, ArmSetting, allocate_arms,
                                     arm_of_intent, load_allocation, running_arms_for)
from sportsbot.bot.touch import TouchConfig, evaluate_touch
from sportsbot.core.types import BookLevel, Exchange, MarketInfo, MarketQuote, Side, Sport
from sportsbot.data.store import Store
from sportsbot.exchanges.paper import PaperExchange

# the real clock: the runner reads its own, and a fixed date here made three tests fail from the moment it passed
NOW = datetime.now(timezone.utc).replace(microsecond=0)
NO_FEE = lambda price, market_id="": 0.0  # noqa: E731
EMPTY = {"total": 0.0, "by_sport": {}, "by_market": {}, "open_positions": 0}
ON = LadderConfig(enabled=True, max_stake=8.0)


def _ev(n, mean=0.01, lo=0.002, pnl=1.0):
    return {"n_clv": n, "mean_clv": mean, "clv_lo": lo, "pnl": pnl}


def _market(**kw):
    d = dict(exchange=Exchange.POLYMARKET_US, market_id="m1", yes_token_id="t1", no_token_id="t2",
             slug="tor-mtl", sport=Sport.HOCKEY, home="Toronto Maple Leafs",
             away="Montreal Canadiens", start_time=NOW + timedelta(hours=3))
    d.update(kw)
    return MarketInfo(**d)


def _quote(bid, ask, mid="m1"):
    return MarketQuote(market_id=mid, bid=bid, ask=ask, ts=NOW,
                       bids=[BookLevel(price=bid, size=500.0)],
                       asks=[BookLevel(price=ask, size=500.0)])


# ---------------------------------------------------------------- ladder
def test_ladder_off_or_young_record_keeps_the_base_stake():
    assert arm_stake(1.0, _ev(1000), None, LadderConfig(enabled=False))[0] == 1.0
    stake, state, why = arm_stake(1.0, _ev(199), None, ON)
    assert (stake, state) == (1.0, "base") and "199/200" in why


def test_ladder_steps_up_only_with_graded_fills_and_a_positive_lower_bound():
    assert arm_stake(1.0, _ev(200), None, ON)[:2] == (2.0, "up")
    assert arm_stake(1.0, _ev(299), None, ON)[0] == 2.0
    assert arm_stake(1.0, _ev(300), None, ON)[0] == 3.0
    assert arm_stake(1.0, _ev(450), None, ON)[0] == 5.0
    assert arm_stake(1.0, _ev(650), None, ON)[0] == 7.0
    assert arm_stake(1.0, _ev(5000), None, ON)[0] == 8.0
    # the ceiling binds; no ceiling = never above base
    assert arm_stake(1.0, _ev(5000), None, LadderConfig(enabled=True, max_stake=3.0))[0] == 3.0
    assert arm_stake(1.0, _ev(5000), None, LadderConfig(enabled=True))[0] == 1.0


def test_ladder_only_steps_down_when_the_evidence_weakens():
    # lower bound at or below zero -> one step under base
    assert arm_stake(1.0, _ev(500, lo=0.0), None, ON)[:2] == (0.5, "down")
    assert arm_stake(0.5, _ev(500, lo=-0.01), None, ON)[:2] == (0.25, "down")
    # mean CLV not positive -> off
    assert arm_stake(1.0, _ev(500, mean=-0.001, lo=-0.01), None, ON)[:2] == (0.0, "off")
    # the recent window turning negative steps down even on a good record
    recent = {"n_clv": 120, "mean_clv": -0.002}
    assert arm_stake(1.0, _ev(900), recent, ON)[:2] == (0.5, "down")
    # a recent window too short to read does not
    assert arm_stake(1.0, _ev(900), {"n_clv": 10, "mean_clv": -0.5}, ON)[0] == 8.0
    # positive CLV that has not paid yet holds at base
    assert arm_stake(1.0, _ev(900, pnl=-3.0), None, ON)[:2] == (1.0, "base")


def test_ladder_never_goes_below_its_lowest_step_by_rounding():
    assert step_below(0.25, ON.steps) == 0.0
    assert step_below(1.0, ON.steps) == 0.5


def test_ladder_config_parses_and_validates():
    c = LadderConfig.from_cfg({"ladder": {"enabled": True, "max_stake": 8}})
    assert c.enabled and c.max_stake == 8.0 and c.steps[-1] == (8.0, 800)
    assert LadderConfig.from_cfg({}).enabled is False
    with pytest.raises(ValueError):
        LadderConfig.from_cfg({"ladder": {"steps": [{"stake": 0, "min_graded": 0}]}})


# ------------------------------------------------------------- portfolio
def test_underdog_intents_land_on_their_own_arm():
    assert arm_of_intent("hockey", "underdog join bid=0.700 ask=0.720 maker") == "hockey/underdog/maker"
    assert arm_of_intent("hockey", "touch join bid=0.44 ask=0.47 maker") == "hockey/touch/maker"


def test_allocation_reads_fixed_budgets_and_refuses_weight_plus_budget(tmp_path):
    p = tmp_path / "a.yaml"
    p.write_text("arms:\n  hockey/underdog/maker: {budget_usd: 5}\n")
    assert load_allocation(str(p)).arms["hockey/underdog/maker"].budget_usd == 5.0
    p.write_text("arms:\n  hockey/underdog/maker: {budget_usd: 5, weight: 0.1}\n")
    with pytest.raises(ValueError):
        load_allocation(str(p))


def _cfg_full():
    return {"bankroll": {"max_total_exposure": 0.5, "max_fraction_per_sport": 0.2},
            "sports": {"hockey": {"enabled": True, "signal": "touch"},
                       "football": {"enabled": True, "signal": "touch"}},
            "touch": {"enabled": True, "sports": ["hockey", "football"]},
            "underdog": {"enabled": True, "sports": ["hockey", "football"]}}


def test_underdog_budget_is_fixed_and_leaves_the_touch_learning_slices_alone():
    cfg = _cfg_full()
    running = running_arms_for(cfg)
    assert {"hockey/underdog/maker", "football/underdog/maker",
            "hockey/touch/maker", "football/touch/maker"} <= running
    alloc = AllocationConfig(learning_budget_usd=20.0, arms={
        "hockey/touch/maker": ArmSetting(learn=True),
        "football/touch/maker": ArmSetting(learn=True),
        "hockey/underdog/maker": ArmSetting(budget_usd=5.0),
        "football/underdog/maker": ArmSetting(budget_usd=5.0)})
    port = allocate_arms(200.0, cfg, alloc, [], running, mode="live",
                         priceable_sports=set(),
                         base_stakes={"hockey/underdog/maker": 0.5, "hockey/touch/maker": 1.0},
                         ladder=ON)
    b = port["arm_budget"]
    assert b["hockey/underdog/maker"] == 5.0 and b["football/underdog/maker"] == 5.0
    assert b["hockey/touch/maker"] == 10.0 and b["football/touch/maker"] == 10.0
    assert port["stake_by_arm"]["hockey/underdog/maker"]["stake"] == 0.5
    assert port["stake_by_arm"]["hockey/touch/maker"]["state"] == "base"


def test_allocation_steps_an_arm_up_on_its_own_settled_record():
    cfg = _cfg_full()
    rows = [{"arm": "hockey/touch/maker", "market_id": f"aec-nhl-g{i}-2026-12-{1 + i % 28:02d}",
             "entry_price": 0.45, "closing_price": 0.46 + (0.002 if i % 2 else -0.001),
             "pnl": 0.05, "ts": f"2026-12-{1 + i % 28:02d}T00:{i % 60:02d}:00"}
            for i in range(240)]
    port = allocate_arms(200.0, cfg, AllocationConfig(), rows, running_arms_for(cfg),
                         mode="live", base_stakes={"hockey/touch/maker": 1.0}, ladder=ON)
    s = port["stake_by_arm"]["hockey/touch/maker"]
    assert (s["stake"], s["state"]) == (2.0, "up")


# ------------------------------------------------------------- the touch
def test_underdog_block_quotes_only_the_side_priced_under_035():
    dog = TouchConfig.from_cfg({"underdog": {"enabled": True, "sports": ["hockey"]}}, block="underdog")
    assert (dog.stake_usd, dog.max_stake_per_market, dog.max_side_price, dog.prefix) == (0.5, 1.0, 0.35, "underdog")
    intent, why = evaluate_touch(_market(), _quote(0.70, 0.72), dog, EMPTY, set(), NO_FEE, now=NOW)
    assert intent.side == Side.NO and intent.price == pytest.approx(0.28)
    assert intent.size == pytest.approx(round(0.5 / 0.28, 2))
    assert why.startswith("underdog join") and why.endswith("maker")
    # a coin-flip game has no underdog side
    intent, why = evaluate_touch(_market(), _quote(0.44, 0.47), dog, EMPTY, set(), NO_FEE, now=NOW)
    assert intent is None


def test_resting_arm_respects_ladder_stake_arm_budget_and_market_cap():
    cfg = TouchConfig(enabled=True, sports=("hockey",), stake_usd=1.0)
    intent, _ = evaluate_touch(_market(), _quote(0.44, 0.47), cfg, EMPTY, set(), NO_FEE,
                               now=NOW, stake_usd=2.0, market_cap=8.0)
    assert intent.price * intent.size == pytest.approx(2.0, abs=0.01)
    assert evaluate_touch(_market(), _quote(0.44, 0.47), cfg, EMPTY, set(), NO_FEE,
                          now=NOW, stake_usd=0.0)[1].startswith("ladder")
    assert evaluate_touch(_market(), _quote(0.44, 0.47), cfg, EMPTY, set(), NO_FEE,
                          now=NOW, arm_budget=5.0, arm_used=4.5)[1].startswith("arm budget")
    held = {**EMPTY, "by_market": {"m1": 3.5}}
    assert evaluate_touch(_market(), _quote(0.44, 0.47), cfg, held, set(), NO_FEE,
                          now=NOW)[1].startswith("market cost basis")


def test_a_stepped_down_arm_only_quotes_the_side_that_shrinks_its_position():
    cfg = TouchConfig(enabled=True, sports=("hockey",), stake_usd=1.0)
    full = {**EMPTY, "by_market": {"m1": 4.0}}
    # arm off, holding 1.5 YES: quote NO only, at most 1.5 contracts, past the caps
    intent, why = evaluate_touch(_market(), _quote(0.44, 0.47), cfg, full, set(), NO_FEE,
                                 now=NOW, stake_usd=0.0, arm_budget=0.0, arm_used=4.0,
                                 reduce_side=Side.NO, reduce_contracts=1.5)
    assert intent.side == Side.NO and intent.size == 1.5 and why.startswith("touch reduce")
    assert intent.price == pytest.approx(0.53)                   # NO bid = 1 - ask: rests, never crosses
    # already resting on that side: nothing more
    assert evaluate_touch(_market(), _quote(0.44, 0.47), cfg, full, {Side.NO}, NO_FEE,
                          now=NOW, stake_usd=0.0, reduce_side=Side.NO,
                          reduce_contracts=1.5)[0] is None


# --------------------------------------------------------------- runner
def _runner(tmp_path, mode="paper"):
    from sportsbot.bot.risk import RiskConfig, RiskManager
    from sportsbot.bot.runner import Runner

    r = Runner.__new__(Runner)
    r.store = Store(str(tmp_path / "t.sqlite"))
    r.account = "sim"
    r.mode = mode
    r.cfg = {"bankroll": {"max_fraction_per_market": 0.04}}
    r.touch = TouchConfig(enabled=True, sports=("hockey",), stake_usd=1.0)
    r.underdog = TouchConfig.from_cfg({"underdog": {"enabled": True, "sports": ["hockey"]}},
                                      block="underdog")
    r.maker_fee_fn = NO_FEE
    r.executor = Executor(PaperExchange(starting_balance=100.0), r.store, mode=mode)
    r.risk = RiskManager(RiskConfig(min_minutes_before_start=10), r.store)
    return r


def _scfg():
    from sportsbot.bot.strategy import StrategyConfig
    s = StrategyConfig()
    s.sport_budget = {"hockey": 30.0}
    s.style_override = {"hockey": "maker"}
    return s


def test_runner_posts_touch_and_underdog_on_their_own_arms_and_budgets(tmp_path):
    r = _runner(tmp_path)
    r._arm_budget = {"hockey/touch/maker": 10.0, "hockey/underdog/maker": 5.0}
    r._arm_stakes = {}
    soon = datetime.now(timezone.utc) + timedelta(hours=3)
    sm = SimpleNamespace(market=_market(start_time=soon), prediction=SimpleNamespace(prob_yes=0.7))
    summary = {"orders": 0}
    assert r._touch_pass(sm, _quote(0.70, 0.72), EMPTY, _scfg(), summary) is True
    arms = sorted(str((t.order.raw or {}).get("arm")) for t in r.executor._open.values())
    assert arms == ["hockey/touch/maker", "hockey/underdog/maker"]
    assert r.executor.resting_sides("m1", arm="hockey/underdog/maker") == {Side.NO}
    assert r.executor.resting_stake_by_arm()["hockey/underdog/maker"] == pytest.approx(0.5, abs=0.01)
    # an arm missing from an allocation that ran gets nothing (fail closed)
    r2 = _runner(tmp_path / "b")
    r2._arm_budget, r2._arm_stakes = {"hockey/touch/maker": 10.0}, {}
    assert r2._touch_pass(sm, _quote(0.70, 0.72), EMPTY, _scfg(), {"orders": 0}) is True
    assert {str(t.order.raw.get("arm")) for t in r2.executor._open.values()} == {"hockey/touch/maker"}


def test_runner_reduces_a_held_position_when_the_ladder_steps_the_arm_off(tmp_path):
    r = _runner(tmp_path)
    r.underdog = TouchConfig(enabled=False)
    r._arm_budget = {"hockey/touch/maker": 10.0}
    r._arm_stakes = {"hockey/touch/maker": {"stake": 0.0, "state": "off", "reason": "x", "base": 1.0}}
    soon = datetime.now(timezone.utc) + timedelta(hours=3)
    sm = SimpleNamespace(market=_market(start_time=soon), prediction=SimpleNamespace(prob_yes=0.5))
    exposure = {**EMPTY, "by_market": {"m1": 2.0}, "by_arm": {"hockey/touch/maker": 2.0},
                "held": {"hockey/touch/maker": {"m1": {"yes": 4.4, "no": 0.0}}}}
    assert r._touch_pass(sm, _quote(0.44, 0.47), exposure, _scfg(), {"orders": 0}) is True
    (t,) = r.executor._open.values()
    assert t.order.side == Side.NO and t.order.post_only
    # off with nothing held: no new risk anywhere
    other = SimpleNamespace(market=_market(market_id="m2", start_time=soon),
                            prediction=SimpleNamespace(prob_yes=0.5))
    assert r._touch_pass(other, _quote(0.44, 0.47, "m2"), exposure, _scfg(), {"orders": 0}) is False


def test_exposure_carries_per_arm_cost_and_contracts_held(tmp_path):
    s = Store(str(tmp_path / "t.sqlite"))
    s.conn.execute("INSERT INTO bets (ts, market_id, sport, side, entry_price, stake, size, mode, status, arm)"
                   " VALUES ('2026-12-22T00:00:00', 'm1', 'hockey', 'yes', 0.45, 1.0, 2.22, 'live', 'open', 'hockey/touch/maker')")
    s.conn.execute("INSERT INTO bets (ts, market_id, sport, side, entry_price, stake, size, mode, status, arm)"
                   " VALUES ('2026-12-22T00:01:00', 'm1', 'hockey', 'no', 0.53, 1.0, 1.89, 'paper', 'open', 'hockey/touch/maker')")
    s.conn.commit()
    live = s.exposure_by(mode="live")
    assert live["by_arm"] == {"hockey/touch/maker": 1.0}
    assert live["held"]["hockey/touch/maker"]["m1"] == {"yes": 2.22, "no": 0.0}
    assert s.exposure_by()["held"]["hockey/touch/maker"]["m1"]["no"] == 1.89


def test_each_resting_arm_caps_its_own_cost_basis_in_a_market(tmp_path):
    """The touch arm already holds $3 in the game: the underdog arm's $1 cap
    is its own, so it still posts; the touch arm stays under its $4."""
    r = _runner(tmp_path)
    r._arm_budget = {"hockey/touch/maker": 10.0, "hockey/underdog/maker": 5.0}
    r._arm_stakes = {}
    soon = datetime.now(timezone.utc) + timedelta(hours=3)
    sm = SimpleNamespace(market=_market(start_time=soon), prediction=SimpleNamespace(prob_yes=0.7))
    exposure = {**EMPTY, "by_market": {"m1": 3.5}, "by_arm": {"hockey/touch/maker": 3.5},
                "by_arm_market": {"hockey/touch/maker": {"m1": 3.5}}, "held": {}}
    summary = {"orders": 0}
    assert r._touch_pass(sm, _quote(0.70, 0.72), exposure, _scfg(), summary) is True
    arms = {str(t.order.raw.get("arm")) for t in r.executor._open.values()}
    assert arms == {"hockey/underdog/maker"}
    assert summary["touch"]["skipped"] == {"market": 1}


@pytest.mark.parametrize("staked,starting,blocked", [
    (32.36, 227.0, False),       # 2026-12-27: 25% of the account is $56.75, but a restarted bot used 25% of the config's $100
    (57.00, 227.0, True),        # the real cap still holds
    (15.50, 60.0, True),         # and an account under the config amount is held to its own size from the first cycle
])
def test_the_first_cycle_after_a_restart_judges_the_limits_on_the_real_account(tmp_path, staked, starting, blocked):
    from sportsbot.core.staking import StakingConfig

    class Reached(Exception):
        pass

    def stop():
        raise Reached

    r = _runner(tmp_path)
    r.risk.cfg.bankroll, r.risk.cfg.max_daily_new_risk, r.risk.cfg.daily_loss_limit = 100.0, 0.25, 25.0
    r.staking, r.starting_balance = StakingConfig(bankroll=100.0), starting
    r.alloc_cfg = AllocationConfig(bankroll_mode="equity")
    r._settle_resolved, r._sharp_backfill, r._cycle_configs = (lambda: 0), (lambda: 0), stop
    r.store.record_bet("m9", "hockey", "yes", 0.5, 0.5, staked, staked * 2, 0.0, "x", "paper")
    if blocked:
        assert "daily new-risk cap" in r.cycle()["blocked"]
        assert "daily new-risk cap" in r.store.get_kv("last_cycle:paper")["blocked"]
    else:
        with pytest.raises(Reached):
            r.cycle()
        assert r.store.get_kv("last_cycle:paper")["blocked"] is None
