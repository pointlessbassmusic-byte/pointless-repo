"""Polymarket US in-play table tennis: sportsdaytrader's SDT-018, live at
$0.50 a bet on its own $10, with contrarian versions beside it on paper.

The operator, 2026-12-22: "for table tennis go with normal strategy for live
trading $10 and give it all $10 (0$ live to contrarian) but test versions of
our contrarian approach in paper tests", the $10 "on top of" the tennis $50.

THE RULE (prereg/SDT-018, harness/tt_paper.py, ported check for check; a test
replays one tick stream through both). Every point is won by the long side
with one probability, solved once so that the model equals the mid at the
first live tick with a book within 3c and a mid in 0.10-0.90; game to 11, win
by two, best of five. Buy a side the model says is 3c too cheap after the fee:
at least 5 points since the anchor, mid in 0.08-0.92, spread within 3c, score
state under 120 s old, on two ticks in a row at the same price or better. One
position a match, 60 s cooldown. Sell when the market pays the model, when the
model's value falls to half the price paid, or after 8 minutes. $0.50 flat,
never raised.

What is different from the paper book: orders are immediate-or-cancel at the
signal's price; exits buy the other side (as in `tennis.py`, whose order,
settlement and safety code this class uses unchanged); and a real entry is
sent only on a price from the LIVE book. On the public 30 s old copy the paper
profit all but went away (+$4.76 became +$1.02 over 37 trades, negative
without the best one), so a stale price is not a signal here. Exits always run.
The Challenger-format events (ittf, wtt) are left out: best of seven is
played there and the model is best of five.

THE CONTRARIAN VERSIONS never send an order: they are rows under modes named
`shadow:...`, whatever the sleeve's own mode. All need a jump: two ticks within
40 s, the score unchanged, both books within 5c, the mid moved. The bet is on
the side the money moved TOWARD, held to settlement, $0.50.

* `away15`: SDT-021 as registered, the primary. Mid moved 15c or more, away
  from the model and at least 10c from it; entry at the first book within 3c
  30 to 120 s later, ask in 0.08-0.92; first jump of a match only.
* `away10`: the same from 10c.
* `away15_next`: as `away15`, entered at the next tick instead of 30 s later
  (the 30 s only waited out the stale copy; on the live book it is lost time).
* `toward15`: the control, the move that closes the gap to the model.
* `inverse`: the other side of every normal entry. Already measured by
  sportsdaytrader at -20c a share (43 trades): kept as the check that the
  book records what it should.

These leagues carry documented match-fixing risk. `jump` rows log every such
move; they describe prices and accuse nobody.
"""
from __future__ import annotations

import logging
import re
import time
from functools import lru_cache
from typing import Any, Optional

from sportsbot.sleeves import tennis
from sportsbot.sleeves.base import SleeveStore, clustered_mean, iso
from sportsbot.sleeves.tennis import EDGE, FEE, MAX_SPREAD, WANT_MAX_AGE, PMUSTennisVenue, TennisSleeve, fee

log = logging.getLogger(__name__)

# --- registered constants (SDT-018 / SDT-021); changing one is a new registration
STAKE = 0.50
STOP = 10.0
COOLDOWN, MAX_HOLD, MAX_STATE_AGE, MIN_PTS = 60, 480, 120, 5
LEAGUES = ("ttelite", "czechligapro", "russialigapro", "ttcup", "setkacup", "ttchallenger", "setkameua",
           "setkamemd", "setkamecz", "setkawoua")
SLUG_RE = re.compile(rf"^aec-({'|'.join(LEAGUES)})-")
JUMP_GAP_S, JUMP_SPREAD, JUMP_FROM_MODEL = 40, 0.05, 0.10
WAIT_S = (30, 120)                              # SDT-021's entry window after the jump
# name -> (smallest move, away from the model?, earliest and latest entry in s after the jump)
SHADOWS = {"away15": (0.15, True, *WAIT_S), "away10": (0.10, True, *WAIT_S), "away15_next": (0.15, True, 1, 40),
           "toward15": (0.15, False, *WAIT_S)}
SHADOW_NAMES = (*SHADOWS, "inverse")


