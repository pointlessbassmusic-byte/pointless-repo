"""Polymarket US in-play tennis micro book: sportsdaytrader's SDT-017, live.

Every entry and exit rule is the registered one, ported from the paper
implementation (`polymarket-arbitrage`, branch claude/sportsdaytrader,
experimental/sportsdaytrader: reports/SDT-017_execution_spec.md at a9559b1,
harness/live_paper.py for the recorder and harness/micro_paper.py for the
book). `parse_score`, `fair`, `solve_d` and the order of the checks in
`_decide` follow that code line for line, so the paper book and this sleeve
see the same signals; a test replays one tick stream through both shapes.

What is different, and only this:

* A signal sends a real order when the sleeve is armed: an
  immediate-or-cancel LIMIT at the price the signal saw (the displayed ask
  for the long side, 1 - bid for the other side). It can fill at that price
  or better, or not at all. Paper assumed a full fill at the touch.
* An exit "sells" by buying the opposite side at the registered exit price,
  also immediate-or-cancel. Polymarket US nets YES against NO into cash
  (seen on this account 2026-12-21), and buy orders are the path already
  proven live; a sell intent is not. An unfilled exit is retried on the
  next tick the rule still holds.
* The signal's fee is the registered 0.11 x p x (1 - p) (so the signals
  match paper); the fee booked is what the venue charged.
* Money (registration 2, the operator's instruction of 2026-12-22): a $50
  book with a permanent stop at $50 realised loss (`base.Guard`), and the
  maker test's sizing: $1 a bet, moved only by `bot/ladder.py` on this
  sleeve's OWN graded fills (`evidence`: the five-minute mid minus the
  price and the fee paid, clustered by match). Same steps and gates as the
  maker test: base until 200 graded fills, then $2..$8 while the lower
  bound stays above zero and realised PnL is not negative; a step down, or
  off, when it weakens. Registration 1 was $0.50 a bet and a $20 stop. The
  entry and exit rules did not change. A guard that blocks stops ENTRIES
  only; exits and settlements always run.

Registration 3 (the operator's instruction of 2026-12-22, given in the
sportsdaytrader chat and confirmed here: "make our live tennis test do the
same" as the $50 paper book, SDT-007). The signal is the same; what differs
from SDT-017 is exactly what differs between the two paper books
(harness/live_paper.py):

* Size stays the maker test's ladder ($1 a bet, $2..$8 as this book's own
  graded fills earn it): the operator, 2026-12-22, "this should be the
  $1,2,3,4,5,6,7,8, not flat".
* A signal is tested once instead of having to repeat on the next 15 s
  tick: three seconds later the price must be the same or better, and the
  book must show at least the shares wanted at the touch. Otherwise it is
  logged as a miss and nothing is sent.
* No cooldown after an exit.
* The $50 stop is unchanged and still covers the whole book: realised loss
  plus money in open positions can never pass it.
`rule: sdt017` in the config runs registration 2 unchanged (the parity test
does).

UTR (the operator, 2026-12-22: "yes include UTR"): UTR Pro Tennis Tour
matches are in, under the same rule and sizes, although neither paper book
trades them. Their deciding set is a 10-point tiebreak, as in the doubles
already traded, and no entry is made at one set all. `by_league` in the
status keeps them apart.

The half-price stop (`half_stop`, SDT-023 S1, the operator 2026-12-22): sell
when our side's live price is half the price paid or less, and bet on a match
once, ever ("one bet per match"): the rule has the first set to itself, and a
match it has not bet on gets the one-share order from the second set. The
stop sells either. The size stays the $1-$8 ladder (the operator, the same
day: "we want the ladder ... but we want exit rules fixed"). On 32 recorded matches it cut the worst loss by a third and was
break-even, not profitable; it was the best of 12 exits tried on that data.
Money it recovers goes back to the book: no bet grows after a loss.

Every match (the operator, 2026-12-22: "do not skip any ... tennis matches
... if little to no confidence always do minimum bet"): with `explore: true`
each match gets ONE one-share order the first time it is priceable (score
read, anchored, one game played since the anchor, a two-sided book within
3c, mid in 0.08-0.92; at the anchor itself the model equals the price and
has no side), on the side
the model leans to, whatever the edge. It is tagged `explore`, held to
settlement, never exited, never counted with the rule's own trades or by the
ladder, and does not stop the rule from trading the same match.

Prices: the venue's public `/bbo` is a copy cached for 30 s, so a live score
was being set against an old price. With a key the sleeve reads the live
book from the venue's websocket (`exchanges/polymarket_us_quotes.py`), used
only once it has matched the public copy; each order records which source
priced it (`src`).

Registration 4 (the operator, 2026-12-23: "hold then and don't sell early
unless I manually override that trade", and the serve and break-point record
"in combo with price signals ... build into live"): `rule: sdt027` with
`hold: true`. The fair value is `serve_model` (sportsdaytrader SDT-027, its
frozen numbers), which starts from the live price instead of the Markov model;
one look after each completed game from the fourth on, tested again on the
live book three seconds later. Nothing is sold by the bot: only by the
operator, through `sportsbot sleeve-sell` / `deploy/sell_bet.sh` or in the
venue's own app (`_sold_by_hand` follows that). The ladder keeps its steps and
reads this rule's own finished bets, because the claim is about who wins.
Leagues in `minimum_only` (UTR, where the rule lost on past matches) get the
one-share order and nothing more. docs/TENNIS_HOLD_SERVE_2026-12-23.md.

Known gaps carried over from the spec, unchanged: prices are sampled every
15 s, sets one and two are priced as if a full third set follows, doubles
use the singles serve model, and positions have no stop or time limit.
"""
from __future__ import annotations

import logging
import re
import signal
import time
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from typing import Any, Optional

from sportsbot.bot.ladder import STATE_OFF, LadderConfig, arm_stake
from sportsbot.core import markov
from sportsbot.core.types import Order, OrderStatus, OrderType, Side
from sportsbot.sleeves import serve_model
from sportsbot.sleeves.base import Guard, SleeveStore, iso

log = logging.getLogger(__name__)

# --- registered constants (SDT-017 / SDT-007); changing one is a new registration
FEE = 0.11                  # venue feeCoefficient as registered, used in the signal only
BASE = 0.60
EDGE = 0.03
STAKE = 1.00                # base dollars a bet under rule sdt017 (registration 2; was 0.50)
RECHECK_S = 3.0             # sdt007: the price is read again this long after the signal
STOP = 50.0                 # the book and its permanent stop (registration 2; was 20)
LADDER_MAX = 8.0            # the maker test's ladder ceiling; a config may lower it, never raise it
COOLDOWN = 120
MAX_SPREAD = 0.03
MAX_STATE_AGE = 180
GONE = 600
WANT_MAX_AGE = 60           # s: a signal older than four 15 s samples is not "the previous tick" (guard, removes only)
LEAGUES = ("itf", "atp", "wta", "chal", "utr")          # prefixes, never table tennis; utr by the operator, 2026-12-22
SERIES_RE = re.compile(rf"^({'|'.join(LEAGUES)})")
SLUG_RE = re.compile(rf"^aec-({'|'.join(LEAGUES)})")
LOOKBACK_H = 24             # a match started this long ago and still unfinished (rain, a suspended day) is still listed
DUST = 0.5                  # a fill under half the shares ordered is not the rule's position and is not graded
DUST_TRIES = 3              # after this many fills under half a share in a match, no more entries there
BOOK_AGE_S = 60             # a live book this long without an update is not a live price
RESOLVE_S = 20              # an order with no clear answer is settled from the venue's position after this long
JUMP = 0.05                 # sdt027: a price that moved more than this during the 3 s re-test is not bought
HAND_CHECKS = 2             # reads in a row, a minute apart, before a smaller venue position is the operator's own sale
SELL_SPREAD = 0.10          # a sale the operator asked for waits while the book is wider than this
GRADE_LATE_S = 60           # a five-minute mark read later than this, or from a book wider than 3c, is not graded
PTS = {"0": 0, "15": 1, "30": 2, "40": 3, "A": 4, "AD": 4}
MONEYLINE = "SPORTS_MARKET_TYPE_MONEYLINE"


def fee(p: float, coef: float = FEE) -> float:
    return coef * p * (1.0 - p)


