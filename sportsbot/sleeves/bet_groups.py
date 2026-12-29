"""Which kind of streak, which kind of gap: the live coin bets split in two, for the live report.

Registered 2026-12-28 (docs/COIN_PATTERNS_2026-12-28.md). Two splits looked good in past prices and must now hold up on
real bets before any size follows them:

* streak bets: STEADY when the last three 5-minute windows before the bet all went the streak's way, else CHOPPY;
* no-streak bets: STRONG when the gap is 30c or more, or another coin stood 20c+ away on the same side at that minute,
  else WEAK.

Labels come from public prices after the window is over (`label`: Coinbase minutes, Kalshi one-minute quotes), into a
file of their own. The bots never read them: this module cannot place, size or stop a bet. A bet whose prices cannot be
read stays unlabelled and is counted.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from collections import defaultdict
from typing import Any, Callable, Iterable, Optional

from sportsbot.sleeves.base import clustered_mean
from sportsbot.sleeves.crypto15 import REGISTERED, WINDOW_S, _arm, ticker_for

DB = "data/bet_groups.sqlite"
COUNT_FROM = 1798509600                                    # 2026-12-29T02:00:00Z: only bets from here on are judged
JUDGE_AT, T_BAR = 800, 1.65                                # once, on Kalshi, when the smaller group has this many finished bets
BIG_GAP, FAR = 0.30, 0.20
COINS = (*REGISTERED, "KXXRP15M", "KXDOGE15M", "KXNEAR15M", "KXZEC15M", "KXBNB15M", "KXHYPE15M")
PAIRS = {"streak": ("steady streak", "choppy streak"), "gap": ("no streak, big gap or 2+ coins", "no streak, small gap alone")}
BLOCK_S, TRIES, SPACING_S, BUDGET_S = 4 * 3600, 3, 0.35, 40.0
SPREAD_MAX = 0.03
CREATE = "CREATE TABLE IF NOT EXISTS seen (key TEXT PRIMARY KEY, value TEXT, tries INTEGER NOT NULL DEFAULT 0)"


def _get(url: str, params: dict) -> Any:
    import httpx
    r = httpx.get(url, params=params, timeout=10.0)
    r.raise_for_status()
    return r.json()


def bets(store: Any) -> list[dict]:
    """A coin bot's finished live bets, with what its own book knows of each."""
    gaps = {o["market"]: o["raw"] for o in store.orders("live") if o["purpose"] == "entry"}
    out = []
    for p in store.positions("live"):
        arm, raw = _arm(p), p["raw"]
        kind = "streak" if arm in ("t967", "wide15") else "gap" if arm == "breakaway" else None
        if p["closed"] is None or kind is None or not raw.get("window_open") or not float(p["size"] or 0) or not store.counts(p):
            continue
        o = gaps.get(p["market"]) or {}
        out.append({"kind": kind, "series": raw.get("series") or p["grp"], "w": int(raw["window_open"]), "way": raw.get("direction"),
                    "gap": o.get("gap"), "minute": o.get("minute"), "pnl": float(p["pnl"] or 0), "size": float(p["size"])})
    return out


def _key(b: dict) -> str:
    return f"path:{b['series']}:{b['w']}" if b["kind"] == "streak" else f"gaps:{b['w']}:{b['minute']}"


def group(b: dict, seen: dict) -> Optional[int]:
    """0 = the group past prices favour, 1 = the other, None = not known (yet)."""
    if b["kind"] == "gap":
        if b["gap"] is None or b["minute"] is None:
            return None
        if abs(b["gap"]) >= BIG_GAP - 1e-9:
            return 0
    got = seen.get(_key(b))
    if got is None:
        return None
    if b["kind"] == "streak":
        return None if b["way"] not in ("yes", "no") else 0 if got == [b["way"]] * 3 else 1
    sign = 1 if b["gap"] > 0 else -1
    return 0 if any(c != b["series"] and g * sign >= FAR - 1e-9 for c, g in got.items()) else 1


