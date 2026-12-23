"""New-price joins with the queue counted. Scorer for
docs/NEW_PRICE_PREREG_2026-12-22.md. Read-only.

    python3 scripts/new_price.py data/queue_forward.sqlite

Takes the NEW-PRICE joins of `scripts/queue_join.py` (a $1 order placed at
a sample whose Kalshi touch moved to a new price) and re-scores each with
the size displayed at that level counted as the queue ahead. The registered
rule keeps those whose edge against Polymarket main's mid is at least 1c.
Also reports the front-of-queue version (the earlier +0.54c row) and joins
where we make the new price ourselves, one tick inside a wide spread.
One game is read at a time. Data only: nothing here places an order.
"""

from __future__ import annotations

import bisect
import importlib.util
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path


def _load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sk = _load("skew_touch")
qj, ul = sk.qj, sk.ul

CUT_TS = datetime(2026, 12, 22, tzinfo=timezone.utc).timestamp()
TICK = 0.01
EPS = 1e-9


def _score(row: dict, close: float, ticker: str) -> dict:
    """CLV and fee for a filled join, exactly as queue_join scores one."""
    if row["filled"]:
        if row["side"] == "bid":
            price, clv = row["level"], close - row["level"]
        else:
            price, clv = 1.0 - row["level"], row["level"] - close
        row["fee"] = qj.kalshi_maker_fee_per_share(ticker or "", price=price)
        row["clv"] = clv - row["fee"]
    return row


def new_price_joins(samples: list, prints: list, start: float, ticker: str) -> list[dict]:
    """queue_join's NEW-PRICE joins, each as NEW-FRONT (nothing ahead, as
    registered there) and NEW-QUEUED (the displayed size at the new level is
    ahead). `direction` is 'improved' (a better price for that side) or
    'retreated'. A join with no displayed size has no NEW-QUEUED row."""
    if not samples or samples[-1][1] is None or samples[-1][2] is None:
        return []
    close = (samples[-1][1] + samples[-1][2]) / 2.0
    idx = {}
    for i, s in enumerate(samples):
        idx.setdefault(s[0], i)
    pts = [p[0] for p in prints]
    out = []
    for j in qj.joins_for_game(samples, prints, start, ticker):
        if j["kind"] != "NEW-PRICE":
            continue
        i = idx[j["ts"]]
        col, qcol = (1, 3) if j["side"] == "bid" else (2, 4)
        prev = samples[i - 1][col] if i > 0 else None
        if prev is None:
            direction = "unknown"
        elif (j["level"] > prev) if j["side"] == "bid" else (j["level"] < prev):
            direction = "improved"
        else:
            direction = "retreated"
        out.append(dict(j, kind="NEW-FRONT", direction=direction))
        qty = samples[i][qcol]
        if qty is None:
            continue
        filled = qj._fills(prints, j["ts"], min(j["ts"] + qj.DEADLINE_S, start), j["side"],
                           j["level"], float(qty), first=bisect.bisect_right(pts, j["ts"]))
        row = {"kind": "NEW-QUEUED", "direction": direction, "filled": filled, "clv": None,
               "ts": j["ts"], "side": j["side"], "level": j["level"], "queue": float(qty)}
        out.append(_score(row, close, ticker))
    return out


def improve_joins(samples: list, prints: list, start: float, ticker: str) -> list[dict]:
    """We make the new price: at a sample whose spread is two ticks or wider,
    rest one tick inside it with nothing ahead. One per side every
    qj.SPACING_S; filled by any later print at or through the price."""
    if not samples or samples[-1][1] is None or samples[-1][2] is None:
        return []
    close = (samples[-1][1] + samples[-1][2]) / 2.0
    pts = [p[0] for p in prints]
    out = []
    for side in ("bid", "ask"):
        last = -1e18
        for ts, bid, ask, _bq, _aq in samples:
            if bid is None or ask is None or not (0.0 < bid < ask < 1.0):
                continue
            if ask - bid < 2 * TICK - EPS or ts - last < qj.SPACING_S:
                continue
            last = ts
            level = round(bid + TICK, 4) if side == "bid" else round(ask - TICK, 4)
            filled = qj._fills(prints, ts, min(ts + qj.DEADLINE_S, start), side, level, 0.0,
                               first=bisect.bisect_right(pts, ts))
            row = {"kind": "IMPROVE", "direction": "improved", "filled": filled, "clv": None,
                   "ts": ts, "side": side, "level": level, "queue": 0.0}
            out.append(_score(row, close, ticker))
    return out


