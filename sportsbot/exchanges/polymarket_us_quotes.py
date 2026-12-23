"""Polymarket US live top of book: the authenticated markets websocket, in memory.

The public gateway's `/bbo` and `/book` are NOT live. They are served from a
CDN cache with `cache-control: public, max-age=30` (measured 2026-12-22: 75
reads one second apart, the content changed three times, 30 s apart), and the
venue's own docs say so in other words ("for real-time price updates and
order book data, use the WebSocket Markets Stream"; "the single most
effective way to stay within limits is to stop polling"). A rule that sets a
live score against that copy sees gaps that closed up to half a minute ago:
the tennis sleeve's first five live orders found nothing three times and 0.01
share once.

`QuoteFeed` keeps one connection to `wss://api.polymarket.us/v1/ws/markets`
with a MARKET_DATA subscription (the book, sent whole on every change) for
the slugs it is told to watch, on its own thread, and answers `quote(slug)`
from memory. A quote is given only while the connection that delivered it is
alive: a message, or the answer to a ping this class sends when the
connection is quiet, within `fresh_s`. (The venue's heartbeats cannot be
relied on: the trade tape on the same socket logs "no message in 90 s" many
times an hour.) After a drop every quote is forgotten until the new
connection has sent that market's book again.

`LiveQuotes` is the gate in front of it. This parser was written from the
venue's documentation and its public `/book` (the same shape), without a key
to test it against the real stream, so a live quote is used only once the
stream has agreed with the venue's public copy: the public best bid and ask
of a market must be a state the live book had at some moment in the last
minute. Two agreements switch the live quotes on; the check then repeats
every minute, on the market whose live book has gone longest without an
update (the one a silently dropped subscription would look like), and two
disagreements in a row switch them off and reconnect. Off means the caller
reads the public copy, as before, and records that it did.

Top of book here is the best price with at least `min_qty` (one whole share)
resting at it or better. The venue fills fractions of a share (0.5 share
rested at a best bid on 2026-12-22), and an order sized in whole shares that
meets such a level buys a fraction and is left holding it.

The docs show camelCase on one page and snake_case on another; the parser
takes both, like the trade tape's (`polymarket_us_tape`). The first messages
are kept (`samples`) so the first keyed session can be read by eye.

DATA ONLY: it reads, it never places an order.
"""
from __future__ import annotations

import asyncio
import json
import logging
import random
import threading
import time
from typing import Any, Awaitable, Callable, Iterable, Optional

from sportsbot.exchanges.polymarket_us import _dt, _px, sign_headers
from sportsbot.exchanges.polymarket_us_tape import MAX_PER_SUB, WS_PATH, WS_URL, _get

log = logging.getLogger(__name__)

MARKET_DATA = "SUBSCRIPTION_TYPE_MARKET_DATA"
MIN_QTY = 1.0                 # shares that must rest at a price, or better, for it to count as the touch
FRESH_S = 45.0                # a quote is given only if the connection answered within this long
PING_S = 15.0                 # a connection this quiet is pinged
PONG_S = 10.0                 # and dropped when the ping is not answered in this long
HISTORY_S = 180.0             # how long each market's past best prices are kept for the check
COVER_S = 60.0                # the public copy (cached 30 s) must match a live state at most this old
STALE_SUBS = 200              # markets no longer watched but still subscribed: reconnect to shed them
SAMPLES = 3


def _levels(rows: Any, best_high: bool) -> list[tuple[float, float]]:
    out = []
    for r in rows if isinstance(rows, list) else []:
        if not isinstance(r, dict):
            continue
        p, q = _px(_get(r, "px", "price")), _px(_get(r, "qty", "quantity"))
        if p is None or q is None or q <= 0 or not 0.0 < p < 1.0:
            continue
        out.append((p, q))
    return sorted(out, key=lambda x: x[0], reverse=best_high)


def _touch(levels: list[tuple[float, float]], min_qty: float) -> tuple[Optional[float], float]:
    """(price, shares at it or better) of the first level at which `min_qty`
    shares have been passed; (None, total) when the whole side holds less."""
    cum = 0.0
    for p, q in levels:
        cum += q
        if cum >= min_qty - 1e-9:
            return p, cum
    return None, cum


