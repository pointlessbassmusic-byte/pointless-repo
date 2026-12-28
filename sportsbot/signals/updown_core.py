"""Polymarket US 5- and 15-minute crypto Up/Down: the paper rule of T-1068 (5 minutes) and T-1069 (15 minutes).

Decisions only. No network, no key, no order route: the host feeds it settled values, live quotes and public prints,
and writes down what it returns. Standard library only, one file, so that a host can carry an exact copy.

Rule. After three or more windows of one length that settled the same way on a coin, rest ONE bid of one contract on
the other side, at that side's best bid, as soon as the new window has a live two-sided book. Cancel what is unfilled
40 s into a 5-minute window or 120 s into a 15-minute one. Hold a fill to settlement. No order when the book is wider
than 3c, the quote is older than 2 s, or the bid is above the cap: the measured reversal share less one cent (0.5153
at 5 minutes, 0.5346 at 15). A dearer bid is written down as `over_cap` and judged by nothing.

Paper fill. Our contract stands behind every contract shown at our price when it was placed. It fills when takers of
the other side have traded that many plus our own at our price, or at the first trade beyond it. Orders ahead that
cancel give no credit. Without a complete trade record for the whole rest the order is `no_tape`: dropped and counted,
never guessed.

Layer. A 15-minute window is the same contract on Kalshi and Polymarket US (PS-006: same strike, same settlement, 235
of 235). Two bids there are one bet at twice the size, so `route` picks one venue and never adds an order.
"""

from __future__ import annotations

import math
from collections import defaultdict
from datetime import datetime, timezone
from typing import Iterable, Optional

COINS = ("btc", "eth", "sol")
RULES = {5: {"latest": 30.0, "cancel": 40.0, "share": 0.5153}, 15: {"latest": 110.0, "cancel": 120.0, "share": 0.5346}}
MIN_RUN, MARGIN, MAX_SPREAD, MAX_AGE_S, MARK_S = 3, 0.01, 0.03, 2.0, 60.0
MIN_FILLS = {5: 600, 15: 300}
T_BAR, EPS = 2.5, 1e-9


def slug(coin: str, minutes: int, start: int) -> str:
    """Market slug of the window that starts at ``start`` (unix seconds, UTC)."""
    head = "cpc" if coin == "btc" else "cpc" + coin
    return f"{head}-{coin}-updown-{minutes}m-" + datetime.fromtimestamp(start, timezone.utc).strftime("%Y-%m-%d-%H%Mz")


def run_before(values: dict, minutes: int, start: int) -> tuple[int, Optional[str]]:
    """(length, "up" | "down") of the run of settled windows ending at ``start``. ``values``: {boundary: settlement
    value}. End at or above start is Up. A missing boundary ends the run."""
    step, n, way, b = 60 * minutes, 0, None, start
    while values.get(b) is not None and values.get(b - step) is not None:
        d = "up" if values[b] >= values[b - step] else "down"
        if way is not None and d != way:
            break
        way, n, b = d, n + 1, b - step
    return n, way


def decide(coin: str, minutes: int, start: int, now: float, values: dict, quote: Optional[dict]) -> dict:
    """What to do now. ``quote``: {"at", "bid", "bid_qty", "ask", "ask_qty"} in Up terms, sizes at the touch itself.
    {"action": "wait" | "skip" | "order", "why", ...}; "wait" means ask again before ``latest``."""
    r = RULES[minutes]
    age = now - start
    if age < 0:
        return {"action": "wait", "why": "not open"}
    n, way = run_before(values, minutes, start)
    if way is not None and n < MIN_RUN:
        return {"action": "skip", "why": "no run", "run": n}
    if age > r["latest"]:
        return {"action": "skip", "why": "no result in time" if way is None else "no usable book in time", "run": n}
    if way is None:
        return {"action": "wait", "why": "last window not settled yet"}
    if not quote or quote.get("bid") is None or quote.get("ask") is None:
        return {"action": "wait", "why": "no two-sided live book", "run": n}
    if not start <= quote["at"] <= now or now - quote["at"] > MAX_AGE_S:
        return {"action": "wait", "why": "quote is not live", "run": n}
    spread = quote["ask"] - quote["bid"]
    if spread <= EPS or spread > MAX_SPREAD + EPS:
        return {"action": "wait", "why": "crossed or wide book", "run": n}
    side = "down" if way == "up" else "up"
    bid, queue = (quote["bid"], quote["bid_qty"]) if side == "up" else (1.0 - quote["ask"], quote["ask_qty"])
    bid = round(bid, 4)
    return {"action": "order", "coin": coin, "minutes": minutes, "start": start, "slug": slug(coin, minutes, start), "side": side, "price": bid,
            "queue": float(queue), "placed": now, "cancel_at": start + r["cancel"], "run": n, "spread": round(spread, 4),
            "over_cap": bid > r["share"] - MARGIN + EPS}


