"""The 5-minute streak inside a 15-minute streak, ON PAPER: a second reading of the orders T-1068 already writes down.

Registered 2026-12-28 (docs/COIN_PATTERNS_2026-12-28.md), before its first counted order. A 5-minute order of the paper
test counts here when, at the moment it was decided, the last three or more FINISHED 15-minute windows of that coin had
also gone the way of its 5-minute run. It is the same bid, against both streaks, held to the end. No order is added, no
rule of `updown_core.py` changes, and T-1068 itself is judged exactly as before.

Two things differ from T-1068. The price cap does not apply: these bids cost about 55c, over it, and what is asked is
whether they are worth that. And counting starts at `COUNT_FROM`. It is read once, at `NEED` fills, by `read`.
"""
from __future__ import annotations

from typing import Any, Optional

from sportsbot.signals import updown_core as core

COUNT_FROM = 1798509600                                    # 2026-12-29T02:00:00Z
NEED = core.MIN_FILLS[5]                                   # 600 fills, as T-1068


def tag(values: dict, start: int) -> dict:
    """What a 5-minute order keeps of the 15-minute windows finished when it opened."""
    n, way = core.run_before(values, 15, start // 900 * 900)
    return {"run_15m": n, "way_15m": way}


def ours(o: dict) -> bool:
    """`side` is the side bid, so both streaks must have gone the other way."""
    return o["minutes"] == 5 and o["placed"] >= COUNT_FROM and o.get("run_15m", 0) >= core.MIN_RUN \
        and o["way_15m"] == ("down" if o["side"] == "up" else "up")


def _score(graded: list[dict]) -> dict:
    mine = sorted(graded, key=lambda g: g["at"])[:NEED]
    marked = [g for g in mine if g["mark_c"] is not None]
    if len(mine) < NEED or len(marked) < 0.95 * NEED:
        return {"pass": False, "why": "too few fills, or over 5% have no live price 60 s later", "fills": len(mine)}
    mark = core.clustered([(g["mark_c"], g["cluster"]) for g in marked])
    settled = core.clustered([(g["settled_c"], g["cluster"]) for g in mine])
    h = len(marked) // 2
    halves = [sum(g["mark_c"] for g in x) / len(x) for x in (marked[:h], marked[h:])]
    return {"pass": bool(mark["mean_c"] > 0 and (mark["t"] or 0) >= core.T_BAR and settled["mean_c"] > 0 and min(halves) > 0),
            "mark": mark, "settled": settled, "halves_mark_c": halves}


def read(orders: list[dict], counts: dict) -> Optional[dict]:
    """The one read; None until `counts` (updown_paper.progress on these orders) says it is due. A pass needs every
    condition both with the trades of unknown side able to fill us ("a") and not ("b")."""
    if counts["state"] != "ready for the one read":
        return None
    mine = [o for o in orders if ours(o)]
    both: dict[str, Any] = {n: _score([o["graded"] for o in mine if o["state"] == "graded"]
                                      + [o["graded_ways"][n] for o in mine if o["state"] == "two_ways_graded" and o["graded_ways"][n]])
                            for n in "ab"}
    return {"pass": both["a"]["pass"] and both["b"]["pass"], "blank_trades_can_fill_us": both["a"], "they_cannot": both["b"]}