def score(conn, cut_ts: float = CUT_TS):
    acc = sk.Acc()
    games = conn.execute("SELECT game_id, sport, start_ts, k_ticker FROM games "
                         "WHERE start_ts < ? AND k_ticker IS NOT NULL ORDER BY start_ts",
                         (cut_ts,)).fetchall()
    for gid, sport, start, ticker in games:
        book = sk._samples(conn, gid, "kalshi", start, cut_ts)
        if not book:
            continue
        prints = sk._prints(conn, gid, "kalshi", start, cut_ts)
        ref = {"pm": sk._samples(conn, gid, "pm", start, cut_ts)}
        joins = new_price_joins(book, prints, start, ticker) + improve_joins(book, prints, start, ticker)
        for j in sk.annotate(joins, ref):
            acc.add("kalshi", j, gid, sport, ("pm",))
            if j["kind"] == "NEW-QUEUED":
                acc.add("kalshi", dict(j, kind=f"NEW-QUEUED/{j['direction']}"), gid, sport, ("pm",))
    return acc


def main(argv=None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    conn = sqlite3.connect(f"file:{argv[0]}?mode=ro", uri=True)
    acc = score(conn)
    e1 = sk.PRIMARY_EDGE
    pick = lambda kind, **kw: acc.pick("kalshi", "pm", kind=kind, **kw)  # noqa: E731
    prim = pick("NEW-QUEUED", lo=e1)
    rep = sk.decide(prim)
    halves = rep.get("halves")
    print(f"primary (Kalshi new-price joins, queue counted, main edge >= 1c, net): joins "
          f"{rep['joins']} fills {rep['fills']} games {rep['games']} fill share {rep['share']:.2%} "
          f"CLV/fill {sk._c(rep['ci'])}"
          + (f" halves {halves[0] * 100:+.2f}c / {halves[1] * 100:+.2f}c" if halves else ""))
    print("VERDICT:", rep["verdict"], rep.get("reason", ""))
    print("New-price joins, queue counted (net of maker fee unless marked gross):")
    print(sk._line("edge >= 1c, gross", prim, gross=True))
    print(sk._line("all with a main quote", pick("NEW-QUEUED")))
    print(sk._line("edge < 1c", pick("NEW-QUEUED", hi=e1)))
    print(sk._line("edge >= 1c, touch improved", pick("NEW-QUEUED/improved", lo=e1)))
    print(sk._line("edge >= 1c, touch retreated", pick("NEW-QUEUED/retreated", lo=e1)))
    for sport in sorted({f[2] for f in prim["fills"]}):
        print(sk._line(f"edge >= 1c, {sport}", pick("NEW-QUEUED", lo=e1, sport=sport)))
    print("Front of queue (nothing ahead; the earlier row):")
    print(sk._line("edge >= 1c", pick("NEW-FRONT", lo=e1)))
    print("We make the new price (one tick inside a spread of 2+ ticks, nothing ahead):")
    print(sk._line("all with a main quote", pick("IMPROVE")))
    print(sk._line("edge >= 1c", pick("IMPROVE", lo=e1)))
    print(sk._line("edge >= 1c, gross", pick("IMPROVE", lo=e1), gross=True))
    print(sk._line("edge < 1c", pick("IMPROVE", hi=e1)))


if __name__ == "__main__":
    main()
