"""Skewed touch: does quoting only the side a second venue favours turn the
queue-counted touch maker positive? Scorer for
docs/SKEW_TOUCH_PREREG_2026-12-22.md. Read-only.

    python3 scripts/skew_touch.py data/queue_forward.sqlite

Reads a `sportsbot queue-log` database. Joins are those of
`scripts/queue_join.py` (unchanged). Each join gets an EDGE against a
reference venue's mid at the join: reference minus our price for a bid, our
price minus reference for an ask. The registered rule keeps Kalshi
JOIN-QUEUE joins whose edge against Polymarket main's mid is at least 1c.
One game is read at a time. Data only: nothing here places an order.
"""

from __future__ import annotations

import importlib.util
import sqlite3
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path


def _load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(f"{name}.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


qj = _load("queue_join")
ul = _load("us_main_lag")

CUT_TS = datetime(2026, 12, 22, tzinfo=timezone.utc).timestamp()
PRIMARY_EDGE = 0.01
MIN_FILLS, MIN_GAMES = 300, 60
EPS = 1e-9


def edge_of(join: dict, ref: list, ref_ts: list):
    """Reference mid minus our price (bid) or our price minus reference mid
    (ask); None when the reference has no usable quote at the join."""
    rm = ul.ref_mid(ref, ref_ts, join["ts"])
    if rm is None:
        return None
    return rm - join["level"] if join["side"] == "bid" else join["level"] - rm


def annotate(joins: list[dict], refs: dict) -> list[dict]:
    """Each join with `edge_<name>` for every reference book given."""
    stamps = {name: [s[0] for s in rows] for name, rows in refs.items()}
    for j in joins:
        for name, rows in refs.items():
            j[f"edge_{name}"] = edge_of(j, rows, stamps[name]) if rows else None
    return joins


def us_coarse_joins(us: list, start: float) -> list[dict]:
    """Joins at the Polymarket US touch, filled on its coarse tape only.

    `us` rows: (ts, bid, ask, bid_qty, ask_qty, traded, last_px), pre-start,
    oldest first. One join per side every qj.SPACING_S. Filled when a later
    sample inside qj.DEADLINE_S shows the trade counter up on the previous
    sample and the last print strictly through the level (the level was
    swept; queue position cannot matter). CLV: last two-sided pre-start mid
    minus the price, no fee.
    """
    if not us or not ul.two_sided(us[-1]):
        return []
    close = ul.mid(us[-1])
    out = []
    for side in ("bid", "ask"):
        last = -1e18
        for k, s in enumerate(us):
            if not ul.two_sided(s) or s[0] - last < qj.SPACING_S:
                continue
            last = s[0]
            level = s[1] if side == "bid" else s[2]
            t1 = min(s[0] + qj.DEADLINE_S, start)
            filled = False
            for i in range(k + 1, len(us)):
                e, prev = us[i], us[i - 1]
                if e[0] >= t1:
                    break
                if e[5] is None or prev[5] is None or e[6] is None or e[5] <= prev[5] + EPS:
                    continue
                if (e[6] < level - EPS) if side == "bid" else (e[6] > level + EPS):
                    filled = True
                    break
            row = {"kind": "US-COARSE", "ts": s[0], "side": side, "level": level,
                   "filled": filled, "clv": None, "fee": 0.0}
            if filled:
                row["clv"] = close - level if side == "bid" else level - close
            out.append(row)
    return out


BOUNDS = (-0.01 + 2 * EPS, 0.005, 0.01, 0.02)     # every edge threshold the report uses
AGAINST = BOUNDS[0]                               # "edge <= -1c": strictly below this


def edge_bin(e: float) -> int:
    """How many BOUNDS the edge reaches (so [lo, hi) ranges on BOUNDS are exact)."""
    return sum(1 for b in BOUNDS if e >= b - EPS)


class Acc:
    """Joins per (venue, kind, reference): unfilled joins as counts per edge
    bin, filled joins as rows, so the box never holds millions of dicts."""

    def __init__(self):
        self.count = defaultdict(int)     # (venue, kind, ref, sport, bin) -> joins
        self.fills = defaultdict(list)    # (venue, kind, ref) -> [(bin, game, sport, ts, clv, fee)]

    def add(self, venue: str, join: dict, game, sport: str, refs) -> None:
        for ref in refs:
            e = join.get(f"edge_{ref}")
            if e is None:
                continue
            b = edge_bin(e)
            self.count[(venue, join["kind"], ref, sport, b)] += 1
            if join["filled"]:
                self.fills[(venue, join["kind"], ref)].append(
                    (b, game, sport, join["ts"], join["clv"], join.get("fee") or 0.0))

    def pick(self, venue: str, ref: str, lo=None, hi=None, kind: str = "JOIN-QUEUE",
             sport=None) -> dict:
        """Joins whose edge on `ref` is in [lo, hi); lo and hi must be BOUNDS."""
        b0 = 0 if lo is None else BOUNDS.index(lo) + 1
        b1 = len(BOUNDS) if hi is None else BOUNDS.index(hi)
        joins = sum(n for (v, k, r, sp, b), n in self.count.items()
                    if (v, k, r) == (venue, kind, ref) and b0 <= b <= b1
                    and (sport is None or sp == sport))
        fills = [f for f in self.fills.get((venue, kind, ref), ())
                 if b0 <= f[0] <= b1 and (sport is None or f[2] == sport)]
        return {"joins": joins, "fills": fills}


def summarise(sel: dict, gross: bool = False) -> dict:
    by = defaultdict(list)
    for _b, game, _sp, _ts, clv, fee in sel["fills"]:
        by[game].append(clv + (fee if gross else 0.0))
    n = len(sel["fills"])
    return {"joins": sel["joins"], "fills": n, "games": len(by),
            "share": n / sel["joins"] if sel["joins"] else 0.0, "ci": ul.boot(by)}


def decide(sel: dict) -> dict:
    """The registered decision on the primary joins (net of fee)."""
    rep = summarise(sel)
    if rep["fills"] < MIN_FILLS or rep["games"] < MIN_GAMES:
        rep["verdict"] = "FAIL"
        rep["reason"] = f"sample {rep['fills']} fills / {rep['games']} games"
        return rep
    fills = sorted(sel["fills"], key=lambda f: f[3])
    h = len(fills) // 2
    rep["halves"] = [statistics.fmean(f[4] for f in part) for part in (fills[:h], fills[h:])]
    ok = rep["ci"] is not None and rep["ci"][0] > 0 and rep["ci"][1] > 0 and min(rep["halves"]) > 0
    rep["verdict"] = "PASS" if ok else "FAIL"
    if not ok:
        rep["reason"] = "mean / lower bound / halves not all above zero"
    return rep


def _samples(conn, gid, venue, start, cut):
    return conn.execute(
        "SELECT ts, bid, ask, bid_qty, ask_qty FROM samples WHERE game_id=? AND venue=? "
        "AND ts < ? AND ts < ? ORDER BY ts", (gid, venue, start, cut)).fetchall()


def _prints(conn, gid, venue, start, cut):
    return conn.execute(
        "SELECT ts, price, size FROM prints WHERE game_id=? AND venue=? AND ts < ? AND ts < ? "
        "ORDER BY ts", (gid, venue, start, cut)).fetchall()


def score(conn, cut_ts: float = CUT_TS) -> Acc:
    acc = Acc()
    games = conn.execute("SELECT game_id, sport, start_ts, k_ticker FROM games "
                         "WHERE start_ts < ? ORDER BY start_ts", (cut_ts,)).fetchall()
    for gid, sport, start, ticker in games:
        books = {v: _samples(conn, gid, v, start, cut_ts) for v in ("kalshi", "pm", "us")}
        if ticker and books["kalshi"]:
            js = qj.joins_for_game(books["kalshi"], _prints(conn, gid, "kalshi", start, cut_ts),
                                   start, ticker)
            for j in annotate(js, {"pm": books["pm"], "us": books["us"]}):
                if j["kind"] != "FRONT":
                    acc.add("kalshi", j, gid, sport, ("pm", "us"))
        if books["pm"] and books["kalshi"]:
            pp = _prints(conn, gid, "pm", start, cut_ts)
            if pp:
                js = qj.joins_for_game(books["pm"], pp, start, "")
                for j in annotate(js, {"kalshi": books["kalshi"]}):
                    if j["kind"] == "JOIN-QUEUE":
                        acc.add("pm", j, gid, sport, ("kalshi",))
        if books["us"]:
            us = conn.execute(
                "SELECT ts, bid, ask, bid_qty, ask_qty, traded, last_px FROM samples "
                "WHERE game_id=? AND venue='us' AND ts < ? AND ts < ? ORDER BY ts",
                (gid, start, cut_ts)).fetchall()
            for j in annotate(us_coarse_joins(us, start),
                              {"kalshi": books["kalshi"], "pm": books["pm"]}):
                acc.add("us", j, gid, sport, ("kalshi", "pm"))
    return acc


def _c(ci) -> str:
    return "-" if ci is None else f"{ci[0] * 100:+.2f}c [{ci[1] * 100:+.2f}, {ci[2] * 100:+.2f}]"


def _line(label: str, sel: dict, gross: bool = False) -> str:
    s = summarise(sel, gross=gross)
    return (f"  {label:<44} joins {s['joins']:7d} fill share {s['share']:6.2%} fills {s['fills']:6d}"
            f" games {s['games']:4d}  {_c(s['ci'])}")


def main(argv=None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    conn = sqlite3.connect(f"file:{argv[0]}?mode=ro", uri=True)
    acc = score(conn)
    e1 = PRIMARY_EDGE
    prim = acc.pick("kalshi", "pm", lo=e1)
    rep = decide(prim)
    halves = rep.get("halves")
    print(f"primary (Kalshi JOIN-QUEUE, main edge >= 1c, net): joins {rep['joins']} fills "
          f"{rep['fills']} games {rep['games']} fill share {rep['share']:.2%} CLV/fill {_c(rep['ci'])}"
          + (f" halves {halves[0] * 100:+.2f}c / {halves[1] * 100:+.2f}c" if halves else ""))
    print("VERDICT:", rep["verdict"], rep.get("reason", ""))
    print("Kalshi fills, main reference (net of maker fee unless marked gross):")
    print(_line("all joins with a main quote", acc.pick("kalshi", "pm")))
    print(_line("edge >= 1c, gross", prim, gross=True))
    print(_line("edge >= 0.5c", acc.pick("kalshi", "pm", lo=0.005)))
    print(_line("edge >= 2c", acc.pick("kalshi", "pm", lo=0.02)))
    print(_line("edge < 1c (complement)", acc.pick("kalshi", "pm", hi=e1)))
    print(_line("edge <= -1c (reference against us)", acc.pick("kalshi", "pm", hi=AGAINST)))
    print(_line("NEW-PRICE joins, edge >= 1c", acc.pick("kalshi", "pm", lo=e1, kind="NEW-PRICE")))
    print(_line("US mid as reference, edge >= 1c", acc.pick("kalshi", "us", lo=e1)))
    for sport in sorted({f[2] for f in prim["fills"]}):
        print(_line(f"edge >= 1c, {sport}", acc.pick("kalshi", "pm", lo=e1, sport=sport)))
    print("Main fills, Kalshi reference (gross; not tradeable from the US):")
    print(_line("all joins with a Kalshi quote", acc.pick("pm", "kalshi"), gross=True))
    print(_line("edge >= 1c", acc.pick("pm", "kalshi", lo=e1), gross=True))
    print(_line("edge < 1c", acc.pick("pm", "kalshi", hi=e1), gross=True))
    print("Polymarket US fills on its coarse tape (swept levels only, no fee):")
    for ref in ("kalshi", "pm"):
        print(_line(f"{ref} reference: all joins", acc.pick("us", ref, kind="US-COARSE")))
        print(_line(f"{ref} reference: edge >= 1c", acc.pick("us", ref, lo=e1, kind="US-COARSE")))
        print(_line(f"{ref} reference: edge < 1c", acc.pick("us", ref, hi=e1, kind="US-COARSE")))


if __name__ == "__main__":
    main()
