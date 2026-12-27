

def test_a_kill_switch_file_next_to_the_db_halts_every_cycle(tmp_path):
    """The runbook's manual off-switch (docs/MAKER_TEST.md, deploy/golive.sh,
    the go-live plan's day-2 drill) is `touch /opt/sportsbot/data/KILL_SWITCH`.
    sportsbot never read that file -- only the engine suite's RiskGate did --
    so the drill would have passed with the bot still trading (found by a
    peer audit, 2026-12-10). The file beside the book's database now blocks
    the cycle; removing it resumes (it is not latched)."""
    from sportsbot.bot.risk import RiskConfig, RiskManager
    from sportsbot.data.store import Store

    store = Store(str(tmp_path / "data" / "maker_test.sqlite"))
    rm = RiskManager(RiskConfig(bankroll=100.0), store, mode="live")
    assert rm.check_global()[0] is True
    halt = tmp_path / "data" / "KILL_SWITCH"
    halt.touch()
    ok, why = rm.check_global()
    assert ok is False and "KILL_SWITCH" in why
    halt.unlink()
    assert rm.check_global()[0] is True


def test_a_halted_cycle_pulls_the_orders_already_resting(tmp_path):
    """A halt stopped new orders but left the ones already resting on the
    book until their venue expiry (up to ~4 min). A manual halt or a tripped
    limit now cancels them in the same cycle."""
    from datetime import datetime, timedelta, timezone

    from sportsbot.bot.executor import Executor
    from sportsbot.bot.portfolio import AllocationConfig
    from sportsbot.bot.risk import RiskConfig, RiskManager
    from sportsbot.bot.runner import Runner
    from sportsbot.core.staking import StakingConfig
    from sportsbot.core.types import BetIntent, BookLevel, Exchange, MarketInfo, MarketQuote, Side, Sport
    from sportsbot.data.store import Store
    from sportsbot.exchanges.paper import PaperExchange

    store = Store(str(tmp_path / "data" / "maker_test.sqlite"))
    paper = PaperExchange(starting_balance=1000.0)
    r = Runner.__new__(Runner)
    r.store, r.mode, r.data_client = store, "paper", paper
    r.executor = Executor(paper, store)
    r.risk = RiskManager(RiskConfig(bankroll=100.0), store, mode="paper")
    r.alloc_cfg, r.staking = AllocationConfig(), StakingConfig(bankroll=100.0)
    r._settle_resolved = lambda: 0
    r._sharp_backfill = lambda: 0
    m = MarketInfo(exchange=Exchange.POLYMARKET, market_id="m1", yes_token_id="t1", no_token_id="t2",
                   question="A vs B", slug="a-b", sport=Sport.HOCKEY,
                   start_time=datetime.now(timezone.utc) + timedelta(hours=6))
    q = MarketQuote(market_id="m1", bid=0.48, ask=0.50, bids=[BookLevel(price=0.48, size=100)],
                    asks=[BookLevel(price=0.50, size=100)])
    r.executor.submit(BetIntent(market=m, side=Side.YES, prob=0.5, price=0.48, size=2.0, edge=0.0,
                                kelly_fraction=0.0), quote=q)          # rests at the bid
    assert len(r.executor._open) == 1
    (tmp_path / "data" / "KILL_SWITCH").touch()
    summary = r.cycle()
    assert summary["blocked"] and "KILL_SWITCH" in summary["blocked"]
    assert r.executor._open == {}
    (o,) = store.conn.execute("SELECT status, raw FROM orders").fetchall()
    assert o["status"] == "canceled" and "halt" in o["raw"]
