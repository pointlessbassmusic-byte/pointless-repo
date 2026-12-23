"""The live serve-and-price model for tennis in play (sportsdaytrader SDT-027).

Fair value = the market's own price, corrected by five numbers fitted once and
frozen (harness/serve_model.json at 43b8bdf, branch claude/sportsdaytrader:
80 matches, 920 looks). Ported from harness/serve_state.py; a test runs both
over the same score streams. The counting works one tick at a time here, so a
restart keeps what it had.

* slope: in play the favourite wins more often than the price says;
* serve: the difference in points won on serve, shrunk, times the match left;
* clutch: break points won by us minus by them (it did not carry forward);
* drift: the move since the first live quote (part of it comes back);
* next: who serves next (nothing).

The price is the starting point, so an old score cannot fake a bargain the way
it did for the Markov fair value (`tennis.fair`): the number moves with the
book. What the evidence is and is not: docs/TENNIS_HOLD_SERVE_2026-12-23.md.
"""
from __future__ import annotations

from math import exp, log
from typing import Optional

COEF = (1.2881, 0.1134, -0.1288, -0.2098, -0.011)      # slope, serve, clutch, drift, next: frozen
FEE = 0.0695                                            # what API orders are charged
EDGE = 0.03
MIN_GAMES = 4                                           # the first look is after the fourth completed game
PER_MATCH = 22.0
LOOK_S = 90                                             # a completed game is looked at once, within this long
JOIN_GAMES = 2                                          # a match first seen later than this has no start price
JOIN_S = 600
WIDE = 0.06                                             # quotes wider than this were left out of the fit
MAX_SPREAD = 0.03
LO, HI = 0.08, 0.92
RANK = {"0": 0, "15": 1, "30": 2, "40": 3, "A": 4, "AD": 4}
COUNTS = ("sa", "sna", "sb", "snb", "ba", "bb")         # points won / played on own serve; break points won by a, by b


def _lg(p: float) -> float:
    return log(p / (1 - p))


def _points(score: str, st: dict) -> list:
    pts = score.split(",")[-1].partition(":")[2].strip().upper() or "0-0"
    a, _, b = pts.partition("-")
    return [None, None] if st["games_a"] == 6 and st["games_b"] == 6 else [RANK.get(a), RANK.get(b)]


def count(S: dict, score: str, st: dict, srv_a: Optional[bool]) -> None:
    """One score tick: who won the points since the last one. `S` is the
    match's own memory (plain values, kept across restarts)."""
    c = S.setdefault("c", dict.fromkeys(COUNTS, 0))
    if srv_a is None:
        return
    k, prev = _points(score, st), S.get("prev")
    if prev and None not in prev["k"]:
        p, won = prev["st"], None
        if st["done"] == p["done"] and None not in k:
            da, db = k[0] - prev["k"][0], k[1] - prev["k"][1]
            if da >= 0 and db >= 0:
                won = [True] * da + [False] * db
            elif abs(da) + abs(db) == 1:                                  # advantage lost
                won = [da > 0 or db < 0]
        elif st["done"] == p["done"] + 1:
            a_won = st["games_a"] > p["games_a"] or st["sets_a"] > p["sets_a"]
            lead, trail = prev["k"] if a_won else prev["k"][::-1]
            won = [a_won] * max(1, (4 if trail < 3 else 5) - lead) if lead >= trail else [a_won]
        pa, pb = prev["k"]
        for w in won or []:
            server_a = prev["srv"]
            c["sna" if server_a else "snb"] += 1
            c["sa" if server_a else "sb"] += w == server_a
            rec, sv = (pb, pa) if server_a else (pa, pb)
            if rec >= 3 and rec > sv:                                     # a break point
                c["ba" if w else "bb"] += 1
            pa, pb = pa + w, pb + (not w)
    S["prev"] = {"k": k, "st": dict(st), "srv": bool(srv_a)}


def features(c: dict, done: int, srv_a: bool, mid: float, mid0: float) -> list[float]:
    """For the long side; every one changes sign when the sides are swapped."""
    left = min(1.0, max(0.1, 1 - done / PER_MATCH))

    def share(w, n):
        return (w + 20 * 0.58) / (n + 20)

    return [_lg(mid), (share(c["sa"], c["sna"]) - share(c["sb"], c["snb"])) * 10 * left,
            (c["ba"] - c["bb"]) / (c["ba"] + c["bb"] + 6), _lg(mid) - _lg(mid0), (1 if srv_a else -1) * (1 - left)]


def see(S: dict, score: str, st: dict, srv_a: Optional[bool], bid, ask, t: int) -> None:
    """Everything one tick teaches: points, the first live price, and whether
    a game has just been completed (a look is then due)."""
    S.setdefault("first", {"t": t, "done": st["done"]})
    count(S, score, st, srv_a)
    if "mid0" not in S and bid is not None and ask is not None and 0 <= ask - bid <= WIDE + 1e-9 \
            and t - S["first"]["t"] <= JOIN_S and 0.02 < (bid + ask) / 2 < 0.98:
        S["mid0"] = (bid + ask) / 2
    if srv_a is None:                                     # the source counts games only on ticks that name a server
        return
    d, last, games = st["done"], S.get("last"), score.split(":")[0]
    if last is not None and d > last and d >= MIN_GAMES and max(st["sets_a"], st["sets_b"]) < 2:
        S["look"] = {"t": t, "games": games}
    elif S.get("look") and (t - S["look"]["t"] > LOOK_S or S["look"]["games"] != games):
        S.pop("look")
    S["last"] = d if last is None else max(last, d)


def complete(S: dict) -> bool:
    """Seen from the start, with a first live price: what the model was fitted on."""
    return "mid0" in S and S.get("first", {}).get("done", 99) <= JOIN_GAMES


def value(S: dict, bid, ask) -> Optional[float]:
    """The long side's fair value at this quote, or None with nothing to go on."""
    p = S.get("prev")
    if p is None or bid is None or ask is None or not 0.02 < (bid + ask) / 2 < 0.98:
        return None
    mid = (bid + ask) / 2
    x = features(S["c"], p["st"]["done"], p["srv"], mid, S.get("mid0", mid))
    return 1 / (1 + exp(-sum(a * b for a, b in zip(COEF, x))))


def trade(S: dict, bid, ask) -> Optional[tuple[str, float, float]]:
    """(side, its price, its fair value) when that side is still 3c cheap at
    THIS quote after the fee, else None."""
    f = value(S, bid, ask)
    if f is None or not 0 <= ask - bid <= MAX_SPREAD + 1e-9:
        return None
    for side, price, fair in (("long", ask, f), ("short", 1 - bid, 1 - f)):
        if LO <= price <= HI and fair - price - FEE * price * (1 - price) >= EDGE:
            return side, price, fair
    return None