# ---------------------------------------------------------------- the labels
def paths(series: str, windows: Iterable[int], get: Callable = _get) -> dict[int, list[str]]:
    """{window: which way each of the three 5-minute windows before it went}, from Coinbase minutes. A candle is stamped
    by its OPEN time, so the price at t is the open of the one stamped t, or the close of the one before it."""
    ws = sorted(windows)
    rows = get(f"https://api.exchange.coinbase.com/products/{series[2:-3]}-USD/candles",
               {"granularity": 60, "start": ws[0] - WINDOW_S - 60, "end": ws[-1]})
    px = {int(r[0]) + 60: float(r[4]) for r in rows}
    px.update({int(r[0]): float(r[3]) for r in rows})
    out = {}
    for w in ws:
        p = [px.get(w - 300 * k) for k in (3, 2, 1, 0)]
        if None not in p:
            out[w] = ["yes" if b > a else "no" if b < a else "flat" for a, b in zip(p, p[1:])]
    return out


def gaps(windows: Iterable[int], get: Callable = _get) -> dict[int, dict[int, dict[str, float]]]:
    """{window: {minute: {coin: its YES mid less the mean of BTC, ETH and SOL (the other two for one of those)}}}"""
    ws = sorted(windows)
    names = {ticker_for(c, w + WINDOW_S): (c, w) for w in ws for c in COINS}
    d = get("https://api.elections.kalshi.com/trade-api/v2/markets/candlesticks",
            {"market_tickers": ",".join(names), "start_ts": ws[0], "end_ts": ws[-1] + WINDOW_S, "period_interval": 1})
    mids: dict[tuple, dict[str, float]] = defaultdict(dict)
    for m in d.get("markets") or []:
        c, w = names.get(m.get("market_ticker"), (None, None))
        for k in m.get("candlesticks") or [] if c else []:
            bid, ask = (float((k.get(s) or {}).get("close_dollars") or 0) for s in ("yes_bid", "yes_ask"))
            if 0 < bid < ask < 1 and ask - bid <= SPREAD_MAX + 1e-9:
                mids[w, (int(k["end_period_ts"]) - w) // 60][c] = (bid + ask) / 2
    out: dict[int, dict[int, dict[str, float]]] = defaultdict(dict)
    for (w, minute), have in mids.items():
        if minute not in (2, 3, 4) or any(c not in have for c in REGISTERED):
            continue
        out[w][minute] = {}
        for c, v in have.items():
            peers = [have[x] for x in REGISTERED if x != c]
            out[w][minute][c] = round(v - sum(peers) / len(peers), 4)
    return out


def _open(path: str) -> sqlite3.Connection:
    c = sqlite3.connect(path, timeout=10)
    c.execute(CREATE)
    return c


def label(todo: list[dict], path: str = DB, get: Callable = _get, clock: Callable = time.time, sleep: Callable = time.sleep) -> dict:
    """Read the prices behind bets that have no label yet, newest first, for at most `BUDGET_S`. A price the source
    does not have is asked for three times in all; a refused read costs no try, and three of them end that source's turn."""
    c, t0, stat = _open(path), clock(), {"reads": 0, "path": 0, "gaps": 0}
    try:
        have = {k: (v, n) for k, v, n in c.execute("SELECT key, value, tries FROM seen")}
        need = {_key(b): b for b in todo if group(b, {}) is None and (b["kind"] == "streak" or b["minute"] is not None)
                and have.get(_key(b), (None, 0))[0] is None and have.get(_key(b), (None, 0))[1] < TRIES}
        jobs: dict[tuple, set] = defaultdict(set)
        for b in need.values():                            # one read covers four hours of a coin, or six windows of every coin
            jobs[("path", b["series"], b["w"] // BLOCK_S) if b["kind"] == "streak" else ("gaps", "", b["w"] // 5400)].add(b["w"])
        for (kind, series, _), ws in sorted(jobs.items(), key=lambda j: -max(j[1])):
            if clock() - t0 > BUDGET_S:
                break
            if stat[kind] >= 3:
                continue
            got: dict[str, Any] = {}
            stat["reads"] += 1
            try:
                if kind == "path":
                    got = {f"path:{series}:{w}": v for w, v in paths(series, ws, get).items()}
                else:
                    got = {f"gaps:{w}:{m}": v for w, by in gaps(ws, get).items() for m, v in by.items()}
            except Exception:                              # noqa: BLE001 — a refused read is no label, never a guess
                stat[kind] += 1
                sleep(SPACING_S)
                continue
            for k, b in need.items():
                if b["w"] in ws and (b["kind"] == "streak") == (kind == "path") and (kind != "path" or b["series"] == series):
                    c.execute("INSERT INTO seen VALUES (?, ?, 1) ON CONFLICT(key) DO UPDATE SET value = excluded.value, tries = tries + 1",
                              (k, json.dumps(got[k]) if k in got else None))
            c.commit()
            sleep(SPACING_S)
        return stat
    finally:
        c.close()


def seen(path: str = DB) -> dict:
    if not os.path.exists(path):
        return {}
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    try:
        return {k: json.loads(v) for k, v in c.execute("SELECT key, value FROM seen WHERE value IS NOT NULL")}
    finally:
        c.close()


# ---------------------------------------------------------------- the counts
def _sum(rows: list[dict]) -> dict:
    m = clustered_mean([(b["w"], 100 * b["pnl"] / b["size"]) for b in rows])
    return {"won": sum(b["pnl"] > 0 for b in rows), "finished": len(rows), "pnl": round(sum(b["pnl"] for b in rows), 2),
            "cents_a_contract": round(m["mean"], 2) if m else None}


def split(rows: list[dict], known: dict) -> dict:
    """{group: {"since": ..., "before": ...}}, and how many bets have no label."""
    out: dict[str, Any] = {"unlabelled": 0}
    by: dict[str, list] = defaultdict(list)
    for b in rows:
        g = group(b, known)
        if g is None:
            out["unlabelled"] += 1
        else:
            by[PAIRS[b["kind"]][g]].append(b)
    for name in (n for pair in PAIRS.values() for n in pair):
        out[name] = {"since": _sum([b for b in by[name] if b["w"] >= COUNT_FROM]), "before": _sum([b for b in by[name] if b["w"] < COUNT_FROM])}
    return out


def judge(rows: list[dict], known: dict, kind: str) -> dict:
    """The one read of a split: first group less second, a contract, equal weight a bet, clustered by window, on every
    bet up to the window in which the smaller group reached `JUDGE_AT`. It never changes after that."""
    two: tuple[list, list] = ([], [])
    for b in sorted((b for b in rows if b["kind"] == kind and b["w"] >= COUNT_FROM), key=lambda b: b["w"]):
        g = group(b, known)
        if g is not None:
            two[g].append(b)
    n = min(len(two[0]), len(two[1]))
    if n < JUDGE_AT:
        return {"state": "collecting", "smaller_group": n, "needed": JUDGE_AT}
    last = max(two[0][JUDGE_AT - 1]["w"], two[1][JUDGE_AT - 1]["w"])
    cut = [[(b["w"], 100 * b["pnl"] / b["size"]) for b in x if b["w"] <= last] for x in two]
    mean = [sum(v for _, v in x) / len(x) for x in cut]
    sums: dict[int, float] = defaultdict(float)
    for x, m, sign in zip(cut, mean, (1, -1)):
        for w, v in x:
            sums[w] += sign * (v - m) / len(x)
    k = len(sums)
    se = (k / (k - 1) * sum(v * v for v in sums.values())) ** 0.5
    diff = mean[0] - mean[1]
    return {"state": "read", "holds": bool(diff > 0 and se > 0 and diff / se >= T_BAR), "difference_c": round(diff, 2),
            "t": round(diff / se, 2) if se > 0 else None, "means_c": [round(m, 2) for m in mean], "bets": [len(x) for x in cut]}
