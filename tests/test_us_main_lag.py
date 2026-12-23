"""US-vs-main lag scorer (docs/US_MAIN_LAG_PREREG_2026-12-22.md): next-sample
entry, the full taker fee, spacing, refused closes/references, the bar."""
import importlib.util
import sqlite3
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "us_main_lag", Path(__file__).resolve().parents[1] / "scripts" / "us_main_lag.py")
ul = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ul)

START = 100_000.0
G = (1, "hockey", START)


def us_row(ts, bid, ask, q=100.0):
    return (ts, bid, ask, q, q)


def test_next_sample_entry_values_at_the_close_net_of_the_full_fee():
    us = [us_row(1000, 0.48, 0.50), us_row(1030, 0.48, 0.50), us_row(START - 500, 0.54, 0.56)]
    ref = [us_row(1001, 0.54, 0.56)]                       # main mid 0.55, 5c above the US ask
    rows = ul.entries(G, us, ref, 0.03)
    assert len(rows) == 1 and rows[0]["side"] == "long" and rows[0]["ts"] == 1030
    assert abs(rows[0]["value"] - (0.55 - 0.50 - 0.0695 * 0.5 * 0.5)) < 1e-12


def test_no_entry_when_the_gap_is_gone_at_the_next_sample():
    us = [us_row(1000, 0.48, 0.50), us_row(1030, 0.54, 0.555), us_row(START - 500, 0.54, 0.56)]
    ref = [us_row(1001, 0.54, 0.56)]
    assert ul.entries(G, us, ref, 0.03) == []
    # the optimistic same-sample bound still takes it
    assert len(ul.entries(G, us, ref, 0.03, entry="same")) == 1


def test_short_side_buys_the_other_team_at_one_minus_the_bid():
    us = [us_row(1000, 0.60, 0.62), us_row(1030, 0.60, 0.62), us_row(START - 500, 0.55, 0.57)]
    ref = [us_row(1000, 0.55, 0.57)]                       # main 0.56, US bid 0.60
    r = ul.entries(G, us, ref, 0.03)[0]
    assert r["side"] == "short" and abs(r["price"] - 0.40) < 1e-12
    assert abs(r["value"] - ((1 - 0.56) - 0.40 - 0.0695 * 0.4 * 0.6)) < 1e-12


def test_a_persistent_gap_enters_once_per_ten_minutes():
    us = [us_row(1000 + 30 * k, 0.48, 0.50) for k in range(60)] + [us_row(START - 500, 0.54, 0.56)]
    ref = [us_row(1000 + 30 * k, 0.54, 0.56) for k in range(60)]
    rows = ul.entries(G, us, ref, 0.03)
    assert [r["ts"] for r in rows] == [1030, 1630, 2230]


def test_wide_or_stale_references_thin_touches_and_wide_closes_are_refused():
    us = [us_row(1000, 0.48, 0.50), us_row(1030, 0.48, 0.50), us_row(START - 500, 0.54, 0.56)]
    assert ul.entries(G, us, [us_row(1001, 0.52, 0.58)], 0.03) == []      # main spread 6c
    assert ul.entries(G, us, [us_row(1020, 0.54, 0.56)], 0.03) == []      # 20 s away
    thin = [us_row(1000, 0.48, 0.50), us_row(1030, 0.48, 0.50, q=5.0), us[-1]]
    assert ul.entries(G, thin, [us_row(1001, 0.54, 0.56)], 0.03) == []
    wide_close = us[:2] + [us_row(START - 500, 0.50, 0.60)]
    assert ul.entries(G, wide_close, [us_row(1001, 0.54, 0.56)], 0.03) == []


def test_nothing_is_entered_inside_two_minutes_of_the_start():
    us = [us_row(START - 100, 0.48, 0.50), us_row(START - 70, 0.48, 0.50), us_row(START - 10, 0.54, 0.56)]
    assert ul.entries(G, us, [us_row(START - 100, 0.54, 0.56)], 0.03) == []


def test_mark_at_a_horizon_uses_the_us_mid_then():
    us = [us_row(1000, 0.48, 0.50), us_row(1030, 0.48, 0.50), us_row(1120, 0.52, 0.54),
          us_row(START - 500, 0.40, 0.42)]
    r = ul.entries(G, us, [us_row(1001, 0.54, 0.56)], 0.03, mark=90.0)[0]
    assert abs(r["value"] - (0.53 - 0.50 - 0.0695 * 0.25)) < 1e-12


def test_bar_needs_sample_lower_bound_and_both_halves():
    rows = [{"game": g % 50, "ts": g, "value": 0.01, "sport": "x"} for g in range(120)]
    assert ul.decide(rows)["verdict"] == "PASS"
    assert ul.decide(rows[:90])["verdict"] == "FAIL"                       # under 100 entries
    late_loss = [dict(r, value=-0.03) if r["ts"] >= 60 else r for r in rows]
    assert ul.decide(late_loss)["verdict"] == "FAIL"


def _db(path):
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE games (game_id INTEGER, sport TEXT, start_ts REAL);
        CREATE TABLE samples (ts REAL, game_id INTEGER, venue TEXT, bid REAL, ask REAL,
                              bid_qty REAL, ask_qty REAL, traded REAL, last_px REAL);""")
    for g in range(3):
        start = 1_790_000_000.0 + g * 86400
        conn.execute("INSERT INTO games VALUES (?,?,?)", (g, "hockey", start))
        for k in range(20):
            ts = start - 7200 + 30 * k
            conn.execute("INSERT INTO samples VALUES (?,?,?,?,?,?,?,?,?)",
                         (ts, g, "us", 0.48, 0.50, 100, 100, None, None))
            conn.execute("INSERT INTO samples VALUES (?,?,?,?,?,?,?,?,?)",
                         (ts + 1, g, "pm", 0.54, 0.56, 100, 100, None, None))
        conn.execute("INSERT INTO samples VALUES (?,?,?,?,?,?,?,?,?)",
                     (start - 300, g, "us", 0.54, 0.56, 100, 100, None, None))
    conn.commit()
    return conn


def test_score_reads_the_queue_log_schema_and_main_prints_a_verdict(tmp_path, capsys):
    path = tmp_path / "q.sqlite"
    _db(path).close()
    rows, fol, n, first, last = ul.score(sqlite3.connect(path))
    assert n == 3 and len(rows[ul.PRIMARY[0]]) == 3          # one entry per game in 10 min
    assert fol[90.0] and all(g > 0 for g, _ in fol[90.0])
    ul.main([str(path)])
    out = capsys.readouterr().out
    assert "VERDICT: FAIL" in out and "games with US and main books 3" in out
