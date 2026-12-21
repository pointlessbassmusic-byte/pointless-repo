"""Pre-match quote recorder: snapshots only pre-start markets, settles after
the start, picks the snapshot nearest T-30 and scores the pre-registered
forward test net of each venue's fee."""

from datetime import datetime, timezone

from sportsbot.core.types import BookLevel, Exchange, MarketInfo, MarketQuote, Sport
from sportsbot.signals.prematch import CUT_S, Recorder, forward_test, observations


class _Client:
    def __init__(self, markets, quotes, results):
        self.markets, self.quotes, self.results = markets, quotes, results

    def list_sports_markets(self, sport):
        return [m for m in self.markets if m.sport.value == sport]

    def get_quote(self, m):
        bid, ask = self.quotes[m.market_id]
        return MarketQuote(market_id=m.market_id, bid=bid, ask=ask,
                           bids=[BookLevel(price=bid, size=10)], asks=[BookLevel(price=ask, size=10)])

    def get_resolution(self, market_id):
        return self.results.get(market_id)


def _m(mid, start, sport=Sport.TENNIS):
    return MarketInfo(exchange=Exchange.POLYMARKET_US, market_id=mid, sport=sport, home="A", away="B",
                      start_time=datetime.fromtimestamp(start, timezone.utc))


def test_records_only_prematch_and_settles_after_start(tmp_path):
    t0 = 1_000_000
    client = _Client([_m("soon", t0 + CUT_S), _m("started", t0 - 10)],
                     {"soon": (0.10, 0.12), "started": (0.5, 0.52)}, {"soon": False})
    rec = Recorder(str(tmp_path / "p.sqlite"), {"polymarket_us": client}, interval=1)
    assert rec.snapshot_once(now=t0) == 1                      # the started one is skipped
    assert rec.settle_once(now=t0 + 3600) == 0                 # too early to ask
    assert rec.settle_once(now=t0 + CUT_S + 7 * 3600) == 1
    obs = observations(rec.conn)
    assert len(obs) == 1 and obs[0]["market_id"] == "soon" and obs[0]["settle"] == 0


def test_forward_test_scores_longshot_no_net_of_fee(tmp_path):
    t0 = 1_000_000
    markets = [_m(f"m{i}", t0 + CUT_S) for i in range(4)]
    quotes = {f"m{i}": (0.08, 0.10) for i in range(4)}          # mid 0.09: longshots
    results = {"m0": False, "m1": False, "m2": False, "m3": True}
    rec = Recorder(str(tmp_path / "p.sqlite"), {"polymarket_us": _Client(markets, quotes, results)})
    rec.snapshot_once(now=t0)
    rec.settle_once(now=t0 + 10 * 3600)
    rep = forward_test(rec.conn, min_n=4)
    cell = rep["cells"]["polymarket_us/tennis/LONG-NO"]
    # NO costs 1 - bid = 0.92 plus fee 0.0695*0.92*0.08; three of four pay out
    fee = 0.0695 * 0.92 * 0.08
    expected = (3 * (1 - 0.92 - fee) + (0 - 0.92 - fee)) / 4
    assert cell["n"] == 4 and abs(cell["mean_cents"] - expected * 100) < 0.01
    assert rep["verdict"] in ("PASS", "FAIL")                   # n reached the bar
    assert rep["calibration"]["polymarket_us/tennis/<.15"]["n"] == 4
    assert forward_test(rec.conn)["verdict"] == "PENDING"       # default bar is 150


def test_nearest_snapshot_to_t_minus_30_wins(tmp_path):
    t0 = 1_000_000
    start = t0 + 3 * CUT_S
    client = _Client([_m("x", start)], {"x": (0.40, 0.42)}, {"x": True})
    rec = Recorder(str(tmp_path / "p.sqlite"), {"kalshi": client})
    rec.snapshot_once(now=t0)                                  # 60 min out: too far
    client.quotes["x"] = (0.44, 0.46)
    rec.snapshot_once(now=start - CUT_S - 120)                 # 32 min out: the one
    client.quotes["x"] = (0.60, 0.62)
    rec.snapshot_once(now=start - 60)                          # 1 min out: too late
    rec.settle_once(now=start + 10 * 3600)
    obs = observations(rec.conn)
    assert len(obs) == 1 and abs(obs[0]["mid"] - 0.45) < 1e-9