# ---- the model: one point rate, game to 11 win by two, best of five
@lru_cache(maxsize=200_000)
def game(p: float, a: int, b: int) -> float:
    if a >= 10 and b >= 10:
        deuce = p * p / (p * p + (1 - p) ** 2)
        return {0: deuce, 1: p + (1 - p) * deuce, -1: p * deuce}.get(a - b, 1.0 if a > b else 0.0)
    if a >= 11:
        return 1.0
    if b >= 11:
        return 0.0
    return p * game(p, a + 1, b) + (1 - p) * game(p, a, b + 1)


def match(g: float, ga: int, gb: int) -> float:
    if ga >= 3:
        return 1.0
    if gb >= 3:
        return 0.0
    return g * match(g, ga + 1, gb) + (1 - g) * match(g, ga, gb + 1)


def fair(p: float, st: dict) -> float:
    p = round(p, 5)
    g0, gc = game(p, 0, 0), game(p, st["pa"], st["pb"])
    return gc * match(g0, st["ga"] + 1, st["gb"]) + (1 - gc) * match(g0, st["ga"], st["gb"] + 1)


def solve_p(st: dict, target: float) -> float:
    lo, hi = 0.20, 0.80
    for _ in range(40):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if fair(mid, st) < target else (lo, mid)
    return (lo + hi) / 2


def parse_score(score: str) -> Optional[dict]:
    """'11-5, 2-4' -> games won, points in the current game, points won in the match."""
    try:
        ga = gb = pa = pb = ta = tb = 0
        last = None
        for part in [x.strip() for x in score.split(",") if x.strip()]:
            a, b = (int(x) for x in part.split("-"))
            ta, tb = ta + a, tb + b
            if max(a, b) >= 11 and abs(a - b) >= 2:
                ga, gb, pa, pb, last = ga + (a > b), gb + (b > a), 0, 0, a > b
            else:
                pa, pb = a, b
        return {"ga": ga, "gb": gb, "pa": pa, "pb": pb, "ta": ta, "tb": tb, "last_a": last}
    except ValueError:
        return None


class PMUSTableTennisVenue(PMUSTennisVenue):
    TAG, TYPE, SLUG, LOOKBACK_H = "table-tennis", "table-tennis", SLUG_RE, 6


