"""Does Polymarket US lag Polymarket main? Scorer for
docs/US_MAIN_LAG_PREREG_2026-12-22.md. Read-only.

    python3 scripts/us_main_lag.py data/queue_forward.sqlite

Reads a `sportsbot queue-log` database (`games`; `samples` with venue
'us' | 'pm' | 'kalshi', every price in the US venue's long frame). For each
pre-start US sample it compares the US quote with the reference venue's mid;
when the gap is at least theta it takes the US quote at the NEXT US sample
(if the gap still holds there) and values the contract at the US close, net
of the full US taker fee. One game is read at a time, so memory stays small
on the box. Data only: nothing here places or prepares an order.
"""

from __future__ import annotations

import bisect
import random
import sqlite3
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone

CUT_TS = datetime(2026, 12, 22, tzinfo=timezone.utc).timestamp()
PRE_START_S = 120.0
CLOSE_SPREAD_MAX = 0.05
RAIL = 0.03
REF_TOL_S = 15.0
REF_SPREAD_MAX = 0.03
NEXT_MAX_S = 90.0
MIN_TOUCH_QTY = 10.0
SPACING_S = 600.0
MARK_TOL_S = 60.0
TAKER_THETA = 0.0695          # full US API taker rate; the 2026 rebate is ignored
BOOT_N, BOOT_SEED = 2000, 19

# (name, reference venue, theta, entry 'next' | 'same', mark: None = US close, else seconds)
PRIMARY = ("primary main theta 0.03", "pm", 0.03, "next", None)
CONFIGS = (
    PRIMARY,
    ("main theta 0.02", "pm", 0.02, "next", None),
    ("main theta 0.05", "pm", 0.05, "next", None),
    ("kalshi theta 0.03", "kalshi", 0.03, "next", None),
    ("main theta 0.03, mark +90 s", "pm", 0.03, "next", 90.0),
    ("main theta 0.03, mark +7.5 min", "pm", 0.03, "next", 450.0),
    ("main theta 0.03, same-sample entry", "pm", 0.03, "same", None),
)


def fee(p: float) -> float:
    return TAKER_THETA * p * (1.0 - p)


def two_sided(s) -> bool:
    return s[1] is not None and s[2] is not None and 0.0 < s[1] < s[2] < 1.0


def mid(s) -> float:
    return (s[1] + s[2]) / 2.0


def us_close(us: list, start: float):
    """Mid of the last US sample before the start, refused when one-sided,
    wider than CLOSE_SPREAD_MAX or at the rail."""
    pre = [s for s in us if s[0] < start]
    if not pre or not two_sided(pre[-1]):
        return None
    s = pre[-1]
    m = mid(s)
    if s[2] - s[1] > CLOSE_SPREAD_MAX or not (RAIL < m < 1.0 - RAIL):
        return None
    return m


def ref_mid(ref: list, ref_ts: list, ts: float):
    """Mid of the reference sample nearest ts within REF_TOL_S, two-sided and
    no wider than REF_SPREAD_MAX; else None."""
    if not ref:
        return None
    i = bisect.bisect_left(ref_ts, ts)
    best = None
    for j in (i - 1, i):
        if 0 <= j < len(ref) and abs(ref_ts[j] - ts) <= REF_TOL_S:
            if best is None or abs(ref_ts[j] - ts) < abs(ref_ts[best] - ts):
                best = j
    if best is None:
        return None
    s = ref[best]
    if not two_sided(s) or s[2] - s[1] > REF_SPREAD_MAX:
        return None
    return mid(s)


def us_mid_at(us: list, us_ts: list, ts: float, start: float):
    """US mid at the first sample at or after ts (within MARK_TOL_S, before
    the start)."""
    i = bisect.bisect_left(us_ts, ts)
    if i >= len(us):
        return None
    s = us[i]
    if s[0] - ts > MARK_TOL_S or s[0] >= start or not two_sided(s):
        return None
    return mid(s)


