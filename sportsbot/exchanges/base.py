"""Venue-client contract. Both Polymarket and Kalshi clients implement this;
the bot trades through the interface only, so venues are swappable and a
paper-trading implementation can stand in for either.
"""

from __future__ import annotations

import abc
from datetime import datetime
from typing import Optional

from sportsbot.core.types import (
    Exchange,
    MarketInfo,
    MarketQuote,
    Order,
    Position,
    Side,
    TapePrint,
)

VOID_PAYOUT = 0.5   # what each share of a voided binary pays


class TapeGap(RuntimeError):
    """A venue's recorded tape does not cover the window asked for. Callers
    record nothing rather than read the gap as "no prints"."""


class ExchangeClient(abc.ABC):
    exchange: Exchange

    # --- discovery -------------------------------------------------------
    @abc.abstractmethod
    def list_sports_markets(self, sport_tag: str) -> list[MarketInfo]:
        """Active markets for a sport (venue tag/series, e.g. 'tennis', 'MLB')."""

    @abc.abstractmethod
    def get_quote(self, market: MarketInfo) -> MarketQuote:
        """Current YES order book / top of book."""

    # --- trading ---------------------------------------------------------
    @abc.abstractmethod
    def place_order(self, order: Order) -> Order:
        """Submit; returns the order with venue id + status. Must be safe to
        retry only via a fresh client_id (no blind resubmits)."""

    @abc.abstractmethod
    def cancel_order(self, order_id: str) -> bool: ...

    @abc.abstractmethod
    def get_open_orders(self) -> list[Order]: ...

    @abc.abstractmethod
    def get_positions(self) -> list[Position]: ...

    @abc.abstractmethod
    def get_balance(self) -> float:
        """Available spendable balance (USDC / USD)."""

    def get_resolution(self, market_id: str) -> Optional[bool]:
        """True if YES resolved as winner, False if NO, None if unresolved
        (or the venue doesn't support this query)."""
        return None

    def get_void(self, market_id: str) -> bool:
        """True if the market resolved void: no winner, every share pays
        VOID_PAYOUT (a 50/50 resolution after a walkover or cancellation).
        False when decided, unresolved, or the venue can't tell."""
        return False

    def get_payout(self, market_id: str) -> Optional[float]:
        """What each YES share paid when the market settled with NO winner
        (NO shares pay 1 minus it): VOID_PAYOUT for a void, or a venue's own
        price, e.g. Polymarket US settles a tie at 0.50 and a game that never
        started at its "last fair market price". None when decided (see
        get_resolution), unresolved, or the venue can't tell."""
        return VOID_PAYOUT if self.get_void(market_id) else None

    def recent_trades(self, market: MarketInfo, since: datetime) -> list[TapePrint]:
        """Public taker prints on `market` at or after `since`, YES frame,
        newest first. [] when the venue exposes no tape: the paper venue
        then never fills a resting order, which is the conservative
        answer."""
        return []

    # --- convenience -----------------------------------------------------
    def buy_price_for(self, quote: MarketQuote, side: Side) -> Optional[float]:
        """Price to buy `side` at, from a YES-side book: YES buys at the ask,
        NO buys at (1 - bid)."""
        if side == Side.YES:
            return quote.ask
        return None if quote.bid is None else round(1.0 - quote.bid, 6)