def parse_score(score: str) -> Optional[dict]:
    """'3-6, 1-1:15-30' -> sets, games in the current set, points, games completed."""
    try:
        parts = [p.strip() for p in score.split(",") if p.strip()]
        sets_a = sets_b = done = 0
        ga = gb = pa = pb = 0
        for i, part in enumerate(parts):
            games, _, pts = part.partition(":")
            games = re.sub(r"\(.*?\)", "", games)
            a, b = (int(x) for x in games.split("-"))
            over = (max(a, b) >= 6 and abs(a - b) >= 2) or max(a, b) == 7
            if i < len(parts) - 1 or over:
                sets_a += a > b
                sets_b += b > a
                done += a + b
                ga = gb = pa = pb = 0
            else:
                ga, gb, done = a, b, done + a + b
                if pts:
                    x, y = pts.split("-")
                    if ga == 6 and gb == 6:
                        pa, pb = int(x), int(y)
                    else:
                        pa, pb = PTS[x.upper()], PTS[y.upper()]
        return {"sets_a": sets_a, "sets_b": sets_b, "games_a": ga, "games_b": gb, "pts_a": pa, "pts_b": pb,
                "done": done}
    except (ValueError, KeyError):
        return None


@lru_cache(maxsize=8192)
def _model(d: float, server_a: bool, state: tuple) -> float:
    return markov.tennis_win_prob_from_state(BASE + d, BASE - d, server_a=server_a, best_of=3, **dict(state))