def parse_book(msg: Any, min_qty: float = MIN_QTY) -> Optional[tuple[str, dict]]:
    """(slug, quote) from one markets-websocket message carrying a book;
    None for anything else (heartbeats, trades, errors, the lite feed).
    The public `/book` answer has the same `marketData` and parses the same."""
    md = _get(msg, "marketData", "market_data") if isinstance(msg, dict) else None
    if not isinstance(md, dict):
        return None
    slug = _get(md, "marketSlug", "market_slug")
    bids, asks = _get(md, "bids"), _get(md, "offers", "asks")
    if not slug or not isinstance(bids, list) or not isinstance(asks, list):
        return None
    b, a = _levels(bids, True), _levels(asks, False)
    bid, bid_qty = _touch(b, min_qty)
    ask, ask_qty = _touch(a, min_qty)
    when = _dt(_get(md, "transactTime", "transact_time"))
    return str(slug), {"bid": bid, "ask": ask, "bid_qty": round(bid_qty, 4), "ask_qty": round(ask_qty, 4),
                       "first_bid": b[0][0] if b else None, "first_ask": a[0][0] if a else None,
                       "levels": [len(b), len(a)], "state": _get(md, "state"),
                       "venue_t": when.timestamp() if when else None}


def _same(a: Optional[float], b: Optional[float]) -> bool:
    return (a is None and b is None) or (a is not None and b is not None and abs(a - b) < 1e-9)


