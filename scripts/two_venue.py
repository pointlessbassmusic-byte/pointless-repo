"""Kalshi vs Polymarket US on the same game: what the cheaper venue saves, and
whether opposite sides ever lock under $1. Scorer for
docs/TWO_VENUE_PREREG_2026-12-23.md. Read-only.

    python3 scripts/two_venue.py data/queue_forward.sqlite

Needs us_main_lag.py in the same directory. One game is read at a time.
Data only: nothing here places or prepares an order.
"""

from __future__ import annotations

import bisect
import importlib.util
import math
import sqlite3
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

_spec = importlib.util.spec_from_file_location("us_main_lag", Path(__file__).resolve().with_name("us_main_lag.py"))
ul = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ul)

CUT_TS = datetime(2026, 12, 23, tzinfo=timezone.utc).timestamp()
PAIR_TOL_S = 60.0
MID_MAX = 0.10
CONSEC_S = 90.0
COPY_S = 30.0                 # Polymarket US public books are cached copies up to this old
MIN_QTY = 10.0
WINDOW_S = 3 * 3600.0
US_FEE, K_FEE = 0.0695, 0.07
BUCKETS = ((1, "under 1 h"), (3, "1-3 h"), (8, "3-8 h"), (24, "8-24 h"), (float("inf"), "over 24 h"))


def us_cost(p: float) -> float:
    return p + US_FEE * p * (1 - p)


def k_cost(p: float) -> float:
    return p + K_FEE * p * (1 - p)


def k_cost_rounded(p: float) -> float:
    """Kalshi's fee rounded up to the cent on a ten-share order, per share."""
    return p + math.ceil(K_FEE * 10 * p * (1 - p) * 100 - 1e-9) / 100 / 10


def pairs(us: list, k: list) -> tuple[list, int]:
    """([(us sample, nearest Kalshi sample)], pairs set aside for mids >= 10c apart)."""
    k = [s for s in k if ul.two_sided(s)]
    kts = [s[0] for s in k]
    out, aside = [], 0
    for s in us:
        if not ul.two_sided(s) or not k:
            continue
        i = bisect.bisect_left(kts, s[0])
        near = min((k[j] for j in (i - 1, i) if 0 <= j < len(k)), key=lambda r: abs(r[0] - s[0]))
        if abs(near[0] - s[0]) > PAIR_TOL_S:
            continue
        if abs(ul.mid(s) - ul.mid(near)) >= MID_MAX - 1e-9:
            aside += 1
            continue
        out.append((s, near))
    return out, aside


def savings(u, k, cost=k_cost, min_qty: float = 0.0) -> list[float]:
    """Polymarket US cost minus the cheaper venue's, for the long and the short side."""
    out = []
    for up, uq, kp, kq in ((u[2], u[4], k[2], k[4]), (1 - u[1], u[3], 1 - k[1], k[3])):
        if (uq or 0.0) < min_qty:
            continue
        usc = us_cost(up)
        out.append(usc - min(usc, cost(kp)) if (kq or 0.0) >= min_qty else 0.0)
    return out


def locks(u, k) -> dict[str, float]:
    """{which venue is long: profit per share} for pairs under $1 with ten shares on each leg."""
    out = {}
    for name, ask, aq, bid, bq, ca, cb in (("us", u[2], u[4], k[1], k[3], us_cost, k_cost),
                                           ("kalshi", k[2], k[4], u[1], u[3], k_cost, us_cost)):
        edge = 1.0 - ca(ask) - cb(1 - bid)
        if edge > 1e-9 and (aq or 0.0) >= MIN_QTY and (bq or 0.0) >= MIN_QTY:
            out[name] = edge
    return out


def episodes(prs: list) -> list[dict]:
    """Runs of consecutive locked pairs. `n` pairs long, `edge` at the SECOND pair
    when there is one (the first an observer could act on), `moved` = venues whose
    quote changed as the run opened (None when nothing came before it), `fresh` =
    still locked on a later pair whose US quote had changed or, COPY_S on, must
    have been read again."""
    out, live, prev = [], {}, None
    for u, k in prs:
        now = locks(u, k)
        if prev is not None and u[0] - prev[0][0] > CONSEC_S:
            live, prev = {}, None
        for name in list(live):
            if name not in now:
                del live[name]
        for name, edge in now.items():
            if name in live:
                live[name]["n"] += 1
                if live[name]["n"] == 2:
                    live[name]["edge"] = edge
                live[name]["fresh"] |= u[0] - live[name]["ts"] >= COPY_S or u[1:] != live[name]["us"]
                continue
            moved = None if prev is None else (prev[0][1:3] != u[1:3]) + (prev[1][1:3] != k[1:3])
            live[name] = {"ts": u[0], "n": 1, "edge": edge, "long": name, "moved": moved,
                          "fresh": False, "us": u[1:]}
            out.append(live[name])
        prev = (u, k)
    return out


def lasting_savings(prs: list) -> list[float]:
    """Each pair's savings, counting only what the next pair with a re-read US
    quote still shows: the smaller of the two. Pairs with no such next are left out."""
    out = []
    for (u, k), (u2, k2) in zip(prs, prs[1:]):
        gap = u2[0] - u[0]
        if gap <= CONSEC_S and (gap >= COPY_S or u2[1:] != u[1:]):
            out += [min(a, b) for a, b in zip(savings(u, k), savings(u2, k2))]
    return out