def fair(d: float, st: dict, server_a: bool) -> float:
    s = dict(st)
    s.pop("done")
    if s["games_a"] == 6 and s["games_b"] == 6:          # markov wants the tiebreak's first server
        n = s["pts_a"] + s["pts_b"]
        if ((n + 1) // 2) % 2 == 1:
            server_a = not server_a
    # same call as the paper recorder's; cached because a score repeats for many 15 s ticks
    return _model(d, server_a, tuple(sorted(s.items())))


def solve_d(st: dict, server_a: bool, target: float) -> float:
    lo, hi = -0.35, 0.35
    for _ in range(50):
        mid = (lo + hi) / 2
        if fair(mid, st, server_a) < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def _money(v: Any) -> Optional[float]:
    """A venue amount ({"value": "0.0100"}) as a float, or None when it gave none."""
    try:
        return float(v["value"]) if isinstance(v, dict) else None
    except (KeyError, TypeError, ValueError):
        return None


def _iso_ts(s: Any) -> Optional[float]:
    try:
        return datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def tags(st: dict, side: str, price: float, srv_a, lost2: bool) -> dict:
    own, opp = (st["games_a"], st["games_b"]) if side == "long" else (st["games_b"], st["games_a"])
    sets = st["sets_a"] + st["sets_b"]
    phase = "tiebreak" if st["games_a"] == 6 and st["games_b"] == 6 else f"set{sets + 1}"
    return {"dog": price <= 0.35 + 1e-9, "phase": phase,
            "margin": "behind" if own < opp else "ahead" if own > opp else "level",
            "lost2": lost2, "serving": None if srv_a is None else srv_a == (side == "long")}


class PMUSTennisVenue:
    TAG, TYPE, SLUG = "tennis", "tennis", SLUG_RE
    LOOKBACK_H = LOOKBACK_H

    """Gateway reads (keyless, as the paper recorder used) and keyed orders."""

    def __init__(self, client=None, feed=None) -> None:
        from sportsbot.exchanges.polymarket_us import PolymarketUSClient
        self.client = client or PolymarketUSClient(timeout=10.0)
        self.client.idempotent = True                      # client ids here are unique per order
        self._series: Optional[dict[str, Any]] = None
        self.live = None
        if feed is None and getattr(self.client, "key_id", "") and getattr(self.client, "secret_key", ""):
            from sportsbot.exchanges.polymarket_us_quotes import QuoteFeed
            feed = QuoteFeed(self.client.key_id, self.client.secret_key)
        if feed is not None:
            from sportsbot.exchanges.polymarket_us_quotes import LiveQuotes
            self.live = LiveQuotes(feed, self._public)

    def series(self) -> dict[str, Any]:
        if self._series is None:
            sports = (self.client._get("/v1/sports") or {}).get("sports", [])
            self._series = {s["sport"]: s["series"] for s in sports
                            if SERIES_RE.match(str(s.get("sport", ""))) and s.get("isOperational", True)}
        return self._series

    def matches(self, now: float) -> list[dict]:
        """Every unfinished tennis match, from one listing by tag (checked
        2026-12-22: the same 12 live matches as the 11 per-league reads it
        replaces, any one of which could fail the whole tick)."""
        t = datetime.fromtimestamp(now, timezone.utc)
        win = {"startTimeMin": (t - timedelta(hours=self.LOOKBACK_H)).strftime("%Y-%m-%dT%H:%M:%SZ"),
               "startTimeMax": (t + timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%SZ")}
        out, seen = [], set()
        for offset in range(0, 1000, 100):
            evs = (self.client._get("/v1/events", {"tagSlug": self.TAG, "ended": "false", "limit": 100,
                                                   "offset": offset, **win}) or {}).get("events", [])
            for ev in evs:
                lg = str((ev.get("primaryTag") or {}).get("slug") or "")
                gs = ev.get("eventState") or (ev.get("metadata") or {}).get("gameState") or {}
                ms = [m for m in ev.get("markets") or [] if m.get("sportsMarketTypeV2") == MONEYLINE]
                if not ms or gs.get("type") != self.TYPE:
                    continue
                m = ms[0]
                slug = m["slug"]
                if slug in seen or not self.SLUG.match(slug):
                    continue
                seen.add(slug)
                long_id = next((s.get("teamId") for s in m.get("marketSides") or [] if s.get("long")), None)
                srv = (gs.get("tennisState") or {}).get("servingTeamId")
                out.append({"lg": lg, "slug": slug, "title": ev.get("title"), "score": gs.get("score"),
                            "srv_a": None if srv is None or long_id is None else srv == long_id,
                            "state_at": gs.get("updatedAt"), "live": bool(gs.get("live")),
                            "ended": bool(gs.get("ended")), "closed": bool(m.get("closed"))})
            if len(evs) < 100:
                break
        return out

    def _public(self, slug: str) -> dict:
        q = self.client.get_bbo(slug)
        return {"bid": q.get("bid"), "ask": q.get("ask")}

    def bbo(self, slug: str) -> dict:
        """Best bid and ask: the live book when it is connected and has
        matched the public copy (`src` "live"), else the public copy, which
        can be 30 s old (`src` "public")."""
        q = self.live.top(slug) if self.live else None
        if q is not None and q.get("state") not in (None, "MARKET_STATE_OPEN"):
            return {"bid": None, "ask": None, "src": "not open"}
        if q is not None and q["age_s"] <= BOOK_AGE_S:
            return {"bid": q["bid"], "ask": q["ask"], "src": "live", "age_s": q["age_s"]}
        return {**self._public(slug), "src": "public"}

    def watch(self, slugs) -> None:
        if self.live:
            self.live.watch(slugs)

    def check_quotes(self, now: float) -> tuple[Optional[dict], Optional[dict]]:
        """(a comparison of the live book with the public copy, when one was
        made; the stream's status)."""
        if not self.live:
            return None, {"live_stream": "no key", "trusted": False}
        return self.live.check(now), self.live.status()

    def touch_size(self, slug: str, side: str) -> Optional[float]:
        """Shares resting at the best price a buyer of `side` would take
        (the best ask for long, the best bid for short), from the public
        book, as the paper book read it."""
        from sportsbot.exchanges.polymarket_us_quotes import _levels
        md = (self.client._get(f"/v1/markets/{slug}/book") or {}).get("marketData") or {}
        lv = _levels(md.get("offers"), False) if side == "long" else _levels(md.get("bids"), True)
        return lv[0][1] if lv else None

    def settlement(self, slug: str) -> Optional[float]:
        return self.client._settlement(slug)

    def buy(self, slug: str, side: str, price: float, shares: float, client_id: str) -> Order:
        """Immediate-or-cancel limit buy of the long side ("long") or the
        other side ("short") at that side's own price."""
        order = Order(client_id=client_id, market_id=slug, side=Side.YES if side == "long" else Side.NO,
                      price=price, size=shares, order_type=OrderType.IOC, post_only=False)
        return self.client.place_order(order)

    def order(self, order_id: str) -> Optional[Order]:
        return self.client.get_order(order_id)

    def positions(self, market: Optional[str] = None) -> dict[str, float]:
        """Net shares by market, long positive. Raises when it cannot be read."""
        return self.client.net_positions(market)

    def balance(self) -> float:
        return self.client.get_balance()


class TennisSleeve:
    name = "tennis"
    SLUG = SLUG_RE
    STAKE_MAX, STOP_MAX, FEE_SPORT = STAKE, STOP, "tennis"

    def __init__(self, cfg: dict, store: SleeveStore, venue, guard: Optional[Guard] = None) -> None:
        self.cfg = cfg
        self.store = store
        self.venue = venue
        self.rule = str(cfg.get("rule", "sdt017"))
        if self.rule not in ("sdt017", "sdt007", "sdt027"):
            raise ValueError(f"rule {self.rule!r}: one of sdt017, sdt007, sdt027")
        self.stake = float(cfg.get("stake_usd", self.STAKE_MAX))
        if not (0.25 <= self.stake <= self.STAKE_MAX):
            raise ValueError(f"stake_usd {self.stake} outside the agreed $0.25-${self.STAKE_MAX:.2f} base bet")
        self.sleep = time.sleep
        self.explore = bool(cfg.get("explore", False))
        self.half_stop = bool(cfg.get("half_stop", False))         # SDT-023 S1: sell at half, one entry a match
        self.hold = bool(cfg.get("hold", False))                   # no sale but the operator's own; one entry a match
        if self.hold and self.half_stop:
            raise ValueError("hold and half_stop contradict each other: pick one")
        if self.rule == "sdt027" and not self.hold:
            raise ValueError("sdt027 is registered as held to the end: set hold: true")
        self.once = self.half_stop or self.hold
        self.minimum_only = tuple(cfg.get("minimum_only") or ())   # leagues that get the one-share order and no more
        self.ladder = LadderConfig.from_cfg(cfg)
        if self.ladder.enabled and (self.ladder.max_stake is None or self.ladder.max_stake > LADDER_MAX):
            raise ValueError(f"ladder.max_stake must be set and at most ${LADDER_MAX:.0f}, the maker test's ceiling")
        if float(cfg.get("stop_usd", self.STOP_MAX)) > self.STOP_MAX:
            raise ValueError(f"stop_usd above the agreed ${self.STOP_MAX:.0f} book")
        self._stake_at: tuple = (None, 0.0, (self.stake, "base", "not read yet"))
        self.every = float(cfg.get("tick_s", 15))
        self.log_all_ticks = bool(cfg.get("log_all_ticks", False))
        self.guard = guard or Guard(self.name, store, str(cfg.get("mode", "paper")),
                                    float(cfg.get("stop_usd", self.STOP_MAX)))
        self.mode = self.guard.mode
        self.S: dict = store.get_kv(f"state:{self.mode}") or {"anchor": {}, "m": {}, "mid5": []}
        # "The same side signalled on the match's PREVIOUS tick": a signal a stopped process left behind is
        # not the previous tick, however old it is. After a restart the first sighting only arms again.
        # (Live 2026-12-22: two orders went out in the second a restarted sleeve came up.)
        for M in self.S.get("m", {}).values():
            M.pop("want", None)
        self._mismatch_seen: Optional[str] = None
        self._final_try: dict[int, float] = {}           # closed position -> when its match's result was last asked
        self._by_hand: set[str] = set()                  # matches the operator holds and this book never traded
        self._in_play: Optional[set] = None              # matches the last listing had in play
        self._last_reconcile = 0.0

    # ------------------------------------------------------------------ book
    def _pos(self, slug: str) -> Optional[dict]:
        return next((p for p in self.store.positions(self.mode, open_only=True)
                     if p["market"] == slug and not _aside(p)), None)

    def _held(self, slug: str) -> list[dict]:
        """Every open position in the market, the one-share `explore` one included."""
        return [p for p in self.store.positions(self.mode, open_only=True) if p["market"] == slug]

    def _save(self) -> None:
        self.store.set_kv(f"state:{self.mode}", self.S)

    # ------------------------------------------------------------------ tick
    def tick(self, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        seen = set()
        self._resolve(now)
        ms = self.venue.matches(now)
        self._in_play = {m["slug"] for m in ms if m["live"] and not (m["ended"] or m["closed"])}
        if hasattr(self.venue, "watch"):                   # the live book for every match in play or about to be
            self.venue.watch([m["slug"] for m in ms if not (m["ended"] or m["closed"])]
                             + [p["market"] for p in self.store.positions(self.mode, open_only=True)])
        for m in ms:
            slug = m["slug"]
            seen.add(slug)
            try:
                if m["ended"] or m["closed"]:
                    if self._held(slug):
                        self._settle(slug, now)
                    continue
                if not m["live"]:
                    continue
                self._one(m, now)
            except Exception as exc:                       # noqa: BLE001
                log.exception("tick failed for %s", slug)
                self.store.log("error", market=slug, err=repr(exc)[:300])
        for slug in {p["market"] for p in self.store.positions(self.mode, open_only=True)} - seen:
            self._settle(slug, now)                        # the event left the listing: try to settle
        if self.mode != "live":                            # not armed: what the live book holds is still settled
            for pos in self.store.positions("live", open_only=True):
                self._settle_row(pos, now)
        self._mid5(now)
        self._reconcile(now)
        self._finals(now)
        self._quotes(now)
        self._prune(now)
        self._save()

    def _quotes(self, now: float) -> None:
        if not hasattr(self.venue, "check_quotes"):
            return
        try:
            chk, status = self.venue.check_quotes(now)
        except Exception:                                  # noqa: BLE001
            log.exception("quote check failed")
            return
        self.store.set_kv(f"quotes:{self.mode}", {"t": now, **(status or {})})
        if chk and (chk["changed"] or not chk["agree"]):
            self.store.log("quotes", market=chk["slug"], ts=now, **{k: v for k, v in chk.items() if k != "slug"})
            log.warning("[%s] live prices %s: %s", self.mode,
                        "in use" if chk["trusted"] else "not in use", chk)

    def _one(self, m: dict, now: float) -> None:
        """One live match, one tick: the recorder's row, then the book's decision."""
        slug, t = m["slug"], int(now)
        st = parse_score(str(m.get("score") or ""))
        if st and (max(st["sets_a"], st["sets_b"]) >= 2 or max(st["games_a"], st["games_b"]) >= 7):
            # a live match cannot have a winner: this is a match tiebreak's points (or a best of five) read as
            # games, which the model would price as won. No decision on it.
            if not self.S["m"].setdefault(slug, {}).get("odd_score"):
                self.S["m"][slug]["odd_score"] = m.get("score")
                self.store.log("score", market=slug, ts=now, score=m.get("score"), why="live score reads as finished")
            st = None
        srv_a = m.get("srv_a")
        q = self.venue.bbo(slug)
        bid, ask = q.get("bid"), q.get("ask")
        ok_book = bid is not None and ask is not None and 0 < ask - bid <= MAX_SPREAD + 1e-9
        f = games_since = None
        if st and self.rule == "sdt027":
            V = self.S["m"].setdefault(slug, {}).setdefault("serve", {})
            if st["done"] >= V.get("last", 0):             # a feed that went backwards teaches nothing
                known = self.mode != "live" or q.get("src") == "live"
                serve_model.see(V, str(m.get("score") or ""), st, srv_a, bid if known else None,
                                ask if known else None, t)
                f = serve_model.value(V, bid, ask)
                f = None if f is None else round(f, 4)
                games_since = st["done"] - V["first"]["done"]
        elif st and srv_a is not None:
            a = self.S["anchor"].get(slug)
            if a is None and ok_book and 0.10 <= (bid + ask) / 2 <= 0.90:
                mid = (bid + ask) / 2
                a = self.S["anchor"][slug] = {"d": solve_d(st, srv_a, mid), "done": st["done"], "t": t,
                                              "mid": mid, "score": m.get("score")}
            if a:
                f = round(fair(a["d"], st, srv_a), 4)      # the book read f from the tick file at 4 dp
                games_since = st["done"] - a["done"]
        row = {"t": t, "lg": m["lg"], "slug": slug, "score": m.get("score"), "srv_a": srv_a, "bid": bid,
               "ask": ask, "state_at": m.get("state_at"), "f": f, "games_since": games_since or 0,
               "src": q.get("src")}
        act = self._decide(row, st)
        if self.half_stop:
            if act and act[0] == "enter" and self._entered(slug):
                act = None                                 # a match is entered once, ever
            value = None if act else self._at_half(row)
            if value is not None:
                act, row["why"] = ("exit", value), "exit_half"
        if self.hold:
            if act and (act[0] == "exit" or self._entered(slug)):
                act = None                                 # held to the end, and a match is entered once, ever
            value = self._asked(row)
            if value is not None:
                act, row["why"] = ("exit", value), "manual"
        if self._pending(slug):                            # an order there has no clear answer yet: send nothing more
            return
        if self.log_all_ticks or act or self._pos(slug) or self.S["m"].get(slug, {}).get("want"):
            self.store.log("tick", market=slug, ts=now, **{k: v for k, v in row.items() if k != "slug"})
        if act and act[0] == "enter":
            self._enter(row, st, *act[1:], now=now)
        elif act and act[0] == "exit":
            self._exit(row, act[1], now)
        M = self.S["m"].get(slug, {})
        if self.explore and not M.get("explored") and st and f is not None and ok_book and (games_since or 0) >= 1 \
                and 0.08 <= (bid + ask) / 2 <= 0.92 and not (act and act[0] == "enter") and not self._pending(slug) and not self._pos(slug) \
                and (not self.once or (self._rule_had_its_turn(m, st) and not self._entered(slug))):
            side = "long" if f >= (bid + ask) / 2 else "short"
            M["explored"] = t                              # one try a match, filled or not
            self._enter(row, st, side, ask if side == "long" else 1 - bid, now=now, explore=True)

    def _rule_had_its_turn(self, m: dict, st: dict) -> bool:
        """May the one-share order take this match's one bet now? From the
        second set; under sdt027, which still looks after every game, from
        three games into it (a league the rule never bets on does not wait)."""
        sets = st["sets_a"] + st["sets_b"]
        if self.rule != "sdt027" or m["lg"].startswith(self.minimum_only or ("-",)):
            return sets >= 1
        return sets >= 2 or (sets == 1 and st["games_a"] + st["games_b"] >= 3)

    def _bet(self, slug: str) -> Optional[dict]:
        """The position to sell in this match: the rule's, else (with the
        half-price stop on) the one-share order's. Never a crumb."""
        return self._pos(slug) or (next((p for p in self._held(slug) if float(p["size"]) >= DUST), None)
                                   if self.once else None)

    def _asked(self, r: dict) -> Optional[float]:
        """The price our side sells at now, when the operator asked for this
        match to be sold (`sportsbot sleeve-sell`). Stays asked until it is
        sold or the match is over; waits for a live two-sided book."""
        key = f"sell:{self.mode}:{r['slug']}"
        if not self.store.get_kv(key):
            return None
        pos, bid, ask = self._bet(r["slug"]), r["bid"], r["ask"]
        if pos is None:
            self.store.set_kv(key, None)
            return None
        if bid is None or ask is None or not 0 < ask - bid <= SELL_SPREAD + 1e-9 or (self.mode == "live" and r.get("src") != "live"):
            return None
        return bid if pos["side"] == "long" else 1 - ask

    def _entered(self, slug: str) -> bool:
        """Has this match had its one bet (the rule's or the one-share order)?"""
        return any(o["market"] == slug and o["purpose"] in ("entry", "explore") and float(o["filled"] or 0) >= DUST
                   for o in self.store.orders(self.mode, "filled"))

    def _at_half(self, r: dict) -> Optional[float]:
        """The price our side sells at now, when it is half the price paid or
        less (SDT-023 S1). Any two-sided book counts and the score is not
        asked. Live, only the live price: an old low would sell for nothing."""
        pos, bid, ask = self._bet(r["slug"]), r["bid"], r["ask"]
        if pos is None or bid is None or ask is None or ask <= bid or (self.mode == "live" and r.get("src") != "live"):
            return None
        value = bid if pos["side"] == "long" else 1 - ask
        return value if 0 < value <= float(pos["price"]) / 2 + 1e-9 else None

    def _decide(self, r: dict, st: Optional[dict]) -> Optional[tuple]:
        """micro_paper.on_tick, check for check. Returns ("exit", value),
        ("enter", side, price) or None; all per-match memory is updated here."""
        slug, t = r["slug"], r["t"]
        M = self.S["m"].setdefault(slug, {})
        M["seen"] = t
        if not st:
            return None
        if st["done"] < M.get("hi", 0):                           # the feed went backwards; ignore the tick
            return None
        prev = M.get("st")
        if prev and st["done"] == prev["done"] + 1:               # one game completed: who won it
            a_won = st["games_a"] > prev["games_a"] or st["sets_a"] > prev["sets_a"]
            M["hist"] = (M.get("hist", "") + ("a" if a_won else "b"))[-4:]
        elif prev and st["done"] > prev["done"] + 1:
            M["hist"] = ""                                        # missed a game: no momentum tag
        M["hi"], M["st"] = st["done"], st
        if self.rule == "sdt027":
            return self._decide_serve(r, M)
        f, bid, ask = r.get("f"), r.get("bid"), r.get("ask")
        want = M.pop("want", None)                                # a signal lasts one tick unless renewed
        if want and t - want.get("t", t) > WANT_MAX_AGE:          # a stalled loop: that was not the previous tick
            want = None
        if f is None or bid is None or ask is None or not (0 < ask - bid <= MAX_SPREAD + 1e-9):
            return None
        pos = self._pos(slug)
        if pos:
            if pos["side"] == "long" and bid - fee(bid) >= f:
                return ("exit", bid)
            if pos["side"] == "short" and (1 - ask) - fee(ask) >= 1 - f:
                return ("exit", 1 - ask)
            return None
        mid = (bid + ask) / 2
        if r.get("games_since", 0) < 1 or not (0.08 <= mid <= 0.92):
            return None
        cooldown = COOLDOWN if self.rule == "sdt017" else 0       # the $50 book re-enters at once
        if t - (_iso_ts(r.get("state_at")) or 0) > MAX_STATE_AGE or t - M.get("exit_t", 0) < cooldown:
            return None
        if st["sets_a"] == 1 and st["sets_b"] == 1:               # amendment 1: no entry at one set all
            return None
        side = "long" if f - ask - fee(ask) >= EDGE else "short" if bid - f - fee(bid) >= EDGE else None
        if side is None:
            return None
        price = ask if side == "long" else 1 - bid
        if self.rule == "sdt007":                                 # tested once, in `_enter`, three seconds later
            return ("enter", side, price)
        if not want or want["side"] != side or price > want["price"] + 1e-9:
            M["want"] = {"side": side, "price": price, "t": t}    # first sighting: must hold on the next tick
            return None
        return ("enter", side, price)                             # unrounded, as paper sized from it

    def _decide_serve(self, r: dict, M: dict) -> Optional[tuple]:
        """SDT-027: one look after each completed game from the fourth on, at
        the first usable quote within 90 s; buy the side still 3c cheap after
        the fee; held to the end."""
        V, bid, ask = M.get("serve") or {}, r.get("bid"), r.get("ask")
        if not V.get("look") or r.get("f") is None or not serve_model.complete(V) or self._held(r["slug"]):
            return None
        if ask - bid > serve_model.WIDE + 1e-9 or ask <= bid or not 0.05 <= (bid + ask) / 2 <= 0.95:
            return None                                           # not a usable quote: the look stays due
        if self.mode == "live" and r.get("src") != "live":
            return None
        V.pop("look")
        got = serve_model.trade(V, bid, ask)
        if got is None or r["lg"].startswith(self.minimum_only or ("-",)):
            return None
        return ("enter", got[0], got[1])

    # ----------------------------------------------------------------- sizing
    def bet_size(self, now: float) -> tuple[float, str, str]:
        """(dollars a bet, ladder state, reason): `bot/ladder.arm_stake` on
        this book's own graded fills. Re-read when a new fill is graded or a
        position closes, and at most every ten minutes otherwise."""
        key = (len(self.store.logs("mid5")), len(self.store.positions(self.mode)) -
               len(self.store.positions(self.mode, open_only=True)))
        if key == self._stake_at[0] and now - self._stake_at[1] < 600:
            return self._stake_at[2]
        rule = self.rule if self.hold else None
        ev = evidence(self.store, self.mode, rule=rule)
        recent = evidence(self.store, self.mode, last=self.ladder.recent_window, rule=rule)
        out = arm_stake(self.stake, ev, recent, self.ladder)
        if out[:2] != self._stake_at[2][:2]:
            self.store.log("ladder", ts=now, stake=out[0], state=out[1], why=out[2], n=ev["n_clv"],
                           mean=ev["mean_clv"], lo=ev["clv_lo"], pnl=ev["pnl"])
            log.warning("[%s] bet size $%.2f (%s): %s", self.mode, out[0], out[1], out[2])
        self._stake_at = (key, now, out)
        return out

    # ----------------------------------------------------------------- entry
    def _enter(self, r: dict, st: dict, side: str, price: float, now: float, explore: bool = False) -> None:
        slug = r["slug"]
        M = self.S["m"][slug]
        stake, state, why = (0.0, "explore", "") if explore else self.bet_size(now)
        if not explore and (state == STATE_OFF or stake <= 0):
            return self.store.log("skip", market=slug, ts=now, why=f"ladder {why}", side=side,
                                  price=round(price, 4), mode=self.mode)
        shares = max(1, int(stake // price))                      # paper's arithmetic, on the raw float
        cost = shares * (price + fee(price))
        base = {"side": side, "price": round(price, 4), "shares": shares, "bid": r["bid"], "ask": r["ask"],
                "f": r["f"], "score": r["score"], "mode": self.mode, "src": r.get("src"),
                "rule": "explore" if explore else self.rule}
        if not explore and self.mode == "live":
            if r.get("src") != "live":                     # a re-check of the 30 s old copy can be the same copy
                return self.store.log("skip", market=slug, ts=now, why="price is the 30 s old public copy", **base)
            crumbs = [p for p in self._held(slug) if not p["raw"].get("explore")]
            if len(crumbs) >= DUST_TRIES:
                return self.store.log("skip", market=slug, ts=now, why="only crumbs fill in this match", **base)
        if self.rule == "sdt007" and not explore:
            if self.guard.blocked() or not self.guard.room(cost):  # nothing to test if it could not be sent
                return self.store.log("skip", market=slug, ts=now, why=self.guard.blocked() or "no room under the cap",
                                      **base)
            if M.get("miss_t") == r["t"]:
                return None
            self.sleep(RECHECK_S)
            q2 = self.venue.bbo(slug)
            b2, a2 = q2.get("bid"), q2.get("ask")
            price2 = a2 if side == "long" else (None if b2 is None else 1 - b2)
            if self.mode == "live" and not explore and q2.get("src") != "live":
                price2 = None
            depth = None
            if price2 is not None and price2 <= price + 1e-9:
                try:
                    depth = self.venue.touch_size(slug, side)
                except Exception:                          # noqa: BLE001
                    log.exception("book read failed for %s", slug)
            if price2 is None or price2 > price + 1e-9 or depth is None or depth < shares:
                M["miss_t"] = r["t"]
                return self.store.log("miss", market=slug, ts=now, price2=price2, depth=depth,
                                      why="price moved" if price2 is None or price2 > price + 1e-9 else "depth", **base)
            base.update(price2=round(price2, 4), depth=depth)
        if self.rule == "sdt027" and not explore:
            why = self.guard.blocked() or (None if self.guard.room(cost) else "no room under the cap")
            if why:
                return self.store.log("skip", market=slug, ts=now, why=why, **base)
            self.sleep(RECHECK_S)
            q2 = self.venue.bbo(slug)                      # the whole test again, on the book as it is now
            again = serve_model.trade(M["serve"], q2.get("bid"), q2.get("ask")) \
                if self.mode != "live" or q2.get("src") == "live" else None
            depth = None
            if again and again[0] == side and abs(again[1] - price) > JUMP + 1e-9:
                again = None                               # something happened that the score does not show yet
            if again and again[0] == side:
                price = again[1]
                shares = max(1, int(stake // price))
                cost = shares * (price + fee(price))
                try:
                    depth = self.venue.touch_size(slug, side)
                except Exception:                          # noqa: BLE001
                    log.exception("book read failed for %s", slug)
            if depth is None or depth < shares:
                return self.store.log("miss", market=slug, ts=now, price2=again and round(again[1], 4), depth=depth,
                                      why="depth" if again and again[0] == side else "no longer cheap", **base)
            base.update(price2=round(price, 4), depth=depth, shares=shares, bid=q2["bid"], ask=q2["ask"],
                        fair=round(again[2], 4), serve=dict(M["serve"]["c"]), mid0=M["serve"]["mid0"])
        price = round(price, 4)                                   # what the venue is sent and the book records
        if slug in self._by_hand:                                 # never bet on top of the operator's own position
            return self.store.log("skip", market=slug, ts=now, why="held by hand", **base)
        blocked = self.guard.blocked()
        if blocked:
            return self.store.log("skip", market=slug, ts=now, why=blocked, **base)
        if not self.guard.room(cost):                             # paper: "skip if cash is short"
            return self.store.log("skip", market=slug, ts=now, why="no room under the cap", **base)
        hist = M.get("hist", "")
        lost2 = len(hist) >= 2 and set(hist[-2:]) == {"b" if side == "long" else "a"}
        tg = self._tags(st, side, price, r.get("srv_a"), lost2)
        cid = f"{'te' if explore else 'tn'}-{self.mode[0]}-{slug}-{r['t']}"
        filled, paid, raw = float(shares), fee(price) * shares, {"signal": base, "tags": tg}
        order_id = None
        if self.mode == "live":
            sent = dict(client_id=cid, ts=now, mode=self.mode, market=slug, grp=r["lg"], side=side,
                        purpose="explore" if explore else "entry", price=price, size=shares, status="unknown", raw=raw)
            self.store.put_order(**sent)                   # on record before it goes out
            t0 = time.time()
            o = self.venue.buy(slug, side, price, shares, cid)
            raw["ms"] = round((time.time() - t0) * 1000)
            raw["response"] = o.raw
            self.guard.note_answer(o.raw)
            order_id = o.order_id or None
            filled, paid = self._read_fill(o, price, raw)
            if filled <= 0 and not _final(o, raw):
                self.store.put_order(**{**sent, "order_id": order_id})
                return self.store.log("unknown", market=slug, ts=now, err=(o.raw or {}).get("error"), **base)
            if o.status == OrderStatus.REJECTED or filled <= 0:
                self.store.put_order(client_id=cid, ts=now, mode=self.mode, market=slug, grp=r["lg"], side=side,
                                     purpose="explore" if explore else "entry", price=price, size=shares,
                                     status="missed",
                                     order_id=order_id, raw=raw)
                self.store.log("missed", market=slug, ts=now, **base)
                return
        with self.store.atomic():
            self.store.put_order(client_id=cid, ts=now, mode=self.mode, market=slug, grp=r["lg"], side=side,
                                 purpose="explore" if explore else "entry", price=price, size=shares, filled=filled,
                                 fill_price=price,
                                 fee=paid, status="filled", order_id=order_id, raw=raw)
            self.store.open_position(self.mode, slug, side, filled, price, round(filled * price + paid, 6), now,
                                     grp=r["lg"], raw={"f": r["f"], "score": r["score"], "tags": tg, "fee": paid,
                                                       "client_id": cid, **({"explore": True} if explore else {}),
                                                       })
        self.S["mid5"].append({"cid": cid, "slug": slug, "due": now + 300,
                               "what": "explore" if explore else "entry", "side": side, "price": price})
        self.store.log("enter", market=slug, ts=now, filled=filled, fee=paid, tags=tg, **base)
        log.info("[%s] ENTER %s %s %.0f @ %.2f f=%.3f [%s]", self.mode, slug, side, filled, price, r["f"], r["score"])

    def _tags(self, st: dict, side: str, price: float, srv_a, lost2: bool) -> dict:
        return tags(st, side, price, srv_a, lost2)

    def _read_fill(self, o: Order, limit: float, raw: dict) -> tuple[float, float]:
        """(shares filled, fee charged) for an immediate-or-cancel order.

        The fee is the venue's own figure wherever it gave one: the order
        read-back first, else the fill execution in the synchronous answer
        (`commissionNotionalTotalCollected` on the order as filled). Only
        with neither is it modelled at 0.0695. Live 2026-12-22: the
        read-back was missing on every entry, the model booked 1.34c on a
        share the venue's fill execution charged 1c for, and an exit at 0.94
        was charged nothing. Cost is booked at the limit, the worst the
        order could have paid."""
        filled = float(o.filled or 0.0)
        charged = None
        source = None
        if o.order_id:
            try:
                back = self.venue.order(o.order_id)
            except Exception:                              # noqa: BLE001
                log.exception("fill read-back failed for %s", o.order_id)
                back = None
            if back is not None:
                filled = max(filled, float(back.filled or 0.0))
                v = (back.raw or {}).get("venue") or {}
                raw["read_back"] = back.status.value
                raw["venue_avg_px"] = (v.get("avgPx") or {}).get("value") if isinstance(v.get("avgPx"), dict) else None
                charged = _money(v.get("commissionNotionalTotalCollected"))
                source = "venue" if charged is not None else None
        if charged is None:
            for ex in reversed(((o.raw or {}).get("response") or {}).get("executions") or []):
                if str(ex.get("type") or "") not in ("EXECUTION_TYPE_FILL", "EXECUTION_TYPE_PARTIAL_FILL"):
                    continue
                order = ex.get("order") or {}
                charged = _money(order.get("commissionNotionalTotalCollected"))
                if raw.get("venue_avg_px") is None and isinstance(order.get("avgPx"), dict):
                    raw["venue_avg_px"] = order["avgPx"].get("value")
                source = "venue (fill execution)" if charged is not None else None
                break
        if charged is None:
            from sportsbot.exchanges.polymarket_us import taker_fee_us
            charged = taker_fee_us(limit, filled, self.FEE_SPORT)
            source = "modelled 0.0695"
        raw["fee_source"] = source
        return filled, float(charged)

    # ------------------------------------------------------------------ exit
    def _exit(self, r: dict, value: float, now: float) -> None:
        """Sell the position at `value` a share (the registered exit price) by
        buying the opposite side at 1 - value, immediate-or-cancel."""
        slug = r["slug"]
        pos = self._bet(slug)
        other = "short" if pos["side"] == "long" else "long"
        buy_px = round(1.0 - value, 4)
        size = float(pos["size"])
        if self.mode == "live":
            # Buying more of the other side than the venue holds would open a new position there. Send at most
            # what it holds of this one (its net, less what our other rows in the match account for).
            if time.time() - self.guard.key_refused_at < 60:   # the venue is refusing this key: once a minute
                return
            sign = 1.0 if pos["side"] == "long" else -1.0
            rest = sum(float(p["size"]) * (1.0 if p["side"] == "long" else -1.0) for p in self._held(slug)
                       if p["id"] != pos["id"])
            try:
                held = sign * (self.venue.positions(slug).get(slug, 0.0) - rest)
            except Exception as exc:                       # noqa: BLE001 — next tick asks again
                return self.store.log("exit_blocked", market=slug, ts=now, why=f"positions unread: {exc!r}"[:200])
            if held < size - 1e-6:
                self.store.log("exit_blocked" if held < 1e-6 else "exit_reduced", market=slug, ts=now, size=size,
                               held=round(held, 4), why="the venue holds less than the book")
                if held < 1e-6:
                    return
                size = round(held, 4)
        cid = f"tx-{self.mode[0]}-{slug}-{r['t']}"
        filled, paid, raw, order_id = size, fee(value) * size, {"f": r["f"], "bid": r["bid"], "ask": r["ask"]}, None
        if self.mode == "live":
            t0 = time.time()
            sent = dict(client_id=cid, ts=now, mode=self.mode, market=slug, grp=pos["grp"], side=other,
                        purpose="exit", price=buy_px, size=size, status="unknown", raw=raw)
            self.store.put_order(**sent)
            o = self.venue.buy(slug, other, buy_px, size, cid)
            raw["ms"] = round((time.time() - t0) * 1000)
            raw["response"] = o.raw
            self.guard.note_answer(o.raw)
            order_id = o.order_id or None
            filled, paid = self._read_fill(o, buy_px, raw)
            if filled <= 0 and not _final(o, raw):
                self.store.put_order(**{**sent, "order_id": order_id})
                return self.store.log("unknown", market=slug, ts=now, err=(o.raw or {}).get("error"), exit=True)
            if o.status == OrderStatus.REJECTED or filled <= 0:
                self.store.put_order(client_id=cid, ts=now, mode=self.mode, market=slug, grp=pos["grp"], side=other,
                                     purpose="exit", price=buy_px, size=size, status="missed", order_id=order_id,
                                     raw=raw)
                self.store.log("exit_missed", market=slug, ts=now, value=value, f=r["f"])
                return
        with self.store.atomic():
            self.store.put_order(client_id=cid, ts=now, mode=self.mode, market=slug, grp=pos["grp"], side=other,
                                 purpose="exit", price=buy_px, size=size, filled=filled, fill_price=buy_px, fee=paid,
                                 status="filled", order_id=order_id, raw=raw)
            self._close(pos, filled, value, paid, r.get("why") or "exit", now, f=r["f"])
        self.S["mid5"].append({"cid": cid, "slug": slug, "due": now + 300, "what": "exit", "side": pos["side"],
                               "price": value})

    def _close(self, pos: dict, shares: float, value: float, paid: float, how: str, now: float, f=None) -> None:
        """Book `shares` of the position closed at `value` a share, less the
        fee charged. A partial close splits the row; the rest stays open."""
        size = float(pos["size"])
        shares = min(shares, size)
        part_cost = float(pos["cost"]) * shares / size
        proceeds = round(shares * value - paid, 6)
        pnl = round(proceeds - part_cost, 6)
        raw = {**pos["raw"], "exit_f": f, "exit_fee": paid}
        if shares >= size - 1e-9:
            self.store.update_position(pos["id"], closed=now, proceeds=proceeds, pnl=pnl, how=how, raw=raw)
        else:
            self.store.update_position(pos["id"], size=size - shares, cost=round(float(pos["cost"]) - part_cost, 6))
            pid = self.store.open_position(pos["mode"], pos["market"], pos["side"], shares, pos["price"],
                                           round(part_cost, 6), pos["opened"], grp=pos["grp"], raw=raw)
            self.store.update_position(pid, closed=now, proceeds=proceeds, pnl=pnl, how=how)
        self.S["m"].setdefault(pos["market"], {})["exit_t"] = int(now)
        self.store.log(how, market=pos["market"], ts=now, side=pos["side"], shares=shares, entry=pos["price"],
                       value=round(value, 4), pnl=pnl, f=f, mode=pos["mode"], tags=pos["raw"].get("tags"))
        log.info("[%s] %s %s %s %.0f @ %.2f -> %.3f pnl %+.2f", pos["mode"], how.upper(), pos["market"],
                 pos["side"], shares, pos["price"], value, pnl)
        self.guard.check_stop()

    def _finals(self, now: float) -> None:
        """For every position sold before its match ended: how the match did
        end, beside the sale. A public read, no order; positions closed
        before this existed are filled in the same way (`final_from`)."""
        budget = 4
        for p in self.store.positions(self.mode):
            if p["closed"] is None or p["how"] == "settle" or "final" in p["raw"] or now - float(p["closed"]) > 4 * 86400 \
                    or now - self._final_try.get(p["id"], 0.0) < 600:
                continue
            if budget <= 0:
                return
            budget -= 1
            self._final_try[p["id"]] = now
            try:
                px = self.venue.settlement(p["market"])
            except Exception as exc:                       # noqa: BLE001 — asked again in ten minutes
                log.info("result unread for %s: %r", p["market"], exc)
                continue
            if px is not None:
                self.store.update_position(p["id"], raw={**p["raw"], "final": px if p["side"] == "long" else 1 - px,
                                                         "final_from": "settlement lookup", "final_at": now})

    def _pending(self, slug: str) -> bool:
        return self.mode == "live" and any(o["market"] == slug for o in self.store.orders("live", status="unknown"))

    def _resolve(self, now: float) -> None:
        with self.store.atomic():
            self._resolve_rows(now)

    def _resolve_rows(self, now: float) -> None:
        """Orders with no clear answer (a timeout, a lost connection, a 5xx):
        what the venue holds in that market, against this book, says what
        they filled. Nothing else is sent in the match until then."""
        if self.mode != "live":
            return
        for o in self.store.orders("live", status="unknown"):
            if now - float(o["ts"]) < RESOLVE_S:
                continue
            slug, sign = o["market"], (1.0 if o["side"] == "long" else -1.0)
            try:
                px = self.venue.settlement(slug)
                venue = None if px is not None else self.venue.positions(slug).get(slug, 0.0)
            except Exception as exc:                       # noqa: BLE001 — asked again next tick
                log.warning("order %s still unknown, positions unread: %r", o["client_id"], exc)
                continue
            ours = sum(float(p["size"]) * (1.0 if p["side"] == "long" else -1.0) for p in self._held(slug))
            if venue is None:
                # The match settled first, so the venue's position is gone and cannot say what filled. Book
                # the worse case for this book: the order filled if the side it bought lost, not if it won
                # (an entry on a loser is a full loss; an exit buys the other side, so the same test holds:
                # the winner was sold early, or the loser was still held).
                got = 0.0 if (px if o["side"] == "long" else 1 - px) > 0.5 else float(o["size"])
                self.store.log("resolved_after_settlement", market=slug, ts=now, assumed=got, purpose=o["purpose"])
            else:
                got = round(min(max(sign * (venue - ours), 0.0), float(o["size"])), 4)
            from sportsbot.exchanges.polymarket_us import taker_fee_us
            paid = taker_fee_us(float(o["price"]), got, self.FEE_SPORT)
            raw = {**o["raw"], "resolved": now, "fee_source": "modelled 0.0695"}
            rec = {k: o[k] for k in ("client_id", "ts", "mode", "market", "grp", "side", "purpose", "price", "size",
                                     "order_id")}
            self.store.log("resolved", market=slug, ts=now, filled=got, purpose=o["purpose"])
            if got <= 0:
                self.store.put_order(**rec, status="missed", raw=raw)
                continue
            self.store.put_order(**rec, status="filled", filled=got, fill_price=o["price"], fee=paid, raw=raw)
            if o["purpose"] == "exit":
                pos = self._bet(slug)
                if pos:
                    self._close(pos, got, 1.0 - float(o["price"]), paid, "exit", now)
                continue
            sig = raw.get("signal") or {}
            self.store.open_position("live", slug, o["side"], got, float(o["price"]),
                                     round(got * float(o["price"]) + paid, 6), float(o["ts"]), grp=o["grp"],
                                     raw={"f": sig.get("f"), "score": sig.get("score"), "tags": raw.get("tags"),
                                          "fee": paid, "client_id": o["client_id"],
                                          **({"explore": True} if o["purpose"] == "explore" else {})})

    def _settle_row(self, pos: dict, now: float) -> None:
        M = self.S["m"].setdefault(pos["market"], {})
        if now - M.get(f"try{pos['id']}", 0) < 60:
            return
        M[f"try{pos['id']}"] = now
        try:
            px = self.venue.settlement(pos["market"])
        except Exception:                                  # noqa: BLE001
            log.exception("settlement read failed for %s", pos["market"])
            return
        if px is not None:
            self._close(pos, float(pos["size"]), px if pos["side"] == "long" else 1 - px, 0.0, "settle", now)

    def _settle(self, slug: str, now: float) -> None:
        held = self._held(slug)
        if not held or self._pending(slug):
            return
        M = self.S["m"].setdefault(slug, {})
        if now - M.get("settle_try", 0) < 60:
            return
        M["settle_try"] = now
        try:
            px = self.venue.settlement(slug)
        except Exception:                                  # noqa: BLE001
            log.exception("settlement read failed for %s", slug)
            px = None
        if px is None:
            return                                         # not settled yet; keep the position
        for pos in held:
            self._close(pos, float(pos["size"]), px if pos["side"] == "long" else 1 - px, 0.0, "settle", now)

    # ------------------------------------------------------- bookkeeping
    def _mid5(self, now: float) -> None:
        """The US mid five minutes after each fill, for the paper comparison."""
        keep = []
        for w in self.S.get("mid5", []):
            if now < w["due"]:
                keep.append(w)
                continue
            try:
                q = self.venue.bbo(w["slug"])
            except Exception:                              # noqa: BLE001
                q = {}
            bid, ask = q.get("bid"), q.get("ask")
            ok = bid is not None and ask is not None and ask - bid <= MAX_SPREAD + 1e-9
            if not ok and now - w["due"] < GRADE_LATE_S:   # unread, one-sided or wide: ask again until it is too late
                keep.append(w)
                continue
            mid = (bid + ask) / 2 if ok and now - w["due"] <= GRADE_LATE_S + 1e-9 else None
            side_mid = None if mid is None else (mid if w["side"] == "long" else 1 - mid)
            self.store.log("mid5", market=w["slug"], ts=now, cid=w["cid"], what=w["what"], side=w["side"],
                           price=w["price"], bid=bid, ask=ask, side_mid=side_mid, late_s=round(now - w["due"], 1))
        self.S["mid5"] = keep

    def _reconcile(self, now: float) -> None:
        """Live only: the venue's tennis positions must equal the book's.
        Seen on two checks in a row, a difference blocks new entries."""
        if self.mode != "live" or now - self._last_reconcile < 60:
            return
        self._last_reconcile = now
        try:
            venue = {s: v for s, v in self.venue.positions().items() if self.SLUG.match(s)}
        except Exception:                                  # noqa: BLE001
            log.exception("reconcile: positions read failed")
            return
        ours_ever = self.store.traded("live")
        self._by_hand = {s for s in venue if s not in ours_ever}   # the operator's own bets: not ours to judge
        venue = {s: v for s, v in venue.items() if s in ours_ever}
        if self.hold:
            self._sold_by_hand(venue, now)
        ours: dict[str, float] = {}
        for p in self.store.positions("live", open_only=True):
            ours[p["market"]] = ours.get(p["market"], 0.0) + (p["size"] if p["side"] == "long" else -p["size"])
        diffs = [f"{s}: venue {venue.get(s, 0.0):+.2f} book {ours.get(s, 0.0):+.2f}"
                 for s in set(venue) | set(ours) if not self._pending(s) and abs(venue.get(s, 0.0) - ours.get(s, 0.0)) > 1e-6]
        if self._in_play is not None:
            # The venue clears a finished match's position minutes before it publishes the result (seen live
            # 2026-12-22: 7 minutes, and every new entry was blocked). Flat there, held here and no longer in
            # play is a settlement under way, not a disagreement.
            diffs = [d for d in diffs if not (abs(venue.get(d.split(": ")[0], 0.0)) < 1e-6
                                              and d.split(": ")[0] not in self._in_play)]
        found = "; ".join(sorted(diffs)) or None
        if found and self._mismatch_seen:
            self.guard.set_mismatch(found)
        elif not found:
            self.guard.set_mismatch(None)
        self._mismatch_seen = found

    def _sold_by_hand(self, venue: dict[str, float], now: float) -> None:
        """The operator sold one of our bets in the venue's own app: the venue
        holds less of it than the book, on two reads a minute apart, while the
        match is still being played and priced. The book follows, at the live
        price (marked `estimated`: the app's own fill is not ours to read)."""
        for slug in {p["market"] for p in self.store.positions("live", open_only=True)}:
            held, M = self._held(slug), self.S["m"].setdefault(slug, {})
            pos = held[0]
            sign = 1.0 if pos["side"] == "long" else -1.0
            left = sign * venue.get(slug, 0.0)
            gone = float(pos["size"]) - left
            if len(held) != 1 or left < -1e-6 or gone < 1e-6 or self._pending(slug) or slug not in (self._in_play or ()):
                M.pop("hand", None)
                continue
            st = M.get("st") or {}
            try:
                q = self.venue.bbo(slug)
            except Exception:                              # noqa: BLE001 -- asked again in a minute
                continue
            bid, ask = q.get("bid"), q.get("ask")
            if q.get("src") != "live" or bid is None or ask is None or not 0 < ask - bid <= SELL_SPREAD + 1e-9 \
                    or not 0.03 <= (bid + ask) / 2 <= 0.97 or max(st.get("sets_a", 0), st.get("sets_b", 0)) >= 2:
                M.pop("hand", None)                        # over, or about to be: that is a settlement
                continue
            if M.get("hand") is None or abs(M["hand"]["gone"] - gone) > 1e-6:
                M["hand"] = {"gone": gone, "n": 1}
                continue
            M["hand"]["n"] += 1
            if M["hand"]["n"] < HAND_CHECKS:
                continue
            M.pop("hand")
            value = bid if pos["side"] == "long" else 1 - ask
            pos["raw"]["estimated"] = "sold in the app; booked at the live price"
            self._close(pos, gone, value, fee(value, serve_model.FEE) * gone, "manual_app", now)
            log.warning("[live] %s: %.2f share(s) sold by the operator in the app, booked at %.2f", slug, gone, value)

    def _prune(self, now: float) -> None:
        held = {p["market"] for p in self.store.positions(self.mode, open_only=True)}
        for slug in [s for s, M in self.S["m"].items() if now - M.get("seen", now) > 86400 and s not in held]:
            self.S["m"].pop(slug, None)
            self.S["anchor"].pop(slug, None)

    def run(self) -> None:
        stop = {"now": False}
        signal.signal(signal.SIGTERM, lambda *_: stop.update(now=True))
        log.warning("%s sleeve starting: mode=%s (%s) stake=$%.2f stop=$%.2f", self.name, self.mode,
                    self.guard.armed_reason, self.stake, self.guard.stop_usd)
        self.store.log("start", mode=self.mode, reason=self.guard.armed_reason, stake=self.stake,
                       stop_usd=self.guard.stop_usd)
        self.guard.warn_left_live()
        while not stop["now"]:
            t0 = time.time()
            try:
                self.tick(t0)
            except Exception as exc:                       # noqa: BLE001
                log.exception("tick failed")
                self.store.log("error", err=repr(exc)[:300])
            end = t0 + max(self.every, time.time() - t0 + 1.0)     # 15 s start to start, as the recorder samples
            while not stop["now"] and time.time() < end:
                time.sleep(0.5)
        log.warning("sleeve stopping (it holds no resting orders; open positions stay to settle)")


def _aside(p: dict) -> bool:
    """A position the rule does not manage: the one-share-a-match order, or a
    fill under half a SHARE (Polymarket US fills 0.01). A partial fill of a
    share or more is a position like any other. Held to settlement; it must
    not stop the rule from trading the match."""
    return bool(p["raw"].get("explore")) or float(p["size"]) < DUST


def _final(o: Order, raw: dict) -> bool:
    """Did the venue say this unfilled order is over (refused, expired or
    cancelled)? If not, it may still be, or have been, a live order."""
    if (o.raw or {}).get("unknown"):
        return False
    if (o.raw or {}).get("error") or (o.raw or {}).get("reject_reason"):
        return True
    if raw.get("read_back") in (OrderStatus.CANCELED.value, OrderStatus.REJECTED.value):
        return True
    kinds = {str(e.get("type") or "") for e in ((o.raw or {}).get("response") or {}).get("executions") or []}
    return bool(kinds & {"EXECUTION_TYPE_EXPIRED", "EXECUTION_TYPE_CANCELED", "EXECUTION_TYPE_REJECTED"})


def held_results(store: SleeveStore, mode: str, rule: str) -> list[tuple[str, float]]:
    """(match, result a share net of price and fee) of each finished bet of a
    held rule, oldest first. A bet the operator sold counts at its match's
    result once that is known: the rule is judged on what it chose."""
    mine = {o["client_id"] for o in store.orders(mode, "filled") if o["purpose"] == "entry"
            and (o["raw"].get("signal") or {}).get("rule") == rule and float(o["filled"] or 0) >= DUST}
    rows: dict[str, list] = {}
    for p in store.positions(mode):
        if p["closed"] is None or p["raw"].get("client_id") not in mine:
            continue
        size, cost = float(p["size"]), float(p["cost"])
        end = float(p["pnl"] or 0) if p["how"] == "settle" else \
            size * p["raw"]["final"] - cost if "final" in p["raw"] else None
        if end is not None:
            x = rows.setdefault(p["raw"]["client_id"], [p["market"], 0.0, 0.0])
            x[1], x[2] = x[1] + end, x[2] + size
    return [(m, a / n) for m, a, n in rows.values()]


def evidence(store: SleeveStore, mode: str, last: Optional[int] = None, rule: Optional[str] = None) -> dict:
    """What this book's own filled entries say, in the shape `bot/ladder`
    reads (`portfolio.arm_evidence`). One graded fill = one filled entry
    whose five-minute mid was read: the side's mid five minutes later, minus
    the price paid, minus the fee paid per share. Net of the fee, so a size
    step is never earned on an edge the fee eats. Clustered by match.
    `last` keeps the newest N graded fills.

    With `rule` (a rule held to the end) the grade is the finished bet's own
    result a share instead, and only that rule's bets count: its claim is
    about who wins, which a five-minute price cannot settle."""
    from sportsbot.signals.sharp import cluster_bootstrap_mean

    entries = {o["client_id"]: o for o in store.orders(mode, "filled") if o["purpose"] == "entry"}
    vals: list[float] = []
    clusters: list[str] = []
    if rule:
        for match, x in held_results(store, mode, rule):
            clusters.append(match)
            vals.append(x)
    for r in [] if rule else store.logs("mid5"):
        d = r["data"]
        o = entries.get(d.get("cid"))
        if o is None or d.get("what") != "entry" or d.get("side_mid") is None:
            continue
        filled = float(o["filled"] or 0)
        if filled <= 0 or filled < DUST * float(o["size"] or 0):   # 0.01 share of an order is not a graded fill
            continue
        if (d.get("late_s") or 0) > GRADE_LATE_S:
            continue
        paid = float(o["fill_price"] if o["fill_price"] is not None else o["price"])
        vals.append(float(d["side_mid"]) - paid - float(o["fee"] or 0) / filled)
        clusters.append(str(o["market"]))
    if last is not None:
        vals, clusters = vals[-last:], clusters[-last:]
    ci = cluster_bootstrap_mean(vals, clusters, n_boot=1000, seed=3) if vals else None
    return {"n_clv": len(vals), "mean_clv": (ci["mean"] if ci else None), "clv_lo": (ci["lo"] if ci else None),
            "clv_hi": (ci["hi"] if ci else None), "pnl": round(store.realised_pnl(mode, ever=True), 2)}


def sold_or_held(closed: list[dict]) -> dict:
    """Early sales whose match has ended, by reason: what they made, and what
    holding to the end would have made (the same cost, no second fee)."""
    out: dict[str, dict] = {}
    for p in closed:
        if p["how"] == "settle":
            continue
        r = out.setdefault(str(p["how"]), {"sold": 0, "result_known": 0, "would_have_won": 0, "pnl_as_sold": 0.0,
                                           "pnl_if_held": 0.0})
        r["sold"] += 1
        if "final" in p["raw"]:
            r["result_known"] += 1
            r["would_have_won"] += p["raw"]["final"] > 0.5
            r["pnl_as_sold"] = round(r["pnl_as_sold"] + float(p["pnl"] or 0), 4)
            r["pnl_if_held"] = round(r["pnl_if_held"] + float(p["size"]) * p["raw"]["final"] - float(p["cost"]), 4)
    return out


def by_rule(orders: list[dict], closed: list[dict]) -> dict:
    """Filled bets, finished bets and realised PnL under each rule."""
    of = {o["client_id"]: (o["raw"].get("signal") or {}).get("rule") or "?" for o in orders
          if o["purpose"] != "exit" and o["status"] == "filled"}
    out: dict[str, dict] = {}
    for rl in of.values():
        out.setdefault(rl, {"filled": 0, "finished": 0, "pnl": 0.0})["filled"] += 1
    for p in closed:
        rl = of.get(p["raw"].get("client_id"))
        if rl:
            out[rl]["finished"] += 1
            out[rl]["pnl"] = round(out[rl]["pnl"] + float(p["pnl"] or 0), 4)
    return out


def report(store: SleeveStore, mode: str, stop_usd: float, cfg: Optional[dict] = None) -> dict:
    pos = store.positions(mode)
    closed = [p for p in pos if p["closed"] is not None]
    orders = store.orders(mode)
    entries = [o for o in orders if o["purpose"] == "entry"]
    mids = [r["data"] for r in store.logs("mid5") if r["data"].get("what") == "entry"
            and r["data"].get("side_mid") is not None]
    drift = [m["side_mid"] - m["price"] for m in mids]
    rule = (cfg or {}).get("rule") if (cfg or {}).get("hold") else None
    ev = evidence(store, mode, rule=rule)
    lad = LadderConfig.from_cfg(cfg or {})
    base = float((cfg or {}).get("stake_usd", STAKE))
    size = arm_stake(base, ev, evidence(store, mode, last=lad.recent_window, rule=rule), lad)
    return {
        "mode": mode,
        "bet_size_usd": size[0],
        "bet_size_why": f"{size[1]}: {size[2]}",
        "graded_fills": ev["n_clv"],
        ("result_per_share_held" if rule else "net_5min_markout_per_share"): (None if ev["mean_clv"] is None else round(ev["mean_clv"], 4)),
        ("result_lower_bound" if rule else "net_5min_markout_lower_bound"): (None if ev["clv_lo"] is None else round(ev["clv_lo"], 4)),
        "by_rule": by_rule(orders, closed),
        "by_league": {g: {"orders": len(os), "filled": len([o for o in os if o["status"] == "filled"]),
                          "realised_pnl": round(sum(float(p["pnl"] or 0) for p in closed if p["grp"] == g), 4)}
                      for g in sorted({str(o["grp"]) for o in orders})
                      if (os := [o for o in orders if o["grp"] == g and o["purpose"] != "exit"])},
        "live_prices": (store.get_kv(f"quotes:{mode}") or {}).get("live_stream"),
        "waiting_for_an_answer": len([o for o in orders if o["status"] == "unknown"]),
        "explore_orders": len([o for o in orders if o["purpose"] == "explore"]),
        "explore_filled": len([o for o in orders if o["purpose"] == "explore" and o["status"] == "filled"]),
        "explore_realised_pnl": round(sum(float(p["pnl"] or 0) for p in closed if p["raw"].get("explore")), 4),
        "entry_orders": len(entries),
        "entries_filled": len([o for o in entries if o["status"] == "filled"]),
        "entries_missed": len([o for o in entries if o["status"] == "missed"]),
        "exit_orders_missed": len([o for o in orders if o["purpose"] == "exit" and o["status"] == "missed"]),
        "open": len(pos) - len(closed),
        "closed": len(closed),
        "fees_paid": round(sum(float(o["fee"] or 0) for o in orders if o["status"] == "filled"), 4),
        "realised_pnl": round(sum(float(p["pnl"] or 0) for p in closed), 4),
        "open_cost": round(store.open_cost(mode), 4),
        "mid_5min_after_entry_minus_price": (round(sum(drift) / len(drift), 4) if drift else None),
        "n_mid5": len(drift),
        "stop_usd": stop_usd,
        "stopped": store.get_kv("stopped"),
        "exits": {h: {"n": len(ps), "pnl": round(sum(float(p["pnl"] or 0) for p in ps), 4)}
                  for h in sorted({str(p["how"]) for p in closed}) if (ps := [p for p in closed if p["how"] == h])},
        "sold_early_or_held": sold_or_held(closed),
        "last": [{"when": iso(p["closed"]), "market": p["market"], "side": p["side"], "how": p["how"],
                  "pnl": p["pnl"]} for p in closed[-8:]],
    }