class QuoteFeed:
    def __init__(self, key_id: str, secret_key: str, connect: Optional[Callable[..., Any]] = None,
                 clock: Callable[[], float] = time.time, fresh_s: float = FRESH_S, ping_s: float = PING_S,
                 pong_s: float = PONG_S, max_backoff: float = 60.0, min_qty: float = MIN_QTY,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep, poll_s: float = 1.0) -> None:
        self.key_id, self.secret_key = key_id, secret_key
        self._connect, self.clock, self.sleep = connect, clock, sleep
        self.fresh_s, self.ping_s, self.pong_s = fresh_s, ping_s, pong_s
        self.max_backoff, self.min_qty, self.poll_s = max_backoff, min_qty, poll_s
        self._lock = threading.Lock()
        self._want: set[str] = set()
        self._quotes: dict[str, dict] = {}
        self._hist: dict[str, list[tuple[float, Optional[float], Optional[float]]]] = {}
        self._alive_at = 0.0
        self._thread: Optional[threading.Thread] = None
        self._stop = False
        self._restart = False
        self.samples: list[str] = []
        self.stats: dict[str, Any] = {"connects": 0, "messages": 0, "books": 0, "pings": 0, "errors": 0,
                                      "last_error": None}

    # ------------------------------------------------------------ the caller's side
    @property
    def has_credentials(self) -> bool:
        return bool(self.key_id and self.secret_key)

    def watch(self, slugs: Iterable[str]) -> None:
        """The markets to hold a live book for. Starts the connection on
        first use; a market no longer listed simply stops being asked for."""
        with self._lock:
            self._want = {str(s) for s in slugs if s}
        if self._thread is None and self.has_credentials and not self._stop:
            self._thread = threading.Thread(target=self._main, name="pmus-quotes", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop = True

    def restart(self) -> None:
        """Drop the connection and take every book again from a new one."""
        self._restart = True

    def quote(self, slug: str) -> Optional[dict]:
        """The live quote with its age in seconds, or None when there is
        none to trust (never connected, the connection went quiet, or this
        market's book has not arrived on the current connection)."""
        now = self.clock()
        with self._lock:
            if now - self._alive_at > self.fresh_s:
                return None
            q = self._quotes.get(slug)
            return None if q is None else {**q, "age_s": round(now - q["t"], 1)}

    def had(self, slug: str, bid: Optional[float], ask: Optional[float], within_s: float = COVER_S) -> Optional[bool]:
        """Was (bid, ask) this market's first level at some moment in the
        last `within_s` seconds? None when the record does not cover that
        whole stretch (the book arrived on this connection too recently)."""
        now = self.clock()
        with self._lock:
            h = self._hist.get(slug)
            if not h or h[0][0] > now - within_s or now - self._alive_at > self.fresh_s:
                return None
            start = now - within_s
            first = max((i for i, x in enumerate(h) if x[0] <= start), default=0)
            return any(_same(b, bid) and _same(a, ask) for _, b, a in h[first:])

    def covered(self, within_s: float = COVER_S) -> list[tuple[float, str]]:
        """(last update, slug) for every watched market whose record covers
        the last `within_s` seconds, longest-unchanged first."""
        now = self.clock()
        with self._lock:
            return sorted((self._quotes[s]["t"], s) for s, h in self._hist.items()
                          if s in self._want and s in self._quotes and h and h[0][0] <= now - within_s)

    def status(self) -> dict:
        now = self.clock()
        with self._lock:
            alive = now - self._alive_at <= self.fresh_s
            return {"connected": alive, "markets_with_a_book": len(self._quotes) if alive else 0,
                    "watched": len(self._want), **self.stats,
                    "last_answer_s_ago": None if not self._alive_at else round(now - self._alive_at, 1)}

    # ------------------------------------------------------------ the connection
    def _main(self) -> None:
        try:
            asyncio.run(self.run())
        except Exception:                                  # noqa: BLE001 — quotes just stop; callers fall back
            log.exception("quote feed stopped")

    def _open(self):
        headers = sign_headers(self.key_id, self.secret_key, "GET", WS_PATH)
        if self._connect is not None:
            return self._connect(WS_URL, headers)
        import websockets   # installed with the package's polymarket_us extra

        return websockets.connect(WS_URL, additional_headers=headers, ping_interval=20, max_size=2 ** 22)

    def _on_message(self, raw: Any) -> None:
        now = self.clock()
        with self._lock:
            self._alive_at = now
        self.stats["messages"] += 1
        try:
            msg = json.loads(raw)
        except (TypeError, ValueError):
            return
        if isinstance(msg, dict) and msg.get("error"):
            self.stats["errors"] += 1
            self.stats["last_error"] = str(msg.get("error"))[:200]
            log.warning("quote feed: %s", self.stats["last_error"])
            return
        got = parse_book(msg, self.min_qty)
        if got is None:
            return
        if len(self.samples) < SAMPLES:
            self.samples.append(str(raw)[:1500])
        slug, q = got
        q["t"] = now
        with self._lock:
            self._quotes[slug] = q
            h = self._hist.setdefault(slug, [])
            if not h or not (_same(h[-1][1], q["first_bid"]) and _same(h[-1][2], q["first_ask"])):
                h.append((now, q["first_bid"], q["first_ask"]))
            cut = now - HISTORY_S                          # keep the state that was standing at the cut-off
            while len(h) > 1 and h[1][0] <= cut:
                h.pop(0)
        self.stats["books"] += 1

    async def _ping(self, ws) -> None:
        """A quiet connection is asked whether it is still there. A venue
        with nothing to send says nothing (seen on the trade tape), so
        silence alone is not a dead connection, and an answered ping is what
        keeps an unchanged book a current one."""
        ping = getattr(ws, "ping", None)
        if ping is None:
            raise ConnectionError(f"no message in {self.ping_s:.0f} s")
        self.stats["pings"] += 1
        waiter = await ping()
        await asyncio.wait_for(waiter, timeout=self.pong_s)
        with self._lock:
            self._alive_at = self.clock()

    async def session(self) -> None:
        """One connection: subscribe to what is watched, keep the books,
        subscribe to what is added, until it drops or is stopped."""
        async with self._open() as ws:
            self.stats["connects"] += 1
            self._restart = False
            with self._lock:
                self._alive_at = self.clock()
            done: set[str] = set()
            n_sub = 0
            while not self._stop:
                if self._restart:
                    raise ConnectionError("restart asked for")
                with self._lock:
                    want = set(self._want)
                new = sorted(want - done)
                for i in range(0, len(new), MAX_PER_SUB):
                    n_sub += 1
                    await ws.send(json.dumps({"subscribe": {
                        "requestId": f"q{self.stats['connects']}-{n_sub}", "subscriptionType": MARKET_DATA,
                        "marketSlugs": new[i:i + MAX_PER_SUB]}}))
                done.update(new)
                if len(done - want) > STALE_SUBS:
                    raise ConnectionError("shedding finished markets")
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=self.poll_s)
                except asyncio.TimeoutError:
                    if self.clock() - self._alive_at >= self.ping_s:
                        await self._ping(ws)
                    continue
                self._on_message(raw)

    async def run(self) -> None:
        backoff = 1.0
        while not self._stop:
            t0 = self.clock()
            try:
                await self.session()
            except Exception as exc:                       # noqa: BLE001 — any drop is a reconnect, never a crash
                self.stats["errors"] += 1
                self.stats["last_error"] = repr(exc)[:200]
                log.warning("quote feed: connection ended: %r", exc)
            with self._lock:                               # nothing from a dead connection is a quote
                self._quotes.clear()
                self._hist.clear()
                self._alive_at = 0.0
            if self._stop:
                break
            if self.clock() - t0 > 60:
                backoff = 1.0
            await self.sleep(backoff + random.random())
            backoff = min(self.max_backoff, backoff * 2)


