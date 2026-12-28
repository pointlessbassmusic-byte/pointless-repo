"""The operator's fresh start (docs/FRESH_START_2026-12-23.md): losses before a
dated `count_from` stop counting against the limits, nothing is deleted, and
the limits still bind on everything after it."""

import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import yaml

from sportsbot.bot.fresh import before, count_from, counted
from sportsbot.bot.portfolio import AllocationConfig, ArmSetting, allocate_arms, load_allocation, running_arms_for
from sportsbot.bot.risk import RiskConfig, RiskManager
from sportsbot.bot.touch import TouchConfig, evaluate_touch
from sportsbot.core.types import Exchange, MarketInfo, MarketQuote, Side, Sport
from sportsbot.data.store import Store
from sportsbot.exchanges.polymarket_us import PolymarketUSClient
from sportsbot.sleeves.base import Guard, SleeveStore

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime.now(timezone.utc)
SINCE = NOW - timedelta(hours=2)
OLD, NEW = (NOW - timedelta(hours=5)).isoformat(), (NOW - timedelta(hours=1)).isoformat()


def _bet(store, ts, pnl, i, arm="soccer/touch/maker", outcome=0, prob=0.5):
    store.conn.execute("INSERT INTO bets (ts, market_id, sport, side, model_prob, entry_price, stake, size, mode, outcome,"
                       " pnl, status, arm) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (ts, f"m{i}", arm.split("/")[0], "yes", prob, 0.5, abs(pnl), 2.0, "live", outcome, pnl, "settled", arm))
    store.conn.commit()


# ------------------------------------------------------------ the date itself
def test_a_future_or_unreadable_date_is_refused_and_a_row_with_no_date_still_counts():
    with pytest.raises(ValueError, match="future"):
        count_from((NOW + timedelta(minutes=5)).isoformat())
    with pytest.raises(ValueError):
        count_from("yesterday")
    assert count_from(None) is None
    rows = [{"ts": OLD}, {"ts": NEW}, {"ts": "?"}]
    assert counted(rows, SINCE) == rows[1:] and counted(rows, None) == rows
    assert before(OLD, SINCE) and not before(None, SINCE) and not before(OLD, None)


# --------------------------------------------------- the maker and paper books
def test_old_losses_and_an_old_kill_switch_stop_counting_but_new_ones_still_stop_the_book(tmp_path):
    store = Store(str(tmp_path / "b.sqlite"))
    _bet(store, OLD, -30.0, 1)
    plain = RiskManager(RiskConfig(max_drawdown=25.0, daily_loss_limit=10.0), store, mode="live")
    assert plain.check_global()[0] is False and plain.kill_switch_tripped()          # latched now, after SINCE
    store.set_kv("kill_switch_tripped", {"reason": "max drawdown", "at": OLD})
    r = RiskManager(RiskConfig(max_drawdown=25.0, daily_loss_limit=10.0, count_from=SINCE), store, mode="live")
    assert r.check_global() == (True, "ok")
    assert len(store.settled_bets(mode="live")) == 1                                  # nothing deleted
    _bet(store, NEW, -26.0, 2)
    ok, why = r.check_global()
    assert not ok and "drawdown" in why and r.kill_switch_tripped()                   # a new trip holds


def test_a_no_model_arms_close_games_never_trip_the_probability_check(tmp_path):
    store = Store(str(tmp_path / "b.sqlite"))
    for i in range(60):
        _bet(store, NEW, 0.01, i, prob=0.9)
    r = RiskManager(RiskConfig(max_daily_new_risk=99.0), store, mode="live")
    assert r.check_global()[0]
    store.conn.execute("UPDATE bets SET arm = 'baseball/model/taker'")
    ok, why = r.check_global()
    assert not ok and "Brier" in why                                                   # a real model is still judged


def _alloc(rows, since=None, limit=25.0):
    arm = "soccer/touch/maker"
    cfg = {"bankroll": {"max_total_exposure": 0.5, "max_fraction_per_sport": 0.2}}
    a = AllocationConfig(arms={arm: ArmSetting(budget_usd=15.0, loss_limit_usd=limit)})
    return allocate_arms(200.0, cfg, a, rows, {arm}, mode="live", count_from=since)["arms"][arm]


def test_an_arm_stops_at_its_own_loss_limit_and_a_later_win_does_not_reopen_it():
    def row(ts, pnl):
        return {"ts": ts, "pnl": pnl, "arm": "soccer/touch/maker", "sport": "soccer", "market_id": ts}
    assert _alloc([])["budget"] == 15.0
    lost = [row(f"2026-12-23T0{i}:00:00+00:00", -13.0) for i in (5, 6)]
    e = _alloc(lost)
    assert e["budget"] == 0.0 and "STOPPED" in e["source"]
    assert _alloc(lost + [row("2026-12-23T07:00:00+00:00", 20.0)])["budget"] == 0.0    # hit once = stopped
    assert _alloc(lost, since=datetime(2026, 12, 23, 6, 30, tzinfo=timezone.utc))["budget"] == 15.0
    assert _alloc(lost[:1])["budget"] == 12.0                                          # only what is left of the $25


# ------------------------------------------------------------ the small tests
def test_a_sleeves_stop_reads_only_bets_since_the_fresh_start(tmp_path):
    store = SleeveStore(str(tmp_path / "data" / "sleeve_x.sqlite"))
    pid = store.open_position("live", "M1", "yes", 10, 0.5, 5.0, SINCE.timestamp() - 100, grp="g", raw={})
    store.update_position(pid, closed=NOW.timestamp(), proceeds=0.0, pnl=-49.0, how="settle")
    store.set_kv("stopped", {"at": OLD, "realised_loss": 50.0, "stop_usd": 50.0})
    g = Guard("x", store, "paper", 50.0)
    assert g.stopped() and store.realised_pnl("live") == -49.0
    store.fresh_start({"count_from": SINCE.isoformat()})
    assert g.stopped() is None and g.check_stop() is None
    assert store.realised_pnl("live") == 0.0 and store.realised_pnl("live", ever=True) == -49.0
    pid = store.open_position("live", "M2", "yes", 100, 0.5, 50.0, SINCE.timestamp() + 100, grp="g", raw={})
    store.update_position(pid, closed=NOW.timestamp(), proceeds=0.0, pnl=-50.0, how="settle")
    assert g.check_stop() and g.stopped()                                              # and it latches again


def test_shipped_settings_share_one_start_and_the_money_at_risk_is_what_was_agreed():
    m, s, c, t = (yaml.safe_load((ROOT / "config" / f).read_text()) for f in
                  ("maker_test.yaml", "sim.yaml", "sleeve_crypto15.yaml", "sleeve_tennis.yaml"))
    assert len({m["risk"]["count_from"], s["risk"]["count_from"], c["count_from"], t["count_from"]}) == 1
    p = yaml.safe_load((ROOT / "config" / "sleeve_pmus15.yaml").read_text())
    assert (c["stop_usd"], p["stop_usd"]) == (250.0, 150.0)                             # the operator, 2026-12-28
    assert m["risk"]["max_drawdown"] + c["stop_usd"] + p["stop_usd"] + t["stop_usd"] <= 550.0          # of the $500, and the $150 added that day
    a = load_allocation(str(ROOT / "config" / "allocation_maker_test.yaml"))
    funded = {k for k, v in a.arms.items() if v.budget_usd}
    assert funded <= running_arms_for(m) and all(a.arms[k].loss_limit_usd for k in funded)
    assert not any(k.split("/")[0] in ("tennis", "esports", "mma", "table_tennis") for k in funded)
    port = allocate_arms(211.0, m, a, [], running_arms_for(m), mode="live")
    assert all(port["arms"][k]["budget"] == a.arms[k].budget_usd for k in funded)      # nothing is scaled away


# ------------------------------------------------------- soccer and old prices
def _soccer(slug, title, **kw):
    return {"slug": slug, "sportsMarketTypeV2": "SPORTS_MARKET_TYPE_DRAWABLE_OUTCOME", "active": True, "closed": False,
            "outcomes": '["Yes","No"]', "gameStartTime": (NOW + timedelta(hours=3)).isoformat(), "question": "q",
            "marketSides": [{"long": True, **({"team": {"safeName": title}} if title else {})}, {"long": False}], **kw}


def test_a_soccer_game_is_three_yes_no_markets_and_only_soccer_reads_them():
    ev = {"slug": "e", "markets": [_soccer("atc-epl-a-b-2026-12-26-a", "Aston Villa"),
                                   _soccer("atc-epl-a-b-2026-12-26-draw", None),
                                   _soccer("atc-epl-a-b-2026-12-26-b", None)]}          # no team named: skipped
    got = PolymarketUSClient.moneylines_from_event(ev, Sport.SOCCER, "epl")
    assert [(m.home, m.away) for m in got] == [("Aston Villa", "not Aston Villa"), ("Draw", "not Draw")]
    assert PolymarketUSClient.moneylines_from_event(ev, Sport.CRICKET, "t20icr") == []


class _Http:
    def __init__(self, age):
        self.age = age

    def get(self, url, params=None, headers=None):
        import httpx
        body = {"marketData": {"bids": [{"px": {"value": "0.44"}, "qty": "50"}], "offers": [{"px": {"value": "0.46"}, "qty": "50"}]}}
        return httpx.Response(200, json=body, headers={"age": self.age}, request=httpx.Request("GET", url))


def test_an_old_public_price_gets_no_order_and_the_live_book_replaces_it():
    m = MarketInfo(exchange=Exchange.POLYMARKET_US, market_id="s", yes_token_id="s#long", no_token_id="s#short",
                   question="q", slug="s", sport=Sport.SOCCER, home="a", away="b", start_time=NOW + timedelta(hours=3))
    cfg = TouchConfig(enabled=True, sports=("soccer",), max_quote_age_s=10)

    def ask(q):
        return evaluate_touch(m, q, cfg, {}, [], lambda p, i: 0.0)
    client = PolymarketUSClient(key_id="", secret_key="", http=_Http("25"))
    intent, why = ask(client.get_quote(m))
    assert intent is None and why.startswith("old price")
    intent, why = ask(PolymarketUSClient(key_id="", secret_key="", http=_Http("2")).get_quote(m))
    assert intent.side == Side.YES and "age=2s" in why
    assert client.live_quote(m) is None and client.watch_live(["s"])["trusted"] is False     # no key: no stream

    class Live:
        def top(self, slug):
            return {"bid": 0.50, "ask": 0.52, "bid_qty": 9.0, "ask_qty": 8.0}
    client._live = Live()
    q = client.live_quote(m)
    assert (q.bid, q.ask) == (0.50, 0.52) and ask(q)[0].price == 0.50
    assert isinstance(q, MarketQuote)


# ---------------------------------------------------------------- the scripts
def test_golive_fresh_rewrites_the_copies_and_keeps_the_venue_the_deposit_and_the_old_files(tmp_path):
    """Everything up to the preflight, which is made to fail here: nothing goes live."""
    (tmp_path / "config").mkdir()
    (tmp_path / "deploy").mkdir()
    for f in ("maker_test.yaml", "allocation.yaml", "allocation_maker_test.yaml"):
        shutil.copy(ROOT / "config" / f, tmp_path / "config" / f)
    shutil.copy(ROOT / "deploy" / "maker_local.sh", tmp_path / "deploy")
    text = (ROOT / "deploy" / "golive.sh").read_text().replace("B=/opt/sportsbot;", f"B={tmp_path};")
    (tmp_path / "golive.sh").write_text(text)
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "sudo").write_text("#!/bin/sh\ncase \"$*\" in *checkout_head*) echo abc;; *) echo 'overall: FAIL';; esac\n")
    os.chmod(tmp_path / "bin" / "sudo", 0o755)
    old = (ROOT / "config" / "maker_test.yaml").read_text().replace("exchange: kalshi ", "exchange: polymarket_us ")
    old = old.replace("starting_balance: 0.0 ", "starting_balance: 198 ").replace("mode: paper ", "mode: live  ")
    (tmp_path / "config" / "maker_test.local.yaml").write_text(old.replace("soccer, ", ""))
    (tmp_path / "config" / "allocation.local.yaml").write_text("arms: {}\n")
    env = {"MAKER_DIR": str(tmp_path), "PATH": f"{tmp_path}/bin:/usr/bin:/bin"}
    r = subprocess.run(["bash", str(tmp_path / "golive.sh"), "fresh"], input="\n", env=env, capture_output=True, text=True)
    assert "Preflight FAILS" in r.stdout and r.returncode == 1
    c = yaml.safe_load((tmp_path / "config" / "maker_test.local.yaml").read_text())
    assert c["exchange"] == "polymarket_us" and c["mode"] == "live" and c["accounts"]["real"]["starting_balance"] == 198
    assert "soccer" in c["touch"]["sports"] and c["risk"]["count_from"]
    a = load_allocation(str(tmp_path / "config" / "allocation.local.yaml"))
    assert a.arms["soccer/touch/maker"].budget_usd == 15 and "soccer (touch): up to $15 at once" in r.stdout
    assert len(list((tmp_path / "config").glob("*.local.yaml.*"))) == 2                 # the old copies are kept
    assert subprocess.run(["git", "check-ignore", "-q", "config/maker_test.local.yaml.20261223-000000"], cwd=ROOT).returncode == 0