def entries(game: tuple, us: list, ref: list, theta: float, entry: str = "next",
            mark=None) -> list[dict]:
    """Entries for one game under one rule. `us`/`ref` rows are
    (ts, bid, ask, bid_qty, ask_qty), oldest first."""
    gid, sport, start = game
    close = us_close(us, start)
    if close is None:
        return []
    us_ts = [s[0] for s in us]
    ref_ts = [s[0] for s in ref]
    last = {}
    out = []
    for k, s in enumerate(us):
        if s[0] > start - PRE_START_S:
            break
        if not two_sided(s):
            continue
        rm = ref_mid(ref, ref_ts, s[0])
        if rm is None:
            continue
        for side in ("long", "short"):
            gap = rm - s[2] if side == "long" else s[1] - rm
            if gap < theta:
                continue
            if entry == "next":
                if k + 1 >= len(us):
                    continue
                e = us[k + 1]
                if e[0] - s[0] > NEXT_MAX_S or e[0] > start - PRE_START_S or not two_sided(e):
                    continue
            else:
                e = s
            if side == "long":
                if rm - e[2] < theta or (e[4] or 0.0) < MIN_TOUCH_QTY:
                    continue
                price = e[2]
            else:
                if e[1] - rm < theta or (e[3] or 0.0) < MIN_TOUCH_QTY:
                    continue
                price = 1.0 - e[1]
            if e[0] - last.get(side, -1e18) < SPACING_S:
                continue
            if mark is None:
                v_long = close
            else:
                v_long = us_mid_at(us, us_ts, e[0] + mark, start)
                if v_long is None:
                    continue
            value = (v_long if side == "long" else 1.0 - v_long) - price - fee(price)
            last[side] = e[0]
            out.append({"game": gid, "sport": sport, "ts": e[0], "side": side,
                        "price": price, "value": value})
    return out


def follow(game: tuple, us: list, ref: list, horizon: float) -> list[tuple]:
    """(gap, US mid change over horizon) pairs: gap = ref mid - US mid."""
    _, _, start = game
    us_ts = [s[0] for s in us]
    ref_ts = [s[0] for s in ref]
    out = []
    for s in us:
        if s[0] > start - PRE_START_S - horizon:
            break
        if not two_sided(s):
            continue
        rm = ref_mid(ref, ref_ts, s[0])
        later = us_mid_at(us, us_ts, s[0] + horizon, start)
        if rm is None or later is None:
            continue
        out.append((rm - mid(s), later - mid(s)))
    return out


def boot(by_game: dict, n: int = BOOT_N, seed: int = BOOT_SEED):
    """(mean, lo, hi) of the per-row mean, resampling games; None under 2 games."""
    keys = [k for k, v in by_game.items() if v]
    if len(keys) < 2:
        return None
    rows = [x for k in keys for x in by_game[k]]
    est = sum(rows) / len(rows)
    rng = random.Random(seed)
    means = []
    for _ in range(n):
        tot = cnt = 0
        for _k in range(len(keys)):
            v = by_game[keys[rng.randrange(len(keys))]]
            tot += sum(v)
            cnt += len(v)
        means.append(tot / cnt)
    means.sort()
    return est, means[int(0.025 * n)], means[int(0.975 * n) - 1]


def summarise(rows: list[dict]) -> dict:
    by = defaultdict(list)
    for r in rows:
        by[r["game"]].append(r["value"])
    return {"n": len(rows), "games": len(by), "ci": boot(by)}


def decide(rows: list[dict]) -> dict:
    s = summarise(rows)
    rep = dict(s)
    if s["n"] < 100 or s["games"] < 40:
        rep["verdict"], rep["reason"] = "FAIL", f"sample {s['n']} entries / {s['games']} games"
        return rep
    rows = sorted(rows, key=lambda r: r["ts"])
    h = len(rows) // 2
    halves = [statistics.fmean(r["value"] for r in part) for part in (rows[:h], rows[h:])]
    rep["halves"] = halves
    ok = s["ci"] is not None and s["ci"][0] > 0 and s["ci"][1] > 0 and min(halves) > 0
    rep["verdict"] = "PASS" if ok else "FAIL"
    if not ok:
        rep["reason"] = "mean / lower bound / halves not all above zero"
    return rep


