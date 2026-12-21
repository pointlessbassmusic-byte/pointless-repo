"""Find where a sportsbook bonus bet converts best, hedged on a US exchange.

Public reads only, no keys, no orders: ESPN's live DraftKings moneyline for
every NFL/NBA/NHL/MLB game starting within `hours`, and the other side's ask
on Kalshi (prod) and Polymarket US, each with its own taker fee. For a bonus
bet on team X, the pair locks `core.hedge.hedge(...)` whichever team wins.

DraftKings via ESPN stands in for the user's book: other books quote other
prices, so a candidate is re-priced with the book's actual odds
(`sportsbot bonus-hedge --odds ... --price ...`) before anything is placed.
Moneylines only: a sport whose game can draw (soccer) breaks the lock.
"""

from __future__ import annotations

import logging
import time
from typing import Callable, Optional

from sportsbot.core.hedge import american_to_decimal, hedge
from sportsbot.signals.book_lines import SPORTS, Recorder, current_line, side_price

log = logging.getLogger(__name__)
VENUES = ("kalshi", "us")
# The operator places these hedges by hand, so Polymarket US charges its
# app/web taker coefficient, not the API's 0.0695 (docs.polymarket.us/fees.md,
# read 2026-12-21): tiered by trailing 30-day taker volume, 0.11 below
# $10,000, which is also the `feeCoefficient` every market carries. A new
# account pays 0.0695 for its first 7 days; 0.11 is the conservative default.
US_APP_TAKER_THETA = 0.11


def venue_fee(venue: str, market_id: str = "") -> Callable[[float, float], float]:
    if venue == "kalshi":
        from sportsbot.exchanges.kalshi import kalshi_fee_multiplier, kalshi_taker_fee
        mult = kalshi_fee_multiplier(market_id)
        return lambda p, n: kalshi_taker_fee(p, n, mult)
    return lambda p, n: round(US_APP_TAKER_THETA * n * p * (1.0 - p), 6)


class Scanner:
    """Wraps the book-lines recorder's ESPN reads and venue matching; its
    `pm` slot holds the Kalshi client here (prod reads: demo data is synthetic)."""

    def __init__(self, recorder: Optional[Recorder] = None, clock: Callable[[], float] = time.time):
        if recorder is None:
            from sportsbot.exchanges.kalshi import KalshiClient
            recorder = Recorder(db=":memory:", pm=KalshiClient(env="prod"))
        self.rec, self.clock = recorder, clock

    def _odds(self, sport: str, game_id: str) -> Optional[dict]:
        path = SPORTS[sport][0].split("/")
        try:
            return current_line(self.rec._json(
                f"https://sports.core.api.espn.com/v2/sports/{path[0]}/leagues/{path[1]}"
                f"/events/{game_id}/competitions/{game_id}/odds"))
        except Exception as exc:  # noqa: BLE001
            log.debug("bonus-hedge: odds failed for %s: %s", game_id, exc)
            return None

    def candidates(self, bonus: float, hours: float = 24.0, sports=tuple(SPORTS)) -> list[dict]:
        now = self.clock()
        out = []
        for sport in sports:
            for g in self.rec.games(sport):
                if not (now < g["start"] <= now + hours * 3600) or g.get("home_won") is not None:
                    continue
                line = self._odds(sport, g["id"])
                if not line:
                    continue
                for venue, slot in (("kalshi", "pm"), ("us", "us")):
                    m, home_is_yes = self.rec.match(slot, sport, g)
                    if m is None:
                        continue
                    bid, ask = self.rec._book(slot, m)
                    for x_home in (True, False):
                        odds = line["home_ml"] if x_home else line["away_ml"]
                        price = side_price(home_is_yes, bid, ask, home=not x_home)   # buy NOT-X
                        if odds in (None, "None") or price is None or not 0.0 < price < 1.0:
                            continue
                        h = hedge(bonus, american_to_decimal(float(odds)), price, venue_fee(venue, m.market_id))
                        out.append({"sport": sport, "start": g["start"], "bet_on": g["home"] if x_home else g["away"],
                                    "against": g["away"] if x_home else g["home"], "odds": odds,
                                    "venue": venue, "market": m.market_id, "hedge": h})
        return sorted(out, key=lambda r: -r["hedge"].conversion)