@pytest.mark.parametrize("args,typed", [(["fresh"], "\nLIVE\n"), (["fresh"], "200\nLIVE\n"), ([], "LIVE\n")])
def test_golive_writes_the_approval_where_the_unit_reads_it(tmp_path, args, typed):
    """2026-12-23: `fresh` read the deposit into the variable that held the drop-in
    folder, so the approval went to /opt/sportsbot/200 and the bot stayed on paper."""
    for d in ("config", "deploy", "bin", "etc"):
        (tmp_path / d).mkdir()
    for f in ("maker_test.yaml", "allocation.yaml", "allocation_maker_test.yaml"):
        shutil.copy(ROOT / "config" / f, tmp_path / "config" / f)
    shutil.copy(ROOT / "deploy" / "maker_local.sh", tmp_path / "deploy")
    text = (ROOT / "deploy" / "golive.sh").read_text()
    text = text.replace("B=/opt/sportsbot; D=/etc/systemd/system", f"B={tmp_path}; D={tmp_path}/etc")
    assert "/etc/systemd/system" not in text
    (tmp_path / "golive.sh").write_text(text)
    tools = {"sudo": 'case "$*" in *checkout_head*) echo newcommit;; *git*) echo "new code";; *) echo "overall: PASS";; esac',
             "journalctl": 'echo "x runner: LIVE: armed at approved commit newcommit"', "systemctl": "exit 0", "sleep": "exit 0",
             "chown": "exit 0"}
    for name, body in tools.items():
        (tmp_path / "bin" / name).write_text(f"#!/bin/sh\n{body}\n")
        os.chmod(tmp_path / "bin" / name, 0o755)
    local = (ROOT / "config" / "maker_test.yaml").read_text().replace("starting_balance: 0.0 ", "starting_balance: 198 ")
    (tmp_path / "config" / "maker_test.local.yaml").write_text(local.replace("mode: paper ", "mode: live  "))
    env = {"MAKER_DIR": str(tmp_path), "PATH": f"{tmp_path}/bin:/usr/bin:/bin"}
    r = subprocess.run(["bash", str(tmp_path / "golive.sh"), *args], input=typed, env=env, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    (written,) = tmp_path.rglob("maker_test.conf")
    assert written == tmp_path / "etc" / "sportsbot.service.d" / "maker_test.conf"
    assert "SPORTSBOT_LIVE_COMMIT=newcommit" in written.read_text()


def test_the_one_command_script_runs_the_four_steps_and_says_what_did_not_start(tmp_path):
    d = tmp_path / "deploy"
    d.mkdir()
    (d / "golive_sleeve.sh").write_text('echo "sleeve $1 ${2:-live}"\n')
    (d / "golive.sh").write_text('echo "maker $1"; exit 1\n')
    r = subprocess.run(["bash", str(ROOT / "deploy" / "fresh_start.sh")], env={"FRESH_DIR": str(tmp_path), "PATH": "/usr/bin:/bin"},
                       capture_output=True, text=True)
    lines = [x for x in r.stdout.splitlines() if x.startswith(("sleeve ", "maker "))]
    assert lines == ["sleeve tabletennis paper", "sleeve tennis paper", "sleeve crypto15 live", "maker fresh"]
    assert "Kalshi 15-minute: live" in r.stdout and "Maker test:       NOT started" in r.stdout
