"""Touch-maker arm (rank 2 of the research report; measured as Result 15).

Rest at the venue's best bid or ask on a two-sided pre-game book and let
the half-spread, net of adverse selection, be the edge. There is no model
and no fair-value claim: the intent's `prob` is the market mid and its
`edge` is the distance from the mid to the resting price less the maker
fee -- the most a fill can earn if the mid does not move against it.

Why it exists. Result 15 (Polymarket MLB, 635 games): a bid one tick
under the taker's price earned +0.6 pt CLV per fill (+1.1 to +1.8 pt
behind informed flow) with intervals above zero, but every fill was a
queue-priority fill at the existing bid, and one tick deeper the edge
vanished. The one quantity the tape cannot give is the fill share of a
NEW order at the touch. This arm measures it: minimum size, both sides,
the bot's own TTL, every fill graded by the same CLV harness as the
model arms, under the same risk layer and allocation gate. Paper by
default; the paper venue's tape-verified fills carry the same
front-of-queue caveat, so only real orders settle the question.

What it never does: cross the spread, add to a losing side, size by any
Kelly fraction, or quote inside a one-tick book when asked to improve.

The same code runs the `underdog:` block (arm `<sport>/underdog/maker`):
the identical join-the-touch order, restricted to the side whose own price
is under `max_side_price` (0.35), at $0.50, on its own fixed budget. Its
basis is Result 15's maker edge, which was measured on every pre-start
print; buying underdogs as a TAKER is a measured loser (ledger 2026-10-12,
Results 6 and 21) and is never done here.

Order size comes from the stake ladder (bot/ladder.py) when the runner
passes one: it follows the arm's measured CLV, never a model's confidence.
A stepped-down or switched-off arm quotes only the side that reduces what
it already holds in a market (`reduce_side`), at maker prices.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Iterable, Optional

from sportsbot.core.types import BetIntent, MarketInfo, MarketQuote, Side

TOUCH_PREFIX = "touch"


@dataclass
class TouchConfig:
    enabled: bool = False
    sports: tuple[str, ...] = ("baseball",)
    improve: bool = False          # False: join the touch (what Result 15 measured)
    min_spread_ticks: int = 1      # book must be at least this wide (join); improving needs room
    max_spread: float = 0.10       # wider than this the touch is not a price
    sides: str = "both"            # both | yes | no
    stake_usd: float = 1.0         # dollars per resting order: minimum size by design
    max_stake_per_market: float = 4.0   # cost basis cap per market, both sides together
    min_minutes_to_start: float = 10.0
    max_hours_to_start: float = 8.0
    min_entry_price: float = 0.15
    max_entry_price: float = 0.85
    max_quote_age_s: Optional[float] = None   # refuse a book older than this (None = no check)
    prefix: str = TOUCH_PREFIX     # reason prefix -> the arm's signal (portfolio.arm_of_intent)
    min_side_price: float = 0.0    # the quoted side's OWN price must be >= this
    max_side_price: float = 1.0    # ... and < this (underdog block: 0.35)
    extra: dict = field(default_factory=dict)

    @classmethod
    def from_cfg(cls, cfg: dict, block: str = "touch") -> "TouchConfig":
        if block not in ("touch", "underdog"):
            raise ValueError("touch config block must be touch | underdog")
        dog = block == "underdog"
        t = dict(cfg.get(block, {}) or {})
        ex = cfg.get("execution", {}) or {}
        sports = t.get("sports", ["baseball"])
        if isinstance(sports, str):
            sports = [sports]
        sides = str(t.get("sides", "both")).lower()
        if sides not in ("both", "yes", "no"):
            raise ValueError("touch.sides must be both | yes | no")
        return cls(
            enabled=bool(t.get("enabled", False)),
            sports=tuple(str(s) for s in sports),
            improve=bool(t.get("improve", False)),
            min_spread_ticks=max(1, int(t.get("min_spread_ticks", 1))),
            max_spread=float(t.get("max_spread", 0.10)),
            sides=sides,
            stake_usd=float(t.get("stake_usd", 0.5 if dog else 1.0)),
            max_stake_per_market=float(t.get("max_stake_per_market", 1.0 if dog else 4.0)),
            min_minutes_to_start=float(t.get("min_minutes_to_start", 10.0)),
            max_hours_to_start=float(t.get("max_hours_to_start", 8.0)),
            min_entry_price=float(ex.get("min_entry_price", 0.15)),
            max_entry_price=float(ex.get("max_entry_price", 0.85)),
            max_quote_age_s=(None if t.get("max_quote_age_s") is None else float(t["max_quote_age_s"])),
            prefix=block,
            min_side_price=float(t.get("min_side_price", 0.0)),
            max_side_price=float(t.get("max_side_price", 0.35 if dog else 1.0)),
        )

    def runs(self, sport_key: str) -> bool:
        return self.enabled and sport_key in self.sports


def in_window(market: MarketInfo, cfg: TouchConfig, now: Optional[datetime] = None) -> tuple[bool, str]:
    """Is the game inside [min_minutes_to_start, max_hours_to_start]? Cheap,
    needs no book: the runner asks this before fetching a quote so a slate
    of hundreds of far-dated books costs no venue calls."""
    now = now or datetime.now(timezone.utc)
    if market.start_time is None:
        return False, "start time unknown — a touch order cannot rest into the game"
    start = market.start_time
    if start.tzinfo is None:
        start = start.replace(tzinfo=timezone.utc)
    mins = (start - now).total_seconds() / 60.0
    if mins < cfg.min_minutes_to_start:
        return False, f"too close to start ({mins:.0f}m)"
    if mins > cfg.max_hours_to_start * 60.0:
        return False, f"start {mins / 60.0:.1f}h away — outside the quoting window"
    return True, ""


def evaluate_touch(
    market: MarketInfo,
    quote: MarketQuote,
    cfg: TouchConfig,
    exposure: dict,
    resting_sides: Iterable[Side],
    maker_fee_fn: Callable[[float, str], float],
    now: Optional[datetime] = None,
    sport_budget: Optional[float] = None,
    style: str = "both",
    resting_usd: float = 0.0,
    stake_usd: Optional[float] = None,
    market_cap: Optional[float] = None,
    arm_budget: Optional[float] = None,
    arm_used: float = 0.0,
    reduce_side: Optional[Side] = None,
    reduce_contracts: float = 0.0,
    market_held: Optional[float] = None,
) -> tuple[Optional[BetIntent], str]:
    """One resting order at the touch for `market`, or the reason not to.

    One side per call: the other side is posted on the next cycle once
    this one rests (`resting_sides` carries what is already on the book),
    so a two-sided quote builds over two cycles and never self-crosses.
    `style` is the portfolio's answer for this sport ("none" means no
    funded arm). Every check fails closed.

    `stake_usd` is the ladder's size for this arm (None = the config's;
    0 = the arm is off). `market_cap` replaces the config's per-market cap,
    `arm_budget`/`arm_used` bound the arm's own filled + resting stake.
    `reduce_side` (a stepped-down arm holding a position here) restricts the
    quote to that side, sized to at most `reduce_contracts`, and skips the
    budget and side-price checks: it can only shrink what is held.
    `market_held` is this arm's own cost basis in the market (None = every
    arm's, the original reading).
    """
    sport_key = market.sport.value if market.sport else "unknown"
    if not cfg.runs(sport_key):
        return None, "touch arm not enabled for this sport"
    if style not in ("both", "maker"):
        return None, "no funded maker arm for this sport (portfolio allocation)"
    stake = cfg.stake_usd if stake_usd is None else float(stake_usd)
    reducing = reduce_side is not None and reduce_contracts > 0
    if not reducing and stake <= 0:
        return None, "ladder: arm stepped off (no new risk)"
    if quote.bid is None or quote.ask is None:
        return None, "no two-sided book"
    now = now or datetime.now(timezone.utc)
    age = max(0.0, (now - quote.ts).total_seconds())
    if cfg.max_quote_age_s is not None and age > cfg.max_quote_age_s:
        return None, f"old price ({age:.0f}s): resting at it would only be filled after a move"
    tick = market.tick_size or 0.01
    spread = quote.ask - quote.bid
    if spread <= 0:
        return None, "crossed or empty book"
    ticks = int(round(spread / tick))
    if ticks < cfg.min_spread_ticks:
        return None, f"spread {spread:.3f} is under {cfg.min_spread_ticks} tick(s)"
    if spread > cfg.max_spread + 1e-9:
        return None, f"spread {spread:.3f} wider than the {cfg.max_spread:.3f} touch limit"
    mid = (quote.bid + quote.ask) / 2.0
    if not (cfg.min_entry_price <= mid <= cfg.max_entry_price):
        return None, (f"mid {mid:.3f} outside the tradable band "
                      f"[{cfg.min_entry_price:.2f}, {cfg.max_entry_price:.2f}]")
    ok, why = in_window(market, cfg, now)
    if not ok:
        return None, why
    cap = cfg.max_stake_per_market if market_cap is None else float(market_cap)
    held = (float(market_held) if market_held is not None
            else float((exposure.get("by_market") or {}).get(market.market_id, 0.0)))
    if not reducing and held + stake > cap + 1e-9:
        return None, (f"market cost basis {held:.2f} + {stake:.2f} would pass "
                      f"the {cap:.2f} touch cap")
    if not reducing and arm_budget is not None and arm_used + stake > arm_budget + 1e-9:
        return None, f"arm budget {arm_budget:.2f} would be exceeded"
    if not reducing and sport_budget is not None:
        # Filled exposure PLUS what is already resting: a resting order can
        # fill at any moment, so unfilled stake reserves budget too. Measured
        # 2026-10-13 on the first touch-all cycle: without this the arm
        # posted 181 one-dollar orders against a $100 paper book.
        in_sport = float((exposure.get("by_sport") or {}).get(sport_key, 0.0)) + float(resting_usd or 0.0)
        if in_sport + stake > sport_budget + 1e-9:
            return None, f"sport budget {sport_budget:.2f} would be exceeded"

    # Prices in each side's own frame. Joining rests AT the touch; improving
    # rests one tick inside and needs the two improved levels to stay apart
    # (a YES bid at p and a NO bid at 1-p are the same level and would match
    # each other), so on a two-tick book only one side can improve.
    if cfg.improve:
        yes_px = round(quote.bid + tick, 4)
        no_px = round((1.0 - quote.ask) + tick, 4)
        if ticks < 2:
            return None, "one-tick book: nowhere to improve without crossing"
        both_fit = ticks >= 3
    else:
        yes_px = round(quote.bid, 4)
        no_px = round(1.0 - quote.ask, 4)
        both_fit = True

    resting = set(resting_sides)
    if reducing:
        wanted = [reduce_side]
    else:
        wanted = [Side.YES, Side.NO] if cfg.sides == "both" else (
            [Side.YES] if cfg.sides == "yes" else [Side.NO])
    for side in wanted:
        if side in resting:
            continue
        if not both_fit and side == Side.NO and Side.YES in resting:
            return None, "two-tick book: the improved YES side already rests"
        price = yes_px if side == Side.YES else no_px
        if not (0.0 < price < 1.0):
            continue
        if not reducing and not (cfg.min_side_price <= price < cfg.max_side_price):
            continue
        prob = mid if side == Side.YES else 1.0 - mid
        fee = float(maker_fee_fn(price, market.market_id))
        edge = prob - price - fee
        if edge <= 0:
            return None, f"maker fee {fee:.4f} eats the half-spread {prob - price:.4f}"
        per_order = stake if stake > 0 else cfg.stake_usd
        size = round(per_order / price, 2)
        if reducing:
            size = round(min(size, reduce_contracts), 2)
        if size <= 0:
            continue
        mode = ("reduce" if reducing else "improve" if cfg.improve else "join")
        reason = (f"{cfg.prefix} {mode} bid={quote.bid:.3f} ask={quote.ask:.3f} "
                  f"spread={spread:.3f} half={prob - price:.4f} fee={fee:.4f} age={age:.0f}s maker")
        return BetIntent(market=market, side=side, prob=prob, price=price, size=size,
                         edge=edge, kelly_fraction=0.0, reason=reason), reason
    if wanted and all(s in resting for s in wanted):
        return None, "both sides already resting"
    return None, "nothing to post"