class LiveQuotes:
    """`QuoteFeed` behind the check described in the module docstring: its
    quotes are handed out only while the stream agrees with the public copy."""

    def __init__(self, feed: QuoteFeed, public: Callable[[str], dict], clock: Callable[[], float] = time.time,
                 cover_s: float = COVER_S, every_s: float = 60.0, need: int = 2, max_bad: int = 2) -> None:
        self.feed, self.public, self.clock = feed, public, clock
        self.cover_s, self.every_s, self.need, self.max_bad = cover_s, every_s, need, max_bad
        self.ok = self.bad = self.bad_run = 0
        self.last: Optional[dict] = None
        self.last_bad: Optional[dict] = None
        self._next = 0.0
        self._turn = 0

    @property
    def trusted(self) -> bool:
        return self.ok >= self.need and self.bad_run < self.max_bad

    def watch(self, slugs: Iterable[str]) -> None:
        self.feed.watch(slugs)

    def top(self, slug: str) -> Optional[dict]:
        return self.feed.quote(slug) if self.trusted else None

    def check(self, now: Optional[float] = None) -> Optional[dict]:
        """One comparison against the public copy, when one is due: every
        call until the stream is trusted, then every `every_s`. Returns the
        comparison made, or None. At most one public read."""
        now = self.clock() if now is None else now
        if now < self._next:
            return None
        ready = self.feed.covered(self.cover_s)
        if not ready:
            return None
        # trusted: the book that has gone longest without an update; not yet: a different market each time
        self._turn += 1
        _, slug = ready[0] if self.trusted else ready[self._turn % len(ready)]
        try:
            pub = self.public(slug)
        except Exception as exc:                           # noqa: BLE001 — no comparison made, nothing changes
            log.warning("quote check: public read failed for %s: %r", slug, exc)
            return None
        bid, ask = pub.get("bid"), pub.get("ask")
        agree = self.feed.had(slug, bid, ask, self.cover_s)
        if agree is None:
            return None
        live = self.feed.quote(slug) or {}
        was = self.trusted
        if agree:
            self.ok, self.bad_run = self.ok + 1, 0
        else:
            self.bad, self.bad_run = self.bad + 1, self.bad_run + 1
        self._next = now + (self.every_s if self.trusted else 0.0)
        self.last = {"t": now, "slug": slug, "agree": agree, "public": [bid, ask],
                     "live": [live.get("first_bid"), live.get("first_ask")], "book_age_s": live.get("age_s"),
                     "trusted": self.trusted, "changed": was != self.trusted}
        if not agree:
            self.last_bad = self.last
            if self.bad_run >= self.max_bad:
                self.feed.restart()
        return self.last

    def status(self) -> dict:
        s = self.feed.status()
        why = ("in use" if self.trusted and s["connected"] else
               "connected and checked, reconnecting" if self.trusted else
               "no key" if not self.feed.has_credentials else
               f"not connected ({s.get('last_error')})" if not s["connected"] else
               f"disagrees with the public copy ({self.bad_run} checks in a row)" if self.bad_run >= self.max_bad else
               f"connected, being checked against the public copy ({self.ok} of {self.need} agreements)")
        return {"live_stream": why, "trusted": self.trusted, "checks_agree": self.ok, "checks_disagree": self.bad,
                "last_check": self.last, "last_disagreement": self.last_bad, **s}


def probe(key_id: str, secret_key: str, slugs: list[str], wait_s: float = 8.0) -> dict:
    """Connect, subscribe to `slugs`, wait up to `wait_s` for a book: for a
    preflight. Returns the feed's status with the first quotes it got."""
    feed = QuoteFeed(key_id, secret_key)
    if not feed.has_credentials or not slugs:
        return {"connected": False, "why": "no key" if not feed.has_credentials else "no market to ask for"}
    feed.watch(slugs)
    end = time.time() + wait_s
    got: dict[str, dict] = {}
    while time.time() < end and len(got) < len(slugs):
        time.sleep(0.25)
        for s in slugs:
            q = feed.quote(s)
            if q is not None:
                got[s] = q
        if got and time.time() > end - wait_s + 3.0:       # a book arrived: three seconds is long enough for the rest
            break
    out = {**feed.status(), "books": {s: {k: q.get(k) for k in ("bid", "ask", "first_bid", "first_ask", "levels",
                                                                 "state")} for s, q in got.items()},
           "sample": feed.samples[0][:300] if feed.samples else None}
    feed.stop()
    return out
