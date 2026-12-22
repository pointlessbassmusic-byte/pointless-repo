"""Executor: BetIntent -> order on the venue (or paper simulator), with
idempotent submission, TTL cancellation, fill reconciliation, and full
persistence.

Exposure accounting is fill-based: a bets row records only what actually
filled (resting size is not exposure). Resting orders are tracked and
reconciled each cycle so later fills on live venues still become bets; a
failed cancel keeps the order tracked and is retried next cycle.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from sportsbot.bot.portfolio import arm_of_intent
from sportsbot.core.books import tape_fill_bounds
from sportsbot.core.types import (
    BetIntent,
    MarketInfo,
    MarketQuote,
    Order,
    OrderStatus,
    OrderType,
    Side,
)
from sportsbot.data.store import Store
from sportsbot.exchanges.base import VOID_PAYOUT, ExchangeClient, TapeGap
from sportsbot.exchanges.paper import PaperExchange

log = logging.getLogger(__name__)


@dataclass
class _Tracked:
    order: Order
    intent: BetIntent
    placed_at: datetime
    booked_fill: float = 0.0   # fill size already recorded as a bet
    lookups_failed: int = 0    # get_order failures after it left the book
    first_fill_at: Optional[datetime] = None
    # Set when WE cancelled a live order: it stays tracked until reconcile
    # reads its final fill, because a fill can land between the last
    # reconcile and the cancel, and the venue's order reads lag a cancel.
    canceled_at: Optional[datetime] = None


MAX_FINAL_LOOKUPS = 10         # cycles to keep asking the venue for a final fill


def _book_snapshot(quote: Optional[MarketQuote]) -> Optional[dict]:
    if quote is None:
        return None
    return {"bid": quote.bid, "ask": quote.ask,
            "bid_size": quote.bids[0].size if quote.bids else None,
            "ask_size": quote.asks[0].size if quote.asks else None}


def queue_ahead(quote: Optional[MarketQuote], side: Side, price: float) -> Optional[float]:
    """Contracts resting on OUR side at our price or better when the order
    goes in: the queue a maker order joins (it fills only after those trade).
    YES buys rest among the YES bids; a NO buy at q rests among the YES asks
    at 1 - q. None without a book. Recorded per order so fill share can be
    read against queue depth."""
    if quote is None:
        return None
    eps = 1e-9
    if side == Side.YES:
        levels = [lv for lv in quote.bids if lv.price >= price - eps]
    else:
        yes_px = 1.0 - price
        levels = [lv for lv in quote.asks if lv.price <= yes_px + eps]
    if not quote.bids and not quote.asks:
        return None
    return round(sum(float(lv.size) for lv in levels), 6)


# Venue-side order lifetime: the local TTL cancels resting orders each
# cycle, but a crashed process or a failed cancel would leave a quote
# resting into the game, where faster watchers pick it off (EDGE_VERDICT
# Result 23). Every order therefore carries a venue-enforced expiry a
# little past the TTL. Polymarket's SDK requires >= 3 minutes ahead.
VENUE_MIN_EXPIRY_S = 240.0
EXPIRY_GRACE_S = 60.0
EXPIRY_BEFORE_START_S = 60.0


def venue_expiry(placed_at: datetime, ttl_seconds: float) -> datetime:
    return placed_at + timedelta(seconds=max(ttl_seconds + EXPIRY_GRACE_S, VENUE_MIN_EXPIRY_S))


def _queue_ahead(order: Order) -> Optional[float]:
    """Contracts resting at our price when we posted, from the book stored
    on the order (YES frame: a NO bid at L sits behind the YES ask at
    1 - L). 0 when we posted at a new best price; None when unknown."""
    book = (order.raw or {}).get("book") or {}
    if order.side == Side.YES:
        level, size = book.get("bid"), book.get("bid_size")
        if level is None:
            return None
        if order.price > level + 1e-9:
            return 0.0
        return float(size) if size is not None and abs(order.price - level) < 1e-9 else None
    level, size = book.get("ask"), book.get("ask_size")
    if level is None:
        return None
    yes_price = 1.0 - order.price
    if yes_price < level - 1e-9:
        return 0.0
    return float(size) if size is not None and abs(yes_price - level) < 1e-9 else None


class Executor:
    def __init__(self, exchange: ExchangeClient, store: Store, mode: str = "paper",
                 order_ttl_seconds: float = 120.0) -> None:
        self.exchange = exchange
        self.store = store
        self.mode = mode
        self.order_ttl = order_ttl_seconds
        self._open: dict[str, _Tracked] = {}
        # Called with (bet_id, market, side, entry_price) for every booked
        # fill increment — the runner attaches the markout recorder here.
        self.on_fill = None

    # ------------------------------------------------------------------
    def submit(self, intent: BetIntent, quote: Optional[MarketQuote] = None) -> Order:
        market = intent.market
        token_id = market.yes_token_id if intent.side == Side.YES else market.no_token_id
        order = Order(
            client_id=intent.intent_id,     # deterministic: one order per intent
            intent_id=intent.intent_id,
            exchange=self.exchange.exchange,
            market_id=market.market_id,
            token_id=token_id,
            side=intent.side,
            order_type=OrderType.LIMIT_GTD,   # venue-expiring rest (venue_expiry)
            price=intent.price,
            size=intent.size,
            # A maker intent was priced to rest; on venues that honour it
            # (Polymarket US participateDontInitiate) it must not become a
            # taker fill at a price the edge math never approved.
            post_only=intent.maker,
        )
        log.info(
            "[%s] %s %s %.2f @ %.3f edge=%.3f (%s)",
            self.mode, intent.side.value.upper(), market.slug or market.market_id,
            intent.size, intent.price, intent.edge, intent.reason,
        )
        placed_at = datetime.now(timezone.utc)
        sport = market.sport.value if market.sport else "unknown"
        order.expires_at = venue_expiry(placed_at, self.order_ttl)
        # What the maker test needs per order (docs/MAKER_TEST.md): which
        # arm posted it, the book it saw, and when. Persisted in `raw`.
        order.raw = {
            "arm": arm_of_intent(sport, intent.reason),
            "reason": (intent.reason or "")[:120],
            "placed_at": placed_at.isoformat(),
            "start_time": market.start_time.isoformat() if market.start_time else None,
            "book": _book_snapshot(quote),
            "queue_ahead": queue_ahead(quote, intent.side, float(intent.price)),
        }
        # Post-only if the intent was priced to rest OR the arm is a maker
        # arm: either reason alone forbids crossing, and the flag can only
        # make the venue reject an order, never fill a worse one.
        order.post_only = bool(intent.maker) or str(order.raw["arm"]).endswith("/maker")
        start = market.start_time
        if start is not None and start.tzinfo is None:
            start = start.replace(tzinfo=timezone.utc)
        live_venue = not isinstance(self.exchange, PaperExchange)
        if (live_venue and start is not None
                and order.expires_at > start - timedelta(seconds=EXPIRY_BEFORE_START_S)):
            # Fail closed: the venue could not expire it before the game.
            # (Paper orders die with the process, so only real venues need it.)
            order.status = OrderStatus.REJECTED
            order.raw["error"] = "venue expiry would outlive the pre-game window"
            log.warning("refused %s: expiry %s not before start %s",
                        market.market_id, order.expires_at.isoformat(), start.isoformat())
            self._persist_order(order, intent)
            return order
        if isinstance(self.exchange, PaperExchange):
            order = self.exchange.place_order(order, quote=quote, market=market,
                                              now=placed_at)
        else:
            order = self.exchange.place_order(order)
        self._persist_order(order, intent)

        tracked = _Tracked(order=order, intent=intent, placed_at=placed_at)
        if order.filled > 0:
            self._note_fill(tracked, placed_at)
            self._book_fill(tracked, order.filled)
        if order.status in (OrderStatus.OPEN, OrderStatus.PARTIAL):
            self._open[order.client_id] = tracked
        return order

    def _persist_order(self, order: Order, intent: Optional[BetIntent] = None) -> None:
        if intent is not None:
            # Enough of the intent to book a fill after a restart, when the
            # in-memory tracker is gone: the bets row needs sport, model
            # probability and edge, not just the venue's price and size. Kept
            # on the order itself so every later persist carries it too.
            market = intent.market
            order.raw = {**(order.raw or {}), "intent": {
                "sport": market.sport.value if market.sport else "unknown",
                "prob": intent.prob, "edge": intent.edge, "price": intent.price,
                "side": intent.side.value, "market_id": market.market_id,
            }}
        raw = dict(order.raw or {})
        self.store.record_order(
            client_id=order.client_id, order_id=order.order_id,
            market_id=order.market_id, side=order.side.value,
            price=order.price, size=order.size, filled=order.filled,
            status=order.status.value, raw=raw,
        )

    def _book_fill(self, tracked: _Tracked, new_total_fill: float) -> None:
        """Record the newly filled increment as bet exposure."""
        increment = new_total_fill - tracked.booked_fill
        if increment <= 0:
            return
        intent = tracked.intent
        market = intent.market
        sport = market.sport.value if market.sport else "unknown"
        bet_id = self.store.record_bet(
            market_id=market.market_id,
            sport=sport,
            side=intent.side.value,
            model_prob=intent.prob,
            entry_price=intent.price,
            stake=round(intent.price * increment, 2),
            size=increment,
            edge=intent.edge,
            exchange=self.exchange.exchange.value,
            mode=self.mode,
            arm=arm_of_intent(sport, intent.reason),
        )
        tracked.booked_fill = new_total_fill
        self._notify_fill(bet_id, market, intent.side, intent.price)

    def _notify_fill(self, bet_id: int, market: MarketInfo, side: Side, price: float) -> None:
        if self.on_fill is None:
            return
        try:
            self.on_fill(bet_id, market, side, price)
        except Exception:
            log.exception("on_fill hook failed (fill is booked regardless)")

    def _note_fill(self, tracked: _Tracked, now: Optional[datetime] = None) -> None:
        """First time an order shows a fill: remember when, and how long
        it rested, on the order itself (the maker test reads it back)."""
        if tracked.first_fill_at is not None:
            return
        now = now or datetime.now(timezone.utc)
        tracked.first_fill_at = now
        tracked.order.raw = {**tracked.order.raw, "first_fill_at": now.isoformat(),
                             "rested_seconds": round((now - tracked.placed_at).total_seconds(), 1)}

    def _tape_client(self):
        ex = self.exchange
        return ex.data_client if isinstance(ex, PaperExchange) else ex

    def _tape_shadow(self, tracked: _Tracked, now: Optional[datetime] = None) -> None:
        """Apply the paper venue's fill rule to a LIVE order after the fact:
        how much the public tape printed through its level while it rested
        (bounded by the TTL and the game start). The maker test's fill
        share is real fills divided by this, order by order. Stored on the
        order as `tape_through`; failures leave it absent, never guessed."""
        now = now or datetime.now(timezone.utc)
        order = tracked.order
        market = tracked.intent.market
        before = min(now, tracked.placed_at + timedelta(seconds=self.order_ttl))
        if market.start_time is not None:
            start = market.start_time
            if start.tzinfo is None:
                start = start.replace(tzinfo=timezone.utc)
            before = min(before, start)
        client = self._tape_client()
        if client is None or before <= tracked.placed_at:
            return
        try:
            prints = client.recent_trades(market, tracked.placed_at)
        except TapeGap as exc:
            log.info("tape shadow skipped: %s", exc)
            return
        except Exception:
            log.exception("tape shadow failed for %s", order.market_id)
            return
        qa = (order.raw or {}).get("queue_ahead")
        bounds = tape_fill_bounds(prints, order.side, order.price,
                                  after=tracked.placed_at, before=before,
                                  queue_ahead=qa if qa is not None else _queue_ahead(order))
        extra = {"tape_strict": round(min(order.size, bounds["strict"]), 6)}
        if bounds["queue"] is not None:
            extra["tape_queue"] = round(min(order.size, bounds["queue"]), 6)
        order.raw = {**order.raw, "tape_through": round(min(order.size, bounds["through"]), 6),
                     "tape_printed": round(bounds["through"], 6),   # uncapped: read against queue_ahead
                     **extra,
                     "tape_prints": len(prints),
                     "rested_seconds": order.raw.get(
                         "rested_seconds",
                         round((before - tracked.placed_at).total_seconds(), 1))}

    def resting_stake_by_sport(self) -> dict[str, float]:
        """Unfilled stake (price x remaining size) of tracked resting orders,
        per sport key. The touch arm counts it against the sport budget so
        the orders that could fill never exceed what the book can carry."""
        out: dict[str, float] = {}
        for t in self._open.values():
            sport = t.intent.market.sport
            key = sport.value if sport else "unknown"
            remaining = max(0.0, float(t.order.size) - float(t.order.filled or 0.0))
            out[key] = out.get(key, 0.0) + float(t.order.price) * remaining
        return out

    def resting_stake_by_arm(self) -> dict[str, float]:
        """Unfilled stake of tracked resting orders per arm (the arm each
        order was tagged with at submit). Counts against the arm's budget."""
        out: dict[str, float] = {}
        for t in self._open.values():
            arm = str((t.order.raw or {}).get("arm") or "unknown")
            remaining = max(0.0, float(t.order.size) - float(t.order.filled or 0.0))
            out[arm] = out.get(arm, 0.0) + float(t.order.price) * remaining
        return out

    def resting_sides(self, market_id: str, arm: Optional[str] = None) -> set[Side]:
        """Sides with a tracked resting order on `market_id` (so a quoting
        arm does not stack orders on a side it already rests); with `arm`,
        only that arm's orders count."""
        return {t.order.side for t in self._open.values()
                if t.order.market_id == market_id
                and (arm is None or str((t.order.raw or {}).get("arm")) == arm)}

    # ------------------------------------------------------------------
    def reconcile_open_orders(self) -> None:
        """Refresh venue state for tracked resting orders; book any fills
        that happened since the last cycle (live maker fills). Paper
        resting orders fill only when the venue's public tape has printed
        through them (`PaperExchange.reconcile_resting`); those fills are
        booked as bets the same way live maker fills are."""
        if not self._open:
            return
        if isinstance(self.exchange, PaperExchange):
            for order in self.exchange.reconcile_resting(ttl_seconds=self.order_ttl):
                tracked = self._open.get(order.client_id)
                if tracked is None:
                    continue
                self._note_fill(tracked)
                self._book_fill(tracked, order.filled)
                if order.status == OrderStatus.FILLED:
                    self._tape_shadow(tracked)
                    self._open.pop(order.client_id, None)
                self._persist_order(order)
            return
        try:
            venue_orders = {o.order_id: o for o in self.exchange.get_open_orders()}
        except Exception:
            log.exception("reconcile: get_open_orders failed")
            return
        for client_id, tracked in list(self._open.items()):
            venue = venue_orders.get(tracked.order.order_id)
            if venue is not None:
                if venue.filled > tracked.order.filled:
                    tracked.order.filled = venue.filled
                    self._note_fill(tracked)
                    self._book_fill(tracked, venue.filled)
                    self._persist_order(tracked.order, tracked.intent)
            else:
                # No longer resting: filled, or canceled externally. Ask the
                # venue for the final fill count — guessing either way leaves
                # untracked exposure (if it filled) or phantom exposure (if
                # it was canceled).
                has_lookup = getattr(self.exchange, "get_order", None) is not None
                final = self._final_fill(tracked.order) if has_lookup else None
                if final is None and has_lookup:
                    # A transient lookup failure must not turn a filled order
                    # into "canceled": keep asking, up to a bound.
                    tracked.lookups_failed += 1
                    if tracked.lookups_failed < MAX_FINAL_LOOKUPS:
                        log.warning("reconcile: order %s left the book, final fill "
                                    "unknown (lookup %d/%d); retrying next cycle",
                                    tracked.order.order_id, tracked.lookups_failed,
                                    MAX_FINAL_LOOKUPS)
                        continue
                    log.error("reconcile: order %s final fill unknown after %d lookups; "
                              "keeping booked exposure only — RECONCILE MANUALLY",
                              tracked.order.order_id, MAX_FINAL_LOOKUPS)
                if final is not None and final > tracked.order.filled:
                    tracked.order.filled = final
                    self._note_fill(tracked)
                    self._book_fill(tracked, final)
                tracked.order.status = (OrderStatus.FILLED
                                        if final and final >= tracked.order.size - 1e-9
                                        else OrderStatus.CANCELED)
                # The tape shadow is taken now, while the window it rested
                # in is still recent (the maker test's fill-share denominator);
                # an order we cancelled rested only until the cancel.
                self._tape_shadow(tracked, tracked.canceled_at)
                self._persist_order(tracked.order, tracked.intent)
                log.info("reconcile: order %s left the book (final fill %s)",
                         tracked.order.order_id, final)
                self._open.pop(client_id, None)

    def _final_fill(self, order: Order) -> Optional[float]:
        get_order = getattr(self.exchange, "get_order", None)
        if get_order is None or not order.order_id:
            return None
        try:
            venue = get_order(order.order_id)
        except Exception:
            log.exception("get_order failed for %s", order.order_id)
            return None
        return None if venue is None else float(venue.filled)

    def restore_open_orders(self) -> int:
        """Startup pass over orders the previous process left resting (the
        tracker is in memory only). Any fill the venue reports beyond what was
        booked becomes a bets row; the remainder is canceled, never adopted:
        a resting order whose edge was computed by a dead process is not one
        this process has decided to keep. Returns the number handled."""
        if isinstance(self.exchange, PaperExchange):
            return 0
        n = 0
        for row in self.store.open_orders_rows():
            raw = row.get("raw") or {}
            order_id = row.get("order_id") or ""
            final = None
            if order_id:
                try:
                    get_order = getattr(self.exchange, "get_order", None)
                    venue = get_order(order_id) if get_order else None
                    final = None if venue is None else float(venue.filled)
                except Exception:
                    log.exception("restore: get_order failed for %s", order_id)
            booked = float(row.get("filled") or 0.0)
            if final is not None and final > booked:
                bet_id = self._book_row_fill(row, final - booked)
                booked = final
                self._notify_fill(bet_id, MarketInfo(exchange=self.exchange.exchange,
                                                     market_id=row["market_id"]),
                                  Side(row["side"]), float(row["price"]))
            status = "filled"
            if final is None or final < float(row.get("size") or 0.0) - 1e-9:
                if raw.get("venue_canceled"):
                    # cancelled by the previous process: only the fill was
                    # pending; an unreadable order is asked again next start
                    status = "canceled" if final is not None else "open"
                else:
                    ok = self.exchange.cancel_order(order_id or row["client_id"])
                    status = "canceled" if ok else "open"   # retried next start
                    if not ok:
                        log.warning("restore: cancel failed for %s", order_id)
            self.store.record_order(
                client_id=row["client_id"], order_id=order_id,
                market_id=row["market_id"], side=row["side"], price=row["price"],
                size=row["size"], filled=booked, status=status, raw=raw)
            n += 1
            log.info("restore: order %s -> %s (filled %.2f)", order_id, status, booked)
        return n

    def _book_row_fill(self, row: dict, inc: float) -> int:
        """A bets row for `inc` contracts filled on a persisted order row
        (the in-memory tracker is gone, so sport/prob/edge come from the
        intent stored on the row)."""
        raw = row.get("raw") or {}
        intent = raw.get("intent") or {}
        if not intent:
            # Pre-upgrade row with no intent: the exposure is real
            # whatever we know about why it was placed, so book it
            # with unknown provenance rather than lose it.
            log.error("order %s filled %.2f beyond booked with no stored "
                      "intent; booking as sport=unknown", row.get("order_id"), inc)
        return self.store.record_bet(
            market_id=row["market_id"], sport=intent.get("sport", "unknown"),
            side=row["side"], model_prob=float(intent.get("prob") or 0.0),
            entry_price=float(row["price"]),
            stake=round(float(row["price"]) * inc, 2), size=inc,
            edge=float(intent.get("edge") or 0.0),
            exchange=self.exchange.exchange.value, mode=self.mode,
            arm=raw.get("arm") or arm_of_intent(intent.get("sport", "unknown"),
                                                raw.get("reason")))

    def recover_fills(self, since: str, apply: bool = False) -> list[dict]:
        """Fills the venue shows on orders this book closed without one.

        Every order persisted as canceled/filled since `since` is read back
        from the venue; a fill beyond what the row booked is listed and, with
        `apply`, booked as a bets row and written to the order row. Reads the
        venue only: nothing is placed or cancelled. For a book whose orders
        left the venue's book while no final-fill read existed (Polymarket
        US until 2026-12-21). Run it with the trading unit stopped."""
        get_order = getattr(self.exchange, "get_order", None)
        if get_order is None or isinstance(self.exchange, PaperExchange):
            raise ValueError("recover_fills needs a live venue client with get_order")
        found = []
        for row in self.store.orders_rows(("canceled", "filled"), since=since):
            order_id = row.get("order_id") or ""
            if not order_id:
                continue
            venue = get_order(order_id)
            if venue is None:
                log.warning("recover: order %s unreadable; skipped", order_id)
                continue
            booked, final = float(row.get("filled") or 0.0), float(venue.filled)
            if final <= booked + 1e-9:
                continue
            item = {"order_id": order_id, "market_id": row["market_id"], "side": row["side"],
                    "price": float(row["price"]), "booked": booked, "venue_filled": final,
                    "increment": round(final - booked, 6), "placed": row.get("ts")}
            found.append(item)
            if not apply:
                continue
            item["bet_id"] = self._book_row_fill(row, final - booked)
            raw = {**(row.get("raw") or {}), "recovered_fill_at":
                   datetime.now(timezone.utc).isoformat()}
            self.store.record_order(
                client_id=row["client_id"], order_id=order_id, market_id=row["market_id"],
                side=row["side"], price=row["price"], size=row["size"], filled=final,
                status=("filled" if final >= float(row.get("size") or 0.0) - 1e-9
                        else row["status"]),
                raw=raw)
        return found

    def _canceled(self, client_id: str, tracked: _Tracked, now: datetime,
                  reason: Optional[str] = None) -> None:
        """A cancel the venue accepted. Paper books close at once (the paper
        venue settles its own fills synchronously). A live order stays
        tracked with `canceled_at` set and keeps its resting status in the
        store: reconcile books its final fill once it has left the venue's
        book, and a process that stops first leaves the row for
        `restore_open_orders`, which reads the fill and knows not to cancel
        it again (`raw.venue_canceled`)."""
        order = tracked.order
        order.raw = {**(order.raw or {}), "venue_canceled": True,
                     **({"canceled_reason": reason} if reason else {})}
        self._tape_shadow(tracked, now)
        if isinstance(self.exchange, PaperExchange):
            order.status = OrderStatus.CANCELED
            self._persist_order(order, tracked.intent)
            self._open.pop(client_id, None)
            return
        tracked.canceled_at = now
        self._persist_order(order, tracked.intent)

    def expire_stale_orders(self) -> int:
        """Cancel resting orders older than the TTL. Returns count canceled.
        A failed cancel keeps the order tracked so it is retried next cycle."""
        now = datetime.now(timezone.utc)
        n = 0
        for client_id, tracked in list(self._open.items()):
            if tracked.canceled_at is not None:
                continue            # cancelled already; reconcile reads its final fill
            if now - tracked.placed_at < timedelta(seconds=self.order_ttl):
                continue
            order = tracked.order
            ok = self.exchange.cancel_order(order.order_id or client_id)
            if ok:
                self._canceled(client_id, tracked, now)
                n += 1
            else:
                log.warning("cancel failed for %s; will retry next cycle",
                            order.order_id or client_id)
        return n

    RESTING_STATUSES = ("pending", "open", "partial")

    def cancel_all_resting(self, reason: str = "shutdown") -> int:
        """Cancel every tracked resting order now, TTL or not, and record why
        (`raw.canceled_reason`). The run loop calls this on SIGTERM so a
        restart never strands a paper order in memory or a live order on
        the venue. Each order still gets its tape shadow for the window it
        actually rested. A failed cancel stays tracked and is reported.
        Live orders also get a best-effort final-fill read now; the row stays
        resting so the next start re-reads the fill once the venue settles."""
        now = datetime.now(timezone.utc)
        n = 0
        for client_id, tracked in list(self._open.items()):
            order = tracked.order
            if tracked.canceled_at is None:
                ok = self.exchange.cancel_order(order.order_id or client_id)
                if not ok:
                    log.warning("shutdown cancel failed for %s", order.order_id or client_id)
                    continue
                self._canceled(client_id, tracked, now, reason)
                n += 1
            if client_id in self._open:            # live: book what the venue reports now
                final = self._final_fill(order)
                if final is not None and final > order.filled:
                    order.filled = final
                    self._note_fill(tracked)
                    self._book_fill(tracked, final)
                    self._persist_order(order, tracked.intent)
        return n

    def sweep_orphans(self) -> int:
        """Startup: order rows the store still shows resting from a previous
        process. Nothing in memory tracks them, so they would stay `open`
        forever and the maker report would count them as live orders. Paper
        rows are marked canceled/orphaned (the paper book they rested on
        died with the process). In live mode the venue is asked for its
        resting orders first and ours are cancelled there before the row is
        closed; a venue order the store does not know is logged, never
        touched. Orphaned rows carry no tape shadow (no market context) and
        the report excludes them from the fill share."""
        rows = [o for o in self.store.all_orders() if o.get("status") in self.RESTING_STATUSES
                and o.get("client_id") not in self._open]
        if not rows:
            return 0
        venue_open: dict[str, Order] = {}
        if self.mode == "live":
            try:
                for vo in self.exchange.get_open_orders():
                    venue_open[vo.order_id] = vo
                    venue_open[vo.client_id] = vo
            except Exception:
                log.exception("sweep: venue open-orders lookup failed; closing rows locally only")
        known_ids = {o.get("order_id") for o in rows} | {o.get("client_id") for o in rows}
        for oid, vo in venue_open.items():
            if oid not in known_ids:
                log.warning("sweep: venue holds resting order %s the store does not know; left alone", oid)
        n = 0
        for o in rows:
            vo = venue_open.get(o.get("order_id") or "") or venue_open.get(o.get("client_id") or "")
            if vo is not None:
                if not self.exchange.cancel_order(vo.order_id or vo.client_id):
                    log.warning("sweep: venue cancel failed for %s; row left resting for retry", vo.order_id)
                    continue
            raw = dict(o.get("raw") or {})
            raw.update({"orphaned": True, "canceled_reason": "orphaned_on_restart",
                        "orphaned_at": datetime.now(timezone.utc).isoformat()})
            self.store.record_order(
                client_id=o["client_id"], order_id=o.get("order_id") or "", market_id=o["market_id"],
                side=o["side"], price=float(o["price"]), size=float(o["size"]),
                filled=float(o.get("filled") or 0.0), status=OrderStatus.CANCELED.value, raw=raw)
            n += 1
        if n:
            log.warning("sweep: closed %d order row(s) orphaned by a previous process", n)
        return n

    def settle_paper(self, market_id: str, yes_won: bool) -> float:
        if isinstance(self.exchange, PaperExchange):
            return self.exchange.settle(market_id, yes_won)
        return 0.0

    def settle_paper_void(self, market_id: str, yes_payout: float = VOID_PAYOUT) -> float:
        if isinstance(self.exchange, PaperExchange):
            return self.exchange.settle_payout(market_id, yes_payout)
        return 0.0