def fill_time(order: dict, prints: Iterable[tuple], covered: bool) -> tuple[str, Optional[float]]:
    """("filled", time) | ("unfilled", None) | ("no_tape", None). ``prints``: (time, price of Up, contracts, side the
    taker bought: "up" | "down"). A bid on one side is met by takers buying the other."""
    if not covered:
        return "no_tape", None
    done = 0.0
    for t, up, qty, taker in sorted(prints):
        if not order["placed"] < t <= order["cancel_at"] or taker == order["side"]:
            continue
        p = up if order["side"] == "up" else 1.0 - up
        if p < order["price"] - 1e-6:
            return "filled", t
        if abs(p - order["price"]) <= 1e-6:
            done += qty
            if done >= order["queue"] + 1.0 - EPS:
                return "filled", t
    return "unfilled", None


def grade(order: dict, filled_at: float, up_mid_after: Optional[float], up_won: bool) -> dict:
    """Cents a contract. ``up_mid_after``: the live mid of Up MARK_S after the fill, None when no live quote stood then."""
    own = lambda up: up if order["side"] == "up" else 1.0 - up
    return {"minutes": order["minutes"], "cluster": order["start"] // 900, "at": filled_at, "over_cap": order["over_cap"],
            "mark_c": None if up_mid_after is None else 100.0 * (own(up_mid_after) - order["price"]),
            "settled_c": 100.0 * (own(1.0 if up_won else 0.0) - order["price"])}


def clustered(rows: list) -> dict:
    """[(value, cluster)] -> mean and a t whose error allows for windows that move together."""
    if len(rows) < 2:
        return {"n": len(rows)}
    m = sum(x for x, _ in rows) / len(rows)
    g = defaultdict(float)
    for x, k in rows:
        g[k] += x - m
    k = len(g)
    se = math.sqrt(sum(v * v for v in g.values()) * k / max(k - 1, 1)) / len(rows)
    return {"n": len(rows), "clusters": k, "mean_c": m, "se_c": se, "t": m / se if se > 0 else None}


def verdict(graded: list, minutes: int) -> dict:
    """The one read, on the first MIN_FILLS filled orders at or under the cap. Before that: counts and nothing else."""
    mine = sorted((g for g in graded if g["minutes"] == minutes and not g["over_cap"]), key=lambda g: g["at"])
    need = MIN_FILLS[minutes]
    if len(mine) < need:
        return {"state": "collecting", "fills": len(mine), "needed": need}
    mine = mine[:need]
    marked = [g for g in mine if g["mark_c"] is not None]
    if len(marked) < 0.95 * need:
        return {"state": "void", "why": "over 5% of fills have no live price 60 s later", "fills": need}
    mark, settled = (clustered([(g[k], g["cluster"]) for g in marked]) for k in ("mark_c", "settled_c"))
    h = len(marked) // 2
    halves = [sum(g["mark_c"] for g in x) / len(x) for x in (marked[:h], marked[h:])]
    ok = mark["mean_c"] > 0 and (mark["t"] or 0) >= T_BAR and settled["mean_c"] > 0 and min(halves) > 0
    return {"state": "read", "pass": bool(ok), "mark": mark, "settled": settled, "halves_mark_c": halves}


def route(kalshi: Optional[tuple], pmus: Optional[tuple]) -> Optional[str]:
    """Where the ONE order of a shared 15-minute window goes. Each venue: (best bid on our side, contracts ahead) or
    None when it cannot take the order. The lower price, then the shorter queue, then Kalshi."""
    have = [(p, q, i, name) for i, (name, v) in enumerate((("kalshi", kalshi), ("pmus", pmus))) if v for p, q in (v,)]
    return min((round(p, 4), q, i, name) for p, q, i, name in have)[3] if have else None
