"""New-price scorer (docs/NEW_PRICE_PREREG_2026-12-22.md): the displayed size
at a new level is the queue, direction, the improve rule, and a run over the
queue-log schema that reproduces queue_join's front-of-queue joins."""
import importlib.util
import sqlite3
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "new_price", Path(__file__).resolve().parents[1] / "scripts" / "new_price.py")
npx = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(npx)

START = 100_000.0
T = "KXNHLGAME-26DEC01AAABBB-AAA"


def book(ts, bid, ask, bq=100.0, aq=100.0):
    return (ts, bid, ask, bq, aq)


def test_displayed_size_at_the_new_level_is_ahead_of_us():
    # the bid steps up to 0.51 with 50 showing; 30 then trade at 0.51
    samples = [book(0, 0.50, 0.53), book(30, 0.51, 0.53, bq=50), book(900, 0.54, 0.56)]
    prints = [(40, 0.51, 30.0)]
    rows = {r["kind"]: r for r in npx.new_price_joins(samples, prints, START, T)
            if r["side"] == "bid" and r["ts"] == 30}
    assert rows["NEW-FRONT"]["filled"] and not rows["NEW-QUEUED"]["filled"]
    assert rows["NEW-QUEUED"]["queue"] == 50.0 and rows["NEW-QUEUED"]["direction"] == "improved"
    # 60 trade: the 50 ahead are consumed and we fill; CLV vs the 0.55 close, net of the fee
    rows = {r["kind"]: r for r in npx.new_price_joins(samples, [(40, 0.51, 60.0)], START, T)
            if r["side"] == "bid" and r["ts"] == 30}
    q = rows["NEW-QUEUED"]
    assert q["filled"] and q["fee"] > 0 and abs(q["clv"] - (0.55 - 0.51 - q["fee"])) < 1e-12
    assert abs(rows["NEW-FRONT"]["clv"] - q["clv"]) < 1e-12


def test_a_retreating_touch_is_labelled_and_unknown_size_is_dropped():
    samples = [book(0, 0.50, 0.53), book(30, 0.49, 0.53, bq=None), book(900, 0.50, 0.52)]
    rows = [r for r in npx.new_price_joins(samples, [], START, T) if r["side"] == "bid"]
    assert [r["kind"] for r in rows if r["ts"] == 30] == ["NEW-FRONT"]      # no NEW-QUEUED row
    assert rows[0]["direction"] == "retreated"
    asks = [r for r in npx.new_price_joins(
        [book(0, 0.50, 0.53), book(30, 0.50, 0.52), book(900, 0.50, 0.52)], [], START, T)
        if r["side"] == "ask" and r["kind"] == "NEW-QUEUED"]
    assert asks[0]["direction"] == "improved" and not asks[0]["filled"]


def test_improve_rests_one_tick_inside_a_wide_spread_only():
    wide = [book(0, 0.50, 0.53), book(900, 0.52, 0.54)]
    rows = npx.improve_joins(wide, [(10, 0.50, 1.0), (20, 0.53, 1.0)], START, T)
    bid = next(r for r in rows if r["side"] == "bid")
    ask = next(r for r in rows if r["side"] == "ask")
    assert bid["level"] == 0.51 and ask["level"] == 0.52
    assert bid["filled"] and ask["filled"]          # prints at the old touch go through ours
    assert abs(bid["clv"] - (0.53 - 0.51 - bid["fee"])) < 1e-12
    assert abs(ask["clv"] - (0.52 - 0.53 - ask["fee"])) < 1e-12
    tight = [book(0, 0.50, 0.51), book(900, 0.50, 0.51)]
    assert npx.improve_joins(tight, [], START, T) == []
    # one join per side per five minutes
    many = [book(30 * k, 0.50, 0.53) for k in range(21)]
    assert len([r for r in npx.improve_joins(many, [], START, T) if r["side"] == "bid"]) == 3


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
        for k in range(60):
            ts = start - 3600 + 30 * k
            bid = 0.50 if (k // 12) % 2 == 0 else 0.51      # the bid moves every 6 minutes
            conn.execute("INSERT INTO samples VALUES (?,?,?,?,?,?,?,?,?)",
                         (ts, g, "kalshi", bid, 0.53, 20, 5000, None, None))
            conn.execute("INSERT INTO samples VALUES (?,?,?,?,?,?,?,?,?)",
                         (ts + 1, g, "pm", 0.52, 0.53, 50, 50, None, None))
            conn.execute("INSERT INTO prints VALUES (?,?,?,?,?)", (g, ts + 15, bid, 10.0, "kalshi"))
    conn.commit()
    return conn


def test_score_matches_queue_joins_front_rows_and_main_prints_a_verdict(tmp_path, capsys):
    path = tmp_path / "q.sqlite"
    _db(path).close()
    conn = sqlite3.connect(path)
    acc = npx.score(conn)
    front = acc.pick("kalshi", "pm", lo=0.01, kind="NEW-FRONT")
    old = npx.sk.score(conn).pick("kalshi", "pm", lo=0.01, kind="NEW-PRICE")
    assert front["joins"] == old["joins"] > 0 and len(front["fills"]) == len(old["fills"])
    queued = acc.pick("kalshi", "pm", lo=0.01, kind="NEW-QUEUED")
    assert queued["joins"] == front["joins"] and 0 < len(queued["fills"]) <= len(front["fills"])
    split = sum(acc.pick("kalshi", "pm", lo=0.01, kind=f"NEW-QUEUED/{d}")["joins"]
                for d in ("improved", "retreated"))
    assert split == queued["joins"]
    assert acc.pick("kalshi", "pm", kind="IMPROVE")["joins"] > 0
    npx.main([str(path)])
    out = capsys.readouterr().out
    assert "VERDICT: FAIL sample" in out and "We make the new price" in out