def test_only_markets_starting_within_the_horizon_are_quoted(tmp_path):
    t0 = 1_000_000
    no_start = MarketInfo(exchange=Exchange.KALSHI, market_id="nostart", sport=Sport.TENNIS,
                          home="A", away="B")
    client = _Client([_m("soon", t0 + 3600), _m("far", t0 + 5 * 3600), no_start],
                     {"soon": (0.4, 0.42), "far": (0.4, 0.42), "nostart": (0.4, 0.42)}, {})
    rec = Recorder(str(tmp_path / "p.sqlite"), {"kalshi": client}, horizon=3 * 3600)
    assert rec.snapshot_once(now=t0) == 1
    assert [r[0] for r in rec.conn.execute("SELECT market_id FROM snapshots")] == ["soon"]


def test_cli_prematch_report_reads_a_record_and_never_creates_one(tmp_path):
    """`sportsbot prematch` (the operator's short form of
    `python -m sportsbot.signals.prematch --report`): a mistyped path prints
    'no record' and leaves no empty database behind."""
    import sqlite3

    from typer.testing import CliRunner

    from sportsbot.cli import app
    from sportsbot.signals import prematch as pm

    missing = tmp_path / "nope.sqlite"
    res = CliRunner().invoke(app, ["prematch", "--db", str(missing)])
    assert res.exit_code == 0 and "no record" in res.output and not missing.exists()
    db = tmp_path / "pm.sqlite"
    conn = sqlite3.connect(db)
    conn.executescript(pm.SCHEMA)
    conn.close()
    res = CliRunner().invoke(app, ["prematch", "--db", str(db)])
    assert res.exit_code == 0 and '"verdict": "PENDING"' in res.output


class _PayoutClient(_Client):
    def __init__(self, *a, payouts=None):
        super().__init__(*a)
        self.payouts, self.payout_calls = payouts or {}, 0

    def get_payout(self, market_id):
        self.payout_calls += 1
        return self.payouts.get(market_id)


def test_a_no_winner_settlement_is_stored_once_and_not_scored(tmp_path):
    """Polymarket US settled WTA walkovers at their last fair price (0.56,
    0.71, ...). get_resolution answers None for those, so the recorder asked
    for them again every 5 minutes, forever, and never stored them. Store the
    payout once; the pre-registered test still scores win/lose rows only."""
    t0 = 1_000_000
    markets = [_m("won", t0 + CUT_S), _m("walkover", t0 + CUT_S)]
    quotes = {"won": (0.08, 0.10), "walkover": (0.08, 0.10)}
    client = _PayoutClient(markets, quotes, {"won": False}, payouts={"walkover": 0.56})
    rec = Recorder(str(tmp_path / "p.sqlite"), {"polymarket_us": client})
    rec.snapshot_once(now=t0)
    assert rec.settle_once(now=t0 + 10 * 3600) == 2
    calls = client.payout_calls
    assert rec.settle_once(now=t0 + 11 * 3600) == 0 and client.payout_calls == calls   # never re-asked
    assert [o["market_id"] for o in observations(rec.conn)] == ["won"]
    rep = forward_test(rec.conn, min_n=1)
    assert rep["cells"]["polymarket_us/tennis/LONG-NO"]["n"] == 1
    assert rep["no_winner_settled"] == 1


def test_a_record_from_before_the_payout_column_is_migrated(tmp_path):
    import sqlite3

    db = str(tmp_path / "old.sqlite")
    conn = sqlite3.connect(db)
    from sportsbot.signals.prematch import SCHEMA

    old = SCHEMA.replace("    payout REAL,\n", "")
    assert "payout" not in old
    conn.executescript(old + "INSERT INTO results VALUES ('polymarket_us', 'x', 1, 5);")
    conn.commit()
    conn.row_factory = sqlite3.Row
    assert "no_winner_settled" not in forward_test(conn)      # the report reads it as it is
    conn.close()
    rec = Recorder(db, {})
    cols = {r[1] for r in rec.conn.execute("PRAGMA table_info(results)")}
    assert "payout" in cols
    assert forward_test(rec.conn)["no_winner_settled"] == 0
