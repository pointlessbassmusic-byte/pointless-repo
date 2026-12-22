"""Skewed-touch scorer (docs/SKEW_TOUCH_PREREG_2026-12-22.md): the edge
against a reference mid, exact threshold bins, the coarse US fill rule, the
bar, and a run over the queue-log schema."""
import importlib.util
import sqlite3
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "skew_touch", Path(__file__).resolve().parents[1] / "scripts" / "skew_touch.py")
sk = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sk)


def test_edge_is_reference_minus_bid_and_ask_minus_reference():
    ref = [(1000.0, 0.54, 0.56, 10, 10)]                     # mid 0.55
    ts = [r[0] for r in ref]
    assert abs(sk.edge_of({"ts": 1005, "side": "bid", "level": 0.53}, ref, ts) - 0.02) < 1e-12
    assert abs(sk.edge_of({"ts": 1005, "side": "ask", "level": 0.57}, ref, ts) - 0.02) < 1e-12
    assert sk.edge_of({"ts": 1100, "side": "bid", "level": 0.53}, ref, ts) is None   # stale
    wide = [(1000.0, 0.50, 0.60, 10, 10)]
    assert sk.edge_of({"ts": 1000, "side": "bid", "level": 0.53}, wide, [1000.0]) is None


def test_threshold_ranges_are_exact_at_the_boundaries():
    acc = sk.Acc()
    for i, e in enumerate((-0.02, -0.01, 0.0, 0.005, 0.01, 0.02)):
        acc.add("kalshi", {"kind": "JOIN-QUEUE", "filled": True, "clv": e, "fee": 0.001,
                           "ts": i, "edge_pm": e}, i, "nba", ("pm",))
    got = lambda **kw: sorted(f[4] for f in acc.pick("kalshi", "pm", **kw)["fills"])  # noqa: E731
    assert got(lo=0.01) == [0.01, 0.02]
    assert got(hi=0.01) == [-0.02, -0.01, 0.0, 0.005]
    assert got(lo=0.005) == [0.005, 0.01, 0.02]
    assert got(lo=0.02) == [0.02]
    assert got(hi=sk.AGAINST) == [-0.02, -0.01]             # "edge <= -1c"
    assert acc.pick("kalshi", "pm")["joins"] == 6
    assert acc.pick("kalshi", "pm", lo=0.01, sport="nhl") == {"joins": 0, "fills": []}


def test_unfilled_joins_count_and_joins_without_a_reference_are_left_out():
    acc = sk.Acc()
    acc.add("kalshi", {"kind": "JOIN-QUEUE", "filled": False, "clv": None, "ts": 1,
                       "edge_pm": 0.015}, 1, "nba", ("pm",))
    acc.add("kalshi", {"kind": "JOIN-QUEUE", "filled": False, "clv": None, "ts": 2,
                       "edge_pm": None}, 1, "nba", ("pm",))
    sel = acc.pick("kalshi", "pm", lo=0.01)
    assert sel == {"joins": 1, "fills": []}
    s = sk.summarise(sel)
    assert (s["joins"], s["fills"], s["share"], s["ci"]) == (1, 0, 0.0, None)


def test_gross_adds_the_fee_back():
    sel = {"joins": 4, "fills": [(3, g, "nba", g, -0.004, 0.0025) for g in range(4)]}
    assert abs(sk.summarise(sel)["ci"][0] + 0.004) < 1e-12
    assert abs(sk.summarise(sel, gross=True)["ci"][0] + 0.0015) < 1e-12