def slope(pairs: list[tuple]):
    if len(pairs) < 3:
        return None
    xs = [p[0] for p in pairs]
    ys = [p[1] for p in pairs]
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    sxx = sum((x - mx) ** 2 for x in xs)
    return None if sxx == 0 else sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx


def load_games(conn, cut_ts: float = CUT_TS) -> list[tuple]:
    return conn.execute(
        "SELECT game_id, sport, start_ts FROM games WHERE start_ts < ? ORDER BY start_ts",
        (cut_ts,)).fetchall()


def samples(conn, gid: int, venue: str, cut_ts: float = CUT_TS) -> list[tuple]:
    return conn.execute(
        "SELECT ts, bid, ask, bid_qty, ask_qty FROM samples WHERE game_id = ? AND venue = ? "
        "AND ts < ? ORDER BY ts", (gid, venue, cut_ts)).fetchall()


def score(conn, cut_ts: float = CUT_TS, configs=CONFIGS):
    rows = {c[0]: [] for c in configs}
    fol = {90.0: [], 450.0: []}
    first = last = None
    n_games = 0
    for game in load_games(conn, cut_ts):
        us = samples(conn, game[0], "us", cut_ts)
        if not us:
            continue
        refs = {v: samples(conn, game[0], v, cut_ts) for v in {c[1] for c in configs}}
        if not refs.get("pm"):
            continue
        n_games += 1
        first = us[0][0] if first is None else min(first, us[0][0])
        last = us[-1][0] if last is None else max(last, us[-1][0])
        for name, ref, theta, entry, mark in configs:
            rows[name] += entries(game, us, refs.get(ref) or [], theta, entry, mark)
        for h in fol:
            fol[h] += follow(game, us, refs["pm"], h)
    return rows, fol, n_games, first, last


def _c(ci) -> str:
    return "-" if ci is None else f"{ci[0] * 100:+.2f}c [{ci[1] * 100:+.2f}, {ci[2] * 100:+.2f}]"


def _d(ts) -> str:
    return "-" if ts is None else datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


def main(argv=None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    conn = sqlite3.connect(f"file:{argv[0]}?mode=ro", uri=True)
    rows, fol, n_games, first, last = score(conn)
    print(f"games with US and main books {n_games}, US samples {_d(first)}..{_d(last)} "
          f"(cut {_d(CUT_TS)})")
    rep = decide(rows[PRIMARY[0]])
    halves = rep.get("halves")
    print(f"{PRIMARY[0]}: entries {rep['n']} games {rep['games']} net CLV/contract {_c(rep['ci'])}"
          + (f" halves {halves[0] * 100:+.2f}c / {halves[1] * 100:+.2f}c" if halves else ""))
    print("VERDICT:", rep["verdict"], rep.get("reason", ""))
    for name, *_ in CONFIGS[1:]:
        s = summarise(rows[name])
        print(f"  {name:<36} entries {s['n']:5d} games {s['games']:4d}  {_c(s['ci'])}")
    by_sport = defaultdict(list)
    for r in rows[PRIMARY[0]]:
        by_sport[r["sport"]].append(r)
    for sport, rs in sorted(by_sport.items()):
        s = summarise(rs)
        print(f"  primary, {sport:<27} entries {s['n']:5d} games {s['games']:4d}  {_c(s['ci'])}")
    for h, pairs in fol.items():
        b = slope(pairs)
        print(f"  follow-through {int(h):>4d} s: US mid change on (main - US) gap, slope "
              f"{'-' if b is None else f'{b:+.3f}'} over {len(pairs)} samples")


if __name__ == "__main__":
    main()