class TableTennisSleeve(TennisSleeve):
    name = "tabletennis"
    SLUG = SLUG_RE
    STAKE_MAX, STOP_MAX, FEE_SPORT = STAKE, STOP, "table_tennis"

    def __init__(self, cfg: dict, store: SleeveStore, venue, guard=None) -> None:
        super().__init__(cfg, store, venue, guard)
        if self.ladder.enabled or self.explore or self.rule != "sdt017":
            raise ValueError("table tennis is $0.50 flat: no ladder, no explore, no other rule")
        self.rule = "sdt018"                               # the label on every order

    # ------------------------------------------------------------------ tick
    def tick(self, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        super().tick(now)
        self._settle_shadows(now)

    def _one(self, m: dict, now: float) -> None:
        slug, t = m["slug"], int(now)
        st = parse_score(str(m.get("score") or ""))
        if st and max(st["ga"], st["gb"]) >= 3:            # over, or longer than best of five: not this model
            st = None
        q = self.venue.bbo(slug)
        bid, ask = q.get("bid"), q.get("ask")
        two = bid is not None and ask is not None and ask > bid
        ok_book = two and ask - bid <= MAX_SPREAD + 1e-9
        M = self.S["m"].setdefault(slug, {})
        M["seen"] = t
        f = None
        if st:
            if "p" not in M and ok_book and 0.10 <= (bid + ask) / 2 <= 0.90:
                M.update(p=solve_p(st, (bid + ask) / 2), pts0=st["ta"] + st["tb"], t0=t)
            if "p" in M:
                f = fair(M["p"], st)
        row = {"t": t, "lg": m["lg"], "slug": slug, "score": m.get("score"), "bid": bid, "ask": ask,
               "state_at": m.get("state_at"), "f": None if f is None else round(f, 4), "src": q.get("src"),
               "srv_a": None}
        pending = self._pending(slug)
        act = self._rule(row, st, f, M, two, ok_book)
        self._contrarian(row, f, M, two, ok_book, now)
        if self.log_all_ticks or act or self._pos(slug) or M.get("want"):
            self.store.log("tick", market=slug, ts=now, **{k: v for k, v in row.items() if k != "slug"})
        if not act or pending:
            return
        if act[0] == "exit":
            row["why"] = act[2]
            return self._exit(row, act[1], now)
        if self.mode == "live" and row["src"] != "live":
            self.store.log("skip", market=slug, ts=now, why="price is the 30 s old public copy", side=act[1],
                           price=round(act[2], 4), mode=self.mode, src=row["src"])
            return
        self._enter(row, st, act[1], act[2], now=now)

    def _rule(self, r: dict, st: Optional[dict], f: Optional[float], M: dict, two: bool, ok_book: bool):
        """tt_paper.one, check for check: ("exit", gross value, why),
        ("enter", side, price) or None."""
        t, bid, ask = r["t"], r["bid"], r["ask"]
        want = M.pop("want", None)
        if want and t - want.get("t", t) > WANT_MAX_AGE:
            want = None
        if f is None or not st:
            return None
        pos = self._pos(r["slug"])
        if pos:
            if not two:                                    # exits take any two-sided book
                return None
            long_side = pos["side"] == "long"
            gross = bid if long_side else 1 - ask
            fv = f if long_side else 1 - f
            why = ("exit_model" if gross - fee(gross) >= fv else "exit_stop" if fv <= float(pos["price"]) / 2
                   else "exit_time" if t - float(pos["opened"]) >= MAX_HOLD else None)
            return ("exit", gross, why) if why and 0 < gross < 1 else None
        if not ok_book:
            return None
        mid = (bid + ask) / 2
        if st["ta"] + st["tb"] - M["pts0"] < MIN_PTS or not (0.08 <= mid <= 0.92):
            return None
        if t - (tennis._iso_ts(r.get("state_at")) or 0) > MAX_STATE_AGE or t - M.get("exit_t", 0) < COOLDOWN:
            return None
        side = "long" if f - ask - fee(ask) >= EDGE else "short" if bid - f - fee(bid) >= EDGE else None
        if side is None:
            return None
        price = ask if side == "long" else 1 - bid
        if not want or want["side"] != side or price > want["price"] + 1e-9:
            M["want"] = {"side": side, "price": price, "t": t}
            return None
        self._shadow("inverse", r, "short" if side == "long" else "long", t)
        return ("enter", side, price)

    def _tags(self, st: dict, side: str, price: float, srv_a, lost2: bool) -> dict:
        own, opp = (st["ga"], st["gb"]) if side == "long" else (st["gb"], st["ga"])
        pts = st["ta"] + st["tb"]
        return {"dog": price <= 0.40 + 1e-9, "game_no": st["ga"] + st["gb"] + 1, "games_margin": own - opp,
                "pts_share": round((st["ta"] if side == "long" else st["tb"]) / pts, 3) if pts else None}

    # ------------------------------------------------ contrarian, paper only
    def _contrarian(self, r: dict, f: Optional[float], M: dict, two: bool, ok_book: bool, now: float) -> None:
        t, bid, ask = r["t"], r["bid"], r["ask"]
        for name, j in list((M.get("jump") or {}).items()):
            _, _, first, last = SHADOWS[name]
            if j.get("done"):
                continue
            if t - j["t"] > last:
                j["done"] = "no entry in time"
                self.store.log("shadow_missed", market=r["slug"], ts=now, name=name)
            elif t - j["t"] >= first and ok_book:
                price = ask if j["side"] == "long" else 1 - bid
                j["done"] = "entered" if 0.08 <= price <= 0.92 else "price outside 0.08-0.92"
                if j["done"] == "entered":
                    self._shadow(name, r, j["side"], t, moved=j["moved"])
        tight = two and ask - bid <= JUMP_SPREAD + 1e-9
        prev = M.get("last")
        M["last"] = {"t": t, "score": r["score"], "mid": (bid + ask) / 2} if tight else None
        if not (tight and prev and f is not None and r["score"] == prev["score"] and t - prev["t"] <= JUMP_GAP_S):
            return
        mid = (bid + ask) / 2
        moved = round(mid - prev["mid"], 4)
        if abs(moved) < min(x[0] for x in SHADOWS.values()) - 1e-9:
            return
        away = abs(mid - f) > abs(prev["mid"] - f) and abs(mid - f) >= JUMP_FROM_MODEL - 1e-9
        self.store.log("jump", market=r["slug"], ts=now, moved=moved, away=away, f=r["f"], mid=round(mid, 4),
                       score=r["score"], src=r["src"], lg=r["lg"])
        for name, (least, want_away, _, _) in SHADOWS.items():
            if abs(moved) >= least - 1e-9 and away == want_away and name not in M.setdefault("jump", {}):
                M["jump"][name] = {"t": t, "side": "long" if moved > 0 else "short", "moved": moved}

    def _shadow(self, name: str, r: dict, side: str, t: int, **extra: Any) -> None:
        """A paper position under its own mode: no order, no venue call, no
        share in the sleeve's money, stop or results."""
        mode = f"shadow:{name}"
        if any(p["market"] == r["slug"] for p in self.store.positions(mode)):
            return                                         # one a match
        price = r["ask"] if side == "long" else 1 - r["bid"]
        shares = max(1, int(STAKE / price + 1e-9))
        self.store.open_position(mode, r["slug"], side, shares, round(price, 4),
                                 round(shares * (price + fee(price)), 6), t, grp=r["lg"],
                                 raw={"score": r["score"], "f": r["f"], "src": r["src"], **extra})

    def _settle_shadows(self, now: float) -> None:
        if now - getattr(self, "_shadow_try", 0.0) < 120:
            return
        self._shadow_try = now
        px: dict[str, Optional[float]] = {}
        for name in SHADOW_NAMES:
            for p in self.store.positions(f"shadow:{name}", open_only=True):
                slug = p["market"]
                if now - float(p["opened"]) < 300:
                    continue
                if slug not in px:
                    try:
                        px[slug] = self.venue.settlement(slug)
                    except Exception:                      # noqa: BLE001 — asked again in two minutes
                        px[slug] = None
                if px[slug] is None:
                    continue
                got = float(p["size"]) * (px[slug] if p["side"] == "long" else 1 - px[slug])
                self.store.update_position(p["id"], closed=now, proceeds=round(got, 6),
                                           pnl=round(got - float(p["cost"]), 6), how="settle")


def report(store: SleeveStore, mode: str, stop_usd: float, cfg: Optional[dict] = None) -> dict:
    out = tennis.report(store, mode, stop_usd, cfg)
    for k in ("graded_fills", "bet_size_why", "explore_orders", "explore_filled", "explore_realised_pnl"):
        out.pop(k, None)
    closed = [p for p in store.positions(mode) if p["closed"] is not None]
    out["exits"] = {h: len([p for p in closed if p["how"] == h]) for h in sorted({str(p["how"]) for p in closed})}
    dogs = [p for p in closed if (p["raw"].get("tags") or {}).get("dog")]
    out["underdog_trades"] = {"closed": len(dogs), "pnl": round(sum(float(p["pnl"] or 0) for p in dogs), 4)}
    out["skipped_for_old_price"] = len([r for r in store.logs("skip") if "public copy" in str(r["data"].get("why"))])
    out["price_jumps_without_a_point"] = len(store.logs("jump"))
    shadows = {}
    for name in SHADOW_NAMES:
        ps = store.positions(f"shadow:{name}")
        done = [p for p in ps if p["closed"] is not None]
        per = clustered_mean([(p["market"], float(p["pnl"]) / float(p["size"])) for p in done]) if done else None
        shadows[name] = {"trades": len(ps), "settled": len(done), "won": len([p for p in done if p["pnl"] > 0]),
                         "pnl": round(sum(float(p["pnl"]) for p in done), 4),
                         "per_share": None if per is None else round(per["mean"], 4),
                         "t": None if per is None or per["t"] is None else round(per["t"], 2)}
    out["contrarian_paper_only"] = shadows
    return out


__all__ = ["FEE", "TableTennisSleeve", "PMUSTableTennisVenue", "report", "iso"]