def test_us_coarse_fill_needs_the_counter_up_and_a_print_strictly_through():
    start = 10_000.0
    def row(ts, traded, last_px, bid=0.50, ask=0.52):
        return (ts, bid, ask, 100, 100, traded, last_px)
    # counter rises with a print AT the bid: not through, no fill
    at = [row(0, 10, 0.51), row(30, 20, 0.50), row(600, 20, 0.50)]
    bids = [j for j in sk.us_coarse_joins(at, start) if j["side"] == "bid"]
    assert not bids[0]["filled"]
    # a print below the bid with the counter up: filled, CLV vs the last mid
    thru = [row(0, 10, 0.51), row(30, 20, 0.49), row(600, 20, 0.49, bid=0.46, ask=0.48)]
    j = [x for x in sk.us_coarse_joins(thru, start) if x["side"] == "bid"][0]
    assert j["filled"] and abs(j["clv"] - (0.47 - 0.50)) < 1e-12
    # a stale last print through the level with no new volume is not a fill
    stale = [row(0, 10, 0.49), row(30, 10, 0.49), row(600, 10, 0.49)]
    assert not [x for x in sk.us_coarse_joins(stale, start) if x["side"] == "bid"][0]["filled"]
    # the ask side fills on a print above the ask
    up = [row(0, 10, 0.51), row(30, 20, 0.53), row(600, 20, 0.53)]
    a = [x for x in sk.us_coarse_joins(up, start) if x["side"] == "ask"][0]
    assert a["filled"] and abs(a["clv"] - (0.52 - 0.51)) < 1e-12


def test_bar_needs_sample_lower_bound_and_both_halves():
    good = {"joins": 5000, "fills": [(3, g % 80, "nba", g, 0.004, 0.0) for g in range(400)]}
    assert sk.decide(good)["verdict"] == "PASS"
    small = {"joins": 5000, "fills": good["fills"][:200]}
    assert sk.decide(small)["verdict"] == "FAIL"
    late = {"joins": 5000, "fills": [f if f[3] < 200 else (*f[:4], -0.02, 0.0) for f in good["fills"]]}
    assert sk.decide(late)["verdict"] == "FAIL"


def _db(path):
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE games (game_id INTEGER, sport TEXT, start_ts REAL, k_ticker TEXT);
        CREATE TABLE samples (ts REAL, game_id INTEGER, venue TEXT, bid REAL, ask REAL,
                              bid_qty REAL, ask_qty REAL, traded REAL, last_px REAL);
        CREATE TABLE prints (game_id INTEGER, ts REAL, price REAL, size REAL, venue TEXT);""")
    for g in range(3):
        start = 1_790_000_000.0 + g * 86400
        conn.execute("INSERT INTO games VALUES (?,?,?,?)", (g, "hockey", start, f"KXNHLGAME-{g}-A"))
        for k in range(40):
            ts = start - 3600 + 30 * k
            # Kalshi 0.50/0.51 with a thin bid queue; main mid 0.52 -> bid edge +2c, ask edge -1c
            conn.execute("INSERT INTO samples VALUES (?,?,?,?,?,?,?,?,?)",
                         (ts, g, "kalshi", 0.50, 0.51, 5, 5000, None, None))
            conn.execute("INSERT INTO samples VALUES (?,?,?,?,?,?,?,?,?)",
                         (ts + 1, g, "pm", 0.515, 0.525, 50, 50, None, None))
            conn.execute("INSERT INTO samples VALUES (?,?,?,?,?,?,?,?,?)",
                         (ts + 2, g, "us", 0.50, 0.52, 50, 50, 100 + k, 0.51))
            conn.execute("INSERT INTO prints VALUES (?,?,?,?,?)", (g, ts + 15, 0.50, 10.0, "kalshi"))
    conn.commit()
    return conn


def test_score_reads_the_queue_log_schema_and_main_prints_a_verdict(tmp_path, capsys):
    path = tmp_path / "q.sqlite"
    _db(path).close()
    acc = sk.score(sqlite3.connect(path))
    prim = acc.pick("kalshi", "pm", lo=0.01)
    # only bid joins carry a +2c edge; they fill behind the 5-lot queue
    assert prim["joins"] > 0 and len(prim["fills"]) == prim["joins"]
    assert acc.pick("kalshi", "pm", hi=sk.AGAINST)["joins"] > 0            # the ask joins
    assert acc.pick("us", "pm", kind="US-COARSE")["joins"] > 0
    sk.main([str(path)])
    out = capsys.readouterr().out
    assert "VERDICT: FAIL sample" in out and "Polymarket US fills on its coarse tape" in out