def bucket(h: float) -> str:
    return next(name for top, name in BUCKETS if h < top)


def score(conn, cut_ts: float = CUT_TS) -> dict:
    r = {"save": {}, "save_q": {}, "save_r": {}, "save_l": {}, "sport": {}, "bucket": defaultdict(dict), "aside": 0, "aside_games": 0,
         "eps": [], "eps_all": [], "days": set(), "games": 0, "pairs": 0, "cheaper": [0, 0]}
    for gid, sport, start in ul.load_games(conn, float("inf")):
        k = ul.samples(conn, gid, "kalshi", min(cut_ts, start))
        if not k:
            continue
        prs, aside = pairs(ul.samples(conn, gid, "us", min(cut_ts, start)), k)
        r["aside"] += aside
        r["aside_games"] += aside > 0
        if not prs:
            continue
        for e in episodes(prs):
            r["eps_all"].append({**e, "game": gid, "sport": sport, "h": (start - e["ts"]) / 3600})
        by = defaultdict(list)
        for u, kk in prs:
            by[bucket((start - u[0]) / 3600)] += savings(u, kk)
        for b, v in by.items():
            r["bucket"][b][gid] = [statistics.fmean(v)]
        prs = [p for p in prs if start - p[0][0] <= WINDOW_S]
        if not prs:
            continue
        r["games"] += 1
        r["pairs"] += len(prs)
        r["sport"][gid] = sport
        r["days"] |= {datetime.fromtimestamp(u[0], timezone.utc).date() for u, _ in prs}
        r["eps"] += [{**e, "game": gid, "sport": sport} for e in episodes(prs)]
        v = [x for p in prs for x in savings(*p)]
        r["save"][gid] = [statistics.fmean(v)]
        r["cheaper"][0] += sum(x > 1e-12 for x in v)
        r["cheaper"][1] += len(v)
        v = lasting_savings(prs)
        if v:
            r["save_l"][gid] = [statistics.fmean(v)]
        for key, kw in (("save_q", {"min_qty": MIN_QTY}), ("save_r", {"cost": k_cost_rounded})):
            v = [x for p in prs for x in savings(*p, **kw)]
            if v:
                r[key][gid] = [statistics.fmean(v)]
    return r


def verdict_a(save: dict) -> tuple[str, object]:
    ci = ul.boot(save)
    ok = ci is not None and len(save) >= 200 and ci[0] >= 0.003 and ci[1] > 0.0015
    return ("PASS" if ok else "FAIL" if len(save) >= 200 else "NOT ENOUGH GAMES"), ci


def verdict_b(eps: list, days: int) -> tuple[str, int]:
    n = sum(e["n"] >= 2 for e in eps)
    return ("NOT ENOUGH DAYS" if days < 14 else "PASS" if n >= days else "FAIL"), n


def _eps(eps: list) -> str:
    two = [e for e in eps if e["n"] >= 2]
    txt = f"episodes {len(two)} in {len({e['game'] for e in two})} games, one-pair gaps {len(eps) - len(two)}"
    if two:
        txt += (f", median edge {statistics.median(e['edge'] for e in two) * 100:.2f}c/share, "
                f"only one venue moved {sum(e['moved'] == 1 for e in two)}, "
                f"still there after a US re-read {sum(e['fresh'] for e in two)}")
    return txt


def main(argv=None) -> None:
    argv = sys.argv[1:] if argv is None else argv
    r = score(sqlite3.connect(f"file:{argv[0]}?mode=ro", uri=True))
    print(f"games on both venues {r['games']}, pairs {r['pairs']}, days {len(r['days'])} "
          f"(last 3 h before start; cut {ul._d(CUT_TS)})")
    print(f"set aside, mids 10c+ apart: {r['aside']} pairs in {r['aside_games']} games (all hours)")
    v, ci = verdict_a(r["save"])
    print(f"(a) best price saves {ul._c(ci)} a share over {len(r['save'])} games; Kalshi cheaper on "
          f"{r['cheaper'][0]}/{r['cheaper'][1]} quotes")
    print("VERDICT (a):", v)
    v, _ = verdict_b(r["eps"], len(r["days"]))
    print(f"(b) {_eps(r['eps'])}")
    print("VERDICT (b):", v)
    print("for information (Polymarket US quotes are cached copies up to 30 s old; no quote age is stored):")
    for key, name in (("save_l", "(a) still there on re-read"), ("save_q", "(a) 10+ shares shown"),
                       ("save_r", "(a) Kalshi fee rounded up")):
        print(f"  {name:<26} games {len(r[key]):4d}  {ul._c(ul.boot(r[key]))}")
    for sport in sorted(set(r["sport"].values())):
        sub = {g: x for g, x in r["save"].items() if r["sport"][g] == sport}
        print(f"  {sport:<26} games {len(sub):4d}  {ul._c(ul.boot(sub))}  "
              f"{_eps([e for e in r['eps'] if e['sport'] == sport])}")
    for _, b in BUCKETS:
        if r["bucket"].get(b):
            print(f"  {b:<26} games {len(r['bucket'][b]):4d}  {ul._c(ul.boot(r['bucket'][b]))}  "
                  f"{_eps([e for e in r['eps_all'] if bucket(e['h']) == b])}")


if __name__ == "__main__":
    main()
