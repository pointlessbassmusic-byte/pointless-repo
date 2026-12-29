"""Polymarket US 5- and 15-minute crypto Up/Down, ON PAPER: the host of Mandel's
T-1068 (5 minutes) and T-1069 (15 minutes).

Every rule is in `updown_core.py`, an exact copy of Mandel's registered file (a
test pins its sha256). This module only feeds it and writes down what it
returns: live books and trades from the venue's authenticated markets
websocket, the settlement index from the public gateway, and, for 15-minute
orders, Kalshi's best bid at the same moment. There is no order route here and
no import of one: every request is a GET and the socket sends only `subscribe`.

What the host decides, because the core leaves it to the host:

- **One connection carries both the books and the trades** of a market, so
  "the record is complete" is a statement about one socket. An order is covered
  only if that socket had both subscriptions `SUB_LAG_S` before the order, had
  sent the market's book, reported no error for it, and stayed up to the
  cancel. Anything else is `no_tape`, with the reason counted.
- **The venue's own share counter checks the record**: if it rose during the
  rest while not one print arrived, the trades are missing and the order is
  `no_tape`.
- **Prints with no taker side** (the venue leaves it blank on some trades) are
  never guessed: the fill is worked out twice, once with them against us and
  once without. The same answer both times stands; otherwise `no_tape`.
- **A quote stands while its connection is alive**, for the mark 60 s after a
  fill. For placing an order the core's own 2 s limit on the last book message
  applies.
- **The index value of a boundary T is the one-second candle stamped T-1.** Each
  order's boundaries are checked later against the venue's published settlement
  values; an order whose run was wrong is dropped and counted.

Reads of the public gateway are at most one a second, and a 429 ends them until
the next five-minute mark. Results stay unread: `status` prints what the core's
`verdict` returns (counts only until the registered number of fills) and never
an interim mark or profit.
"""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import random
import signal
import sqlite3
import threading
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Awaitable, Callable, Iterable, Optional

from sportsbot.signals import updown_combo as combo
from sportsbot.signals import updown_core as core

log = logging.getLogger(__name__)

DEFAULT_DB = "data/updown_paper.sqlite"
GATEWAY = "https://gateway.polymarket.us"
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
KALSHI_SERIES = {"btc": "KXBTC15M", "eth": "KXETH15M", "sol": "KXSOL15M"}
GRID = 300                    # every boundary of both lengths is on the 5-minute grid
LEAD_S = 60                   # subscribe this long before a window opens
SUB_LAG_S = 5.0               # coverage starts this long after the subscribe (the tape's rule)
RESUB_S = 10.0                # no book this long after a subscribe: ask again (then after 20 s, 40 s, ...)
MAX_SUBS = 10                 # the venue refuses the eleventh subscription of a connection (seen 2026-12-26)
GRACE_S = 3.0                 # wait this long after the cancel for late trade messages
MARK_WAIT_S = 20.0            # the connection must prove itself alive this soon after the mark's moment
SETTLE_WAIT_S = 90            # first look for a published settlement this long after a window ends
SETTLE_RETRY_S = 120
SETTLE_TRIES = 15
LOOKBACK = 15                 # boundaries (75 minutes) kept filled, enough for a run of three on 15 minutes
ALIVE_S, PING_S, PONG_S = 45.0, 15.0, 10.0
SESSION_MAX_S = 3 * 3600      # a fresh connection now and then sheds finished markets
KEEP_S = 400.0                # how much of each market's books and prints is kept in memory
MAX_KEPT_PRINTS = 3000
BOOK, TRADE = "MARKET_DATA", "TRADE"

SCHEMA = """
CREATE TABLE IF NOT EXISTS idx (coin TEXT, t INTEGER, value REAL, ticks INTEGER, read_at REAL,
    official REAL, PRIMARY KEY (coin, t));
CREATE TABLE IF NOT EXISTS windows (coin TEXT, minutes INTEGER, start INTEGER, action TEXT, why TEXT,
    run INTEGER, gap INTEGER, at REAL, PRIMARY KEY (coin, minutes, start));
CREATE TABLE IF NOT EXISTS orders (slug TEXT PRIMARY KEY, coin TEXT, minutes INTEGER, start INTEGER,
    state TEXT, body TEXT, prints TEXT);
CREATE TABLE IF NOT EXISTS settle (slug TEXT PRIMARY KEY, coin TEXT, minutes INTEGER, start INTEGER,
    tries INTEGER DEFAULT 0, next_at REAL, done INTEGER DEFAULT 0, up INTEGER);
CREATE TABLE IF NOT EXISTS notes (id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL, kind TEXT, text TEXT);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
"""
# an order's states: resting -> unfilled | no_tape | filled; filled -> graded | bad_run | unsettled
# a trade with no taker side that decides a fill (amendment of 2026-12-26, before any mark was seen): both answers are
# kept, `a` = blank trades can fill us, `b` = they cannot. resting -> two_ways -> two_ways_graded | bad_run | unsettled
FINAL = ("graded", "two_ways_graded", "bad_run", "unsettled")
BLANK = "taker side missing on a trade that decides it"
COUNT_FROM = 1798263957              # 2026-12-26T05:45:57Z: the first start with a working subscription; older orders judge nothing
VOID_LOST, VOID_BLANK = 0.10, 0.35   # an arm is void over these shares of its orders


# --------------------------------------------------------------------- store
class Store:
    def __init__(self, path: str = DEFAULT_DB) -> None:
        if path != ":memory:":
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.path = path
        self.conn = sqlite3.connect(path, timeout=30)
        self.conn.row_factory = sqlite3.Row
        if path != ":memory:":
            self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def run(self, sql: str, *args: Any) -> None:
        self.conn.execute(sql, args)
        self.conn.commit()

    def all(self, sql: str, *args: Any) -> list[sqlite3.Row]:
        return self.conn.execute(sql, args).fetchall()

    def note(self, at: float, kind: str, text: Any) -> None:
        self.run("INSERT INTO notes (at, kind, text) VALUES (?, ?, ?)", at, kind, str(text)[:1500])

    def set_kv(self, k: str, v: Any) -> None:
        self.run("INSERT INTO kv VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", k, json.dumps(v, default=str))

    def get_kv(self, k: str) -> Any:
        r = self.conn.execute("SELECT v FROM kv WHERE k = ?", (k,)).fetchone()
        return None if r is None else json.loads(r["v"])

    # the index -------------------------------------------------------------
    def put_value(self, coin: str, t: int, value: float, ticks: Optional[int], read_at: float) -> None:
        self.run("INSERT INTO idx (coin, t, value, ticks, read_at) VALUES (?, ?, ?, ?, ?) "
                 "ON CONFLICT(coin, t) DO UPDATE SET value = excluded.value, ticks = excluded.ticks, "
                 "read_at = excluded.read_at WHERE idx.value IS NULL", coin, t, value, ticks, read_at)

    def put_official(self, coin: str, t: int, value: float) -> None:
        self.run("INSERT INTO idx (coin, t, official) VALUES (?, ?, ?) "
                 "ON CONFLICT(coin, t) DO UPDATE SET official = excluded.official", coin, t, value)

    def values(self, coin: str, start: int, official: bool = False) -> dict[int, float]:
        col = "official" if official else "value"
        return {r["t"]: r[col] for r in self.all(
            f"SELECT t, {col} FROM idx WHERE coin = ? AND t <= ? AND t > ? AND {col} IS NOT NULL",
            coin, start, start - 48 * 3600)}

    # orders ----------------------------------------------------------------
    def orders(self, *states: str) -> list[dict]:
        sql = "SELECT * FROM orders" + (f" WHERE state IN ({','.join('?' * len(states))})" if states else "")
        return [{**json.loads(r["body"]), "state": r["state"]} for r in self.all(sql + " ORDER BY start, slug", *states)]

    def order(self, slug: str) -> dict:
        r = self.all("SELECT * FROM orders WHERE slug = ?", slug)[0]
        return {**json.loads(r["body"]), "state": r["state"]}

    def unchecked(self) -> list[dict]:
        """Orders that are over but whose run has not been checked yet."""
        return [{**json.loads(r["body"]), "state": r["state"]} for r in self.all(
            "SELECT * FROM orders WHERE state IN ('filled', 'two_ways', 'unfilled', 'no_tape') "
            "AND json_extract(body, '$.checked') IS NULL ORDER BY start, slug")]

    def put_order(self, o: dict, state: str, prints: Optional[list] = None) -> None:
        body = json.dumps({k: v for k, v in o.items() if k != "state"})
        self.run("INSERT INTO orders (slug, coin, minutes, start, state, body, prints) VALUES (?, ?, ?, ?, ?, ?, ?) "
                 "ON CONFLICT(slug) DO UPDATE SET state = excluded.state, body = excluded.body, "
                 "prints = COALESCE(excluded.prints, orders.prints)", o["slug"], o["coin"], o["minutes"], o["start"],
                 state, body, None if prints is None else json.dumps(prints))

    def want_settlement(self, coin: str, minutes: int, start: int) -> None:
        self.run("INSERT OR IGNORE INTO settle (slug, coin, minutes, start, next_at) VALUES (?, ?, ?, ?, ?)",
                 core.slug(coin, minutes, start), coin, minutes, start, start + 60 * minutes + SETTLE_WAIT_S)


# -------------------------------------------------------------------- stream
class Session:
    """What one connection has told us. Dropped whole when it ends."""

    def __init__(self, n: int, at: float) -> None:
        self.n, self.started, self.alive_at = n, at, at
        self.subs: dict[str, float] = {}          # slug -> when the subscription that counts was sent
        self.asked: dict[str, float] = {}         # slug -> when it was last asked for
        self.tries: dict[str, int] = {}           # slug -> how often it was asked for
        self.rids: dict[str, tuple[list[str], str]] = {}      # request id -> (its slugs, kind)
        self.failed: dict[tuple[str, str], str] = {}    # (slug, kind) -> the venue's error for it
        self.stands: set[tuple[str, str]] = set()       # (slug, kind) asked for, and not refused so far
        self.again: dict[str, set[str]] = {}      # request id -> its slugs whose earlier request still stood
        self.sure: set[tuple[str, str]] = set()   # (slug, kind) the venue has said it already has
        self.owner: dict[str, Any] = {}           # slug -> the request id its trades arrive under
        self.books: dict[str, list[dict]] = {}
        self.prints: dict[str, list[tuple]] = {}  # (time, Up price, shares, "up" | "down" | None)


class Stream:
    """One authenticated connection with the book and the trades of every
    watched market, on its own thread. Reads only."""

    def __init__(self, key_id: str, secret_key: str, connect: Optional[Callable[..., Any]] = None,
                 clock: Callable[[], float] = time.time,
                 sleep: Callable[[float], Awaitable[None]] = asyncio.sleep, poll_s: float = 0.25) -> None:
        self.key_id, self.secret_key = key_id, secret_key
        self._connect, self.clock, self.sleep, self.poll_s = connect, clock, sleep, poll_s
        self._lock = threading.Lock()
        self._want: set[str] = set()
        self._stop = self._restart = False
        self._thread: Optional[threading.Thread] = None
        self.s: Optional[Session] = None
        self.stats: Counter = Counter()
        self.last_error: Optional[str] = None
        self.samples: dict[str, list[str]] = {}
        self.first_book_s: list[float] = []       # subscribe -> first book, seconds
        self.print_lag_s: list[float] = []        # the venue's trade time -> arrival here

    # the caller's side -----------------------------------------------------
    def used(self) -> int:
        """Subscriptions this connection has asked for, of the MAX_SUBS it may have."""
        s = self.s
        return 0 if s is None else len(s.rids)

    def watch(self, slugs: Iterable[str]) -> None:
        with self._lock:
            self._want = set(slugs)

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._main, name="pmus-updown", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        self._stop = True

    def restart(self) -> None:
        self._restart = True

    def age(self) -> float:
        s = self.s
        return 0.0 if s is None else self.clock() - s.started

    def silent_s(self) -> float:
        """Seconds since the connection last carried anything."""
        s = self.s
        return float("inf") if s is None else self.clock() - s.alive_at

    def quote(self, slug: str) -> Optional[dict]:
        """The book as last sent, in the core's shape: sizes at the touch
        itself. None when the connection is down or the market is not open."""
        with self._lock:
            s = self.s
            if s is None or self.clock() - s.alive_at > ALIVE_S or not s.books.get(slug):
                return None
            b = s.books[slug][-1]
            return None if b["state"] not in (None, "MARKET_STATE_OPEN") else dict(b)

    def mid_at(self, slug: str, t: float) -> tuple[str, Optional[float]]:
        """("ok", mid) of the book that stood at `t`; ("wait", None) until the
        connection has shown life after `t`; ("none", None) when no live
        two-sided book can be vouched for."""
        with self._lock:
            s = self.s
            if s is None or s.started > t:
                return "none", None
            if s.alive_at < t:
                return "wait", None
            b = next((b for b in reversed(s.books.get(slug) or []) if b["at"] <= t), None)
        if b is None or b["bid"] is None or b["ask"] is None or b["ask"] <= b["bid"] \
                or b["state"] not in (None, "MARKET_STATE_OPEN"):
            return "none", None
        return "ok", (b["bid"] + b["ask"]) / 2.0

    def sizes(self, slug: str, start: float, until: float) -> list[list]:
        """The touch each second from `start` to `until`: [seconds from start, bid, its size, ask, its size]."""
        with self._lock:
            rows = [] if self.s is None else list(self.s.books.get(slug) or [])
        out, i, last = [], 0, None
        for k in range(int(until - start) + 1):
            while i < len(rows) and rows[i]["at"] <= start + k:
                last, i = rows[i], i + 1
            if last is not None:
                out.append([k, last["bid"], last["bid_qty"], last["ask"], last["ask_qty"]])
        return out

    def record(self, slug: str, placed: float, until: float) -> tuple[Optional[str], list[tuple]]:
        """(why the trade record is not complete, or None; the prints)."""
        with self._lock:
            s = self.s
            if s is None:
                return "connection down", []
            got = [p for p in s.prints.get(slug, []) if placed - 2 <= p[0] <= until]
            if s.started > placed:
                return "connection dropped during the rest", got
            if (slug, TRADE) in s.failed:
                return "subscription refused", got
            if slug not in s.subs or s.subs[slug] + SUB_LAG_S > placed:
                return "subscribed too late", got
            if s.alive_at < until:
                return "connection went quiet", got
            traded = [b["traded"] for b in s.books.get(slug, []) if b["traded"] is not None]
            at_place = [b["traded"] for b in s.books.get(slug, []) if b["traded"] is not None and b["at"] <= placed]
            in_rest = [b["traded"] for b in s.books.get(slug, []) if b["traded"] is not None and b["at"] <= until]
            if traded and at_place and in_rest and in_rest[-1] > at_place[-1] and not got:
                return "share counter rose but no trade arrived", got
            return None, got

    def status(self) -> dict:
        with self._lock:
            s = self.s
            return {"connected": s is not None and self.clock() - s.alive_at <= ALIVE_S,
                    "session_age_s": None if s is None else round(self.clock() - s.started),
                    "watched": len(self._want), "subscriptions_used": 0 if s is None else len(s.rids), "with_book": 0 if s is None else sum(1 for w in self._want if s.books.get(w)),
                    **dict(self.stats), "last_error": self.last_error,
                    "first_book_s": _spread(self.first_book_s), "print_lag_s": _spread(self.print_lag_s)}

    # the connection --------------------------------------------------------
    def _main(self) -> None:
        try:
            asyncio.run(self.run())
        except Exception:                                  # noqa: BLE001
            log.exception("updown stream stopped")

    def _open(self):
        from sportsbot.exchanges.polymarket_us import sign_headers
        from sportsbot.exchanges.polymarket_us_tape import WS_PATH, WS_URL
        headers = sign_headers(self.key_id, self.secret_key, "GET", WS_PATH)
        if self._connect is not None:
            return self._connect(WS_URL, headers)
        import websockets
        return websockets.connect(WS_URL, additional_headers=headers, ping_interval=20, max_size=2 ** 22)

    def _sample(self, kind: str, raw: Any, n: int = 3) -> None:
        kept = self.samples.setdefault(kind, [])
        if len(kept) < n:
            kept.append(str(raw)[:700])

    def on_message(self, raw: Any) -> None:
        from sportsbot.exchanges.polymarket_us import _px
        from sportsbot.exchanges.polymarket_us_quotes import _levels
        from sportsbot.exchanges.polymarket_us_tape import _get, parse_trade
        s, now = self.s, self.clock()
        if s is None:
            return
        with self._lock:
            s.alive_at = now
        self.stats["messages"] += 1
        try:
            msg = json.loads(raw)
        except (TypeError, ValueError):
            return
        if not isinstance(msg, dict):
            return
        rid = _get(msg, "requestId", "request_id")
        if msg.get("error"):
            self.stats["errors"] += 1
            self.last_error = str(msg["error"])[:200]
            self._sample("error", raw, 10)
            slugs, kind = s.rids.get(str(rid), ([], ""))
            # a market sends no book until its window opens, so it is asked for twice; "slug already
            # subscribed" then says the first request stands (seen 2026-12-26), it refuses nothing
            had = s.again.get(str(rid), set()) if "already subscribed" in self.last_error else set()
            self.stats["already_subscribed"] += bool(had)
            with self._lock:
                for slug in slugs:
                    if slug in had:
                        s.sure.add((slug, kind))
                    else:
                        s.failed[(slug, kind)] = self.last_error
                        s.stands.discard((slug, kind))
            return
        md = _get(msg, "marketData", "market_data")
        if isinstance(md, dict):
            slug = str(_get(md, "marketSlug", "market_slug") or "")
            bids, asks = _get(md, "bids"), _get(md, "offers", "asks")
            if slug not in s.asked or not isinstance(bids, list) or not isinstance(asks, list):
                return
            b, a = _levels(bids, True), _levels(asks, False)
            st = _get(md, "stats")
            row = {"at": now, "bid": b[0][0] if b else None, "bid_qty": b[0][1] if b else 0.0,
                   "ask": a[0][0] if a else None, "ask_qty": a[0][1] if a else 0.0, "state": _get(md, "state"),
                   "traded": _px(_get(st, "sharesTraded", "shares_traded")) if isinstance(st, dict) else None}
            self.stats["books"] += 1
            self._sample("book", raw)
            with self._lock:
                rows = s.books.setdefault(slug, [])
                if not rows:
                    self.first_book_s = (self.first_book_s + [now - s.asked[slug]])[-500:]
                    s.failed.pop((slug, BOOK), None)   # it answers after all; its trades are another matter
                rows.append(row)
                while len(rows) > 1 and rows[1]["at"] < now - KEEP_S:
                    rows.pop(0)
            return
        got = parse_trade(msg)
        if got is None:
            if isinstance(msg.get("trade"), dict):
                self.stats["trades_unread"] += 1
                self._sample("trade_unread", raw)
            return
        slug, p = got
        if slug not in s.asked:
            return
        self.stats["prints"] += 1
        self._sample("trade", raw)
        taker = _get(msg["trade"], "taker") or {}          # does the plain side agree with the intent, where both are there?
        self.stats[f"side_{_get(taker, 'side')}_{p.taker_side or 'blank'}"] += 1
        if p.taker_side is None:
            self.stats["prints_no_side"] += 1
            self._sample("trade_no_side", raw)
        t = p.ts.timestamp()
        with self._lock:
            # asked for twice, a market's trades could arrive twice: only one request's are kept
            if s.owner.setdefault(slug, rid) != rid:
                self.stats["prints_second_request"] += 1
                return
            self.print_lag_s = (self.print_lag_s + [now - t])[-500:]
            rows = s.prints.setdefault(slug, [])
            rows.append((t, p.price_yes, p.size, {"yes": "up", "no": "down"}.get(p.taker_side or "")))
            if rows[0][0] < now - 2 * KEEP_S:
                s.prints[slug] = [r for r in rows if r[0] >= now - KEEP_S]

    async def _subscribe(self, ws, s: Session) -> None:
        """One request for the books and one for the trades of every market
        that needs asking: a connection may hold only MAX_SUBS of them."""
        now = self.clock()
        with self._lock:
            want = sorted(self._want)
        due = [x for x in want if (not s.books.get(x) or (x, TRADE) in s.failed)
               and (x not in s.asked or now - s.asked[x] >= RESUB_S * 2 ** (s.tries[x] - 1))]
        for kind, slugs in ((BOOK, [x for x in due if not s.books.get(x) and (x, BOOK) not in s.sure]),
                            (TRADE, [x for x in due if (x, TRADE) not in s.sure])):
            if not slugs:
                continue
            if len(s.rids) >= MAX_SUBS:
                self.stats["not_asked_at_the_limit"] += 1
                continue
            rid = f"u{s.n}-{len(s.rids)}"
            with self._lock:
                s.rids[rid] = (slugs, kind)
                s.again[rid] = {x for x in slugs if (x, kind) in s.stands}
                for x in slugs:
                    s.failed.pop((x, kind), None)
                    s.stands.add((x, kind))
                    if kind == TRADE:                      # coverage counts from the last trade request
                        s.subs[x] = now
            self.stats["subscribes"] += 1
            await ws.send(json.dumps({"subscribe": {"requestId": rid, "subscriptionType": f"SUBSCRIPTION_TYPE_{kind}",
                                                    "marketSlugs": slugs}}))
        for x in due:
            self.stats["markets_asked_again"] += x in s.asked
            s.asked[x], s.tries[x] = now, s.tries.get(x, 0) + 1

    async def session(self, n: int) -> None:
        async with self._open() as ws:
            self.stats["connects"] += 1
            s = Session(n, self.clock())
            with self._lock:
                self.s = s
            self._restart = False
            while not self._stop:
                if self._restart:
                    raise ConnectionResetError("planned: shedding finished markets")
                await self._subscribe(ws, s)
                try:
                    raw = await asyncio.wait_for(ws.recv(), timeout=self.poll_s)
                except asyncio.TimeoutError:
                    if self.clock() - s.alive_at >= PING_S:
                        await asyncio.wait_for(await ws.ping(), timeout=PONG_S)
                        with self._lock:
                            s.alive_at = self.clock()
                    continue
                self.on_message(raw)

    async def run(self) -> None:
        backoff, n = 1.0, 0
        while not self._stop:
            t0, n, planned = self.clock(), n + 1, False
            try:
                await self.session(n)
            except Exception as exc:                       # noqa: BLE001 — any drop is a reconnect
                planned = self._restart
                if not planned:
                    self.stats["drops"] += 1
                    self.last_error = repr(exc)[:200]
                    log.warning("updown stream: connection ended: %r", exc)
            with self._lock:
                self.s = None                              # nothing from a dead connection is kept
            if self._stop:
                break
            if planned or self.clock() - t0 > 60:
                backoff = 1.0
            await self.sleep(backoff + random.random())
            backoff = min(60.0, backoff * 2)


def _spread(v: list[float]) -> Optional[dict]:
    if not v:
        return None
    x = sorted(v)
    return {"n": len(x), "median": round(x[len(x) // 2], 2), "p95": round(x[int(len(x) * 0.95)], 2), "max": round(x[-1], 2)}


# ------------------------------------------------------------- public reads
class Gateway:
    """The public gateway: one GET a second at most, one try each, and a 429
    ends the reads until the next five-minute mark."""

    def __init__(self, http=None, clock: Callable[[], float] = time.time) -> None:
        import httpx
        self.http = http or httpx.Client(timeout=4.0)
        self.clock = clock
        self.last = 0.0
        self.closed_until = 0.0
        self.stats: Counter = Counter()

    def ready(self) -> bool:
        now = self.clock()
        return now >= self.closed_until and now - self.last >= 0.95

    def _get(self, path: str, params: Any = None) -> Optional[dict]:
        self.last = self.clock()
        self.stats["reads"] += 1
        try:
            r = self.http.get(GATEWAY + path, params=params)
            if r.status_code == 429:
                self.stats["refused_429"] += 1
                self.closed_until = (int(self.clock()) // GRID + 1) * GRID
                return None
            if r.status_code != 200:
                self.stats[f"http_{r.status_code}"] += 1
                return None
            return r.json()
        except Exception as exc:                           # noqa: BLE001 — a failed read is tried on a later tick
            self.stats["failed"] += 1
            log.warning("updown gateway: %r", exc)
            return None

    def index(self, t: int) -> dict[str, tuple[float, int]]:
        """{coin: (value, ticks)} of the settlement index at boundary `t`:
        the one-second candle stamped t-1."""
        d = self._get("/v1/asset-prices/history", [("assets", f"crypto:{c}") for c in core.COINS] + [
            ("from", t - 2), ("to", t), ("bucket", "ASSET_PRICE_BUCKET_1S")])
        out: dict[str, tuple[float, int]] = {}
        for s in (d or {}).get("series") or []:
            coin = (s.get("asset") or {}).get("symbol")
            for c in s.get("candles") or []:
                if coin in core.COINS and c.get("timestamp") == t - 1:
                    out[coin] = (float(c["close"]), int(c.get("tickCount") or 0))
        return out

    def settlement(self, slug: str) -> Optional[dict]:
        """{"open", "close", "up"} as published, or None when not out yet."""
        m = (self._get(f"/v1/market/slug/{slug}") or {}).get("market") or {}
        t = m.get("assetPriceTerms") or {}
        try:
            a, b = float(t["priceToBeat"]["value"]), float(t["settlementPrice"]["value"])
            prices = m.get("outcomePrices")
            prices = [float(x) for x in (json.loads(prices) if isinstance(prices, str) else prices)]
        except (KeyError, TypeError, ValueError):
            return None
        if m.get("slug") != slug or sorted(prices) != [0.0, 1.0]:
            return None
        return {"open": a, "close": b, "up": prices[0] == 1.0}


def kalshi_ticker(coin: str, close_ts: int) -> str:
    from sportsbot.sleeves.crypto15 import ticker_for
    return ticker_for(KALSHI_SERIES[coin], close_ts)


def kalshi_bids(coin: str, close_ts: int, http=None) -> dict:
    """Kalshi's best bids for the same window, one public read."""
    import httpx
    r = (http or httpx).get(f"{KALSHI}/markets/{kalshi_ticker(coin, close_ts)}/orderbook", params={"depth": 1}, timeout=4.0)
    r.raise_for_status()
    d = r.json()
    ob = d.get("orderbook_fp") or d.get("orderbook") or {}
    best = {}
    for ours, theirs in (("up", "yes_dollars"), ("down", "no_dollars")):
        lv = [(float(p), float(q)) for p, q in ob.get(theirs) or []]
        best[ours] = max(lv) if lv else None
    return best


# --------------------------------------------------------------------- fills
def both_ways(order: dict, prints: list[tuple]) -> tuple[tuple, tuple]:
    """(state, filled at) when a trade with no taker side can fill us, and when it cannot."""
    other = "down" if order["side"] == "up" else "up"
    return (core.fill_time(order, [(t, p, q, k or other) for t, p, q, k in prints], True),
            core.fill_time(order, [(t, p, q, k or order["side"]) for t, p, q, k in prints], True))


def resolve(order: dict, why: Optional[str], prints: list[tuple]) -> tuple[str, Optional[float], Optional[str]]:
    """The core's `fill_time`, with the prints whose taker side the venue left
    blank tried both ways. (state, filled at, why there is no answer)."""
    if why:
        return (*core.fill_time(order, [], False), why)
    a, b = both_ways(order, prints)
    if a[0] != b[0] or (a[1] is not None and abs(a[1] - b[1]) > 1.0):
        return "no_tape", None, BLANK
    return (*b, None)


# ---------------------------------------------------------------------- host
class Host:
    def __init__(self, store: Store, stream: Stream, gateway: Gateway, clock: Callable[[], float] = time.time,
                 kalshi: Callable[[str, int], dict] = kalshi_bids, pool: Any = None) -> None:
        self.store, self.stream, self.gw, self.clock, self.kalshi = store, stream, gateway, clock, kalshi
        self.pool = pool or ThreadPoolExecutor(max_workers=3, thread_name_prefix="kalshi")
        self.boot = clock()
        self.waiting: dict[tuple[str, int, int], dict] = {}
        self.looks: list[tuple[str, Any]] = []
        self.saved_at = 0.0
        for o in store.orders("resting"):                  # its trade record died with the last process
            store.put_order({**o, "why": "restarted during the rest"}, "no_tape")
        for o in store.orders("filled"):
            if "mid" not in o:
                store.put_order({**o, "mid": None}, "filled")
        for o in store.orders("two_ways"):
            for r in o["ways"].values():
                r.setdefault("mid", None)
            store.put_order(o, "two_ways")

    # one tick --------------------------------------------------------------
    def step(self) -> None:
        now = self.clock()
        self.watch(now)
        self.open_windows(now)
        if self.gw.ready():
            self.read(now)
        self.decide_all()
        self.finish(self.clock())
        self.note_kalshi()
        self.grade()
        if now - self.saved_at >= 30:
            self.save(now)

    def watch(self, now: float) -> None:
        """Every market whose window is about to open or still has an order or
        a mark to come; a new connection in a gap when none is."""
        want = {core.slug(c, m, s) for m, r in core.RULES.items() for c in core.COINS
                for s in {int(now) // (60 * m) * 60 * m, (int(now) // (60 * m) + 1) * 60 * m}
                if s - LEAD_S <= now < s + r["cancel"] + core.MARK_S + 10}
        self.stream.watch(want)
        # two subscriptions a boundary, and room for three more tries of both
        if not want and (self.stream.age() > SESSION_MAX_S or self.stream.used() > 2):
            self.stream.restart()

    def open_windows(self, now: float) -> None:
        for m, r in core.RULES.items():
            s = int(now) // (60 * m) * 60 * m
            if s < self.boot or now > s + r["latest"] + 5:
                continue
            for c in core.COINS:
                if (c, m, s) not in self.waiting and not self.store.all(
                        "SELECT 1 FROM windows WHERE coin = ? AND minutes = ? AND start = ?", c, m, s):
                    self.waiting[(c, m, s)] = {}

    # reads -----------------------------------------------------------------
    def read(self, now: float) -> None:
        """One gateway read at most, the most urgent first: the value of the
        boundary that just passed, then older gaps, then settlements."""
        t = int(now) // GRID * GRID
        if now >= t + 0.5 and self.fill_index(t, now):
            return
        if self.waiting and any(self.store.values(c, s).get(s) is not None for c, _, s in self.waiting):
            return                                         # a slow answer must not hold up a decision
        for k in range(1, LOOKBACK + 1):
            if self.fill_index(t - k * GRID, now):
                return
        for r in self.store.all("SELECT * FROM settle WHERE done = 0 AND next_at <= ? ORDER BY next_at LIMIT 1", now):
            self.read_settlement(r, now)

    def fill_index(self, t: int, now: float) -> bool:
        """Read boundary `t` if a coin lacks it. True when a read was spent."""
        have = {r["coin"] for r in self.store.all("SELECT coin FROM idx WHERE t = ? AND value IS NOT NULL", t)}
        tries = self.store.get_kv("tries") or {}
        late = now - t > core.RULES[15]["latest"]          # no decision can use it in time any more
        if have >= set(core.COINS) or (late and tries.get(str(t), 0) >= 3):
            return False                                   # an old gap the venue does not fill is left alone
        if late:
            self.store.set_kv("tries", {k: v for k, v in {**tries, str(t): tries.get(str(t), 0) + 1}.items()
                                        if int(k) > now - 2 * LOOKBACK * GRID})
        for coin, (v, ticks) in self.gw.index(t).items():
            if coin not in have and (ticks > 0 or now - t > 5):       # a gap-filled candle only once it stays one
                self.store.put_value(coin, t, v, ticks, self.clock())
        return True

    def read_settlement(self, r: sqlite3.Row, now: float) -> None:
        got = self.gw.settlement(r["slug"])
        if got is None:
            if self.gw.closed_until > now:
                return                                     # refused: not an answer about this market
            n = r["tries"] + 1
            self.store.run("UPDATE settle SET tries = ?, next_at = ?, done = ? WHERE slug = ?",
                           n, now + SETTLE_RETRY_S, -1 if n >= SETTLE_TRIES else 0, r["slug"])
            return
        self.store.put_official(r["coin"], r["start"], got["open"])
        self.store.put_official(r["coin"], r["start"] + 60 * r["minutes"], got["close"])
        self.store.run("UPDATE settle SET done = 1, up = ? WHERE slug = ?", int(got["up"]), r["slug"])

    # decisions -------------------------------------------------------------
    def decide_all(self) -> None:
        for (c, m, s), seen in list(self.waiting.items()):
            now = self.clock()
            values = self.store.values(c, s)
            d = core.decide(c, m, s, now, values, self.stream.quote(core.slug(c, m, s)))
            if d["action"] == "wait":
                seen[d["why"]] = seen.get(d["why"], 0) + 1
                continue
            del self.waiting[(c, m, s)]
            run = int(d.get("run") or 0)
            gap = d["action"] == "skip" and values.get(s) is not None and values.get(s - (run + 1) * 60 * m) is None
            why = d.get("why")
            if why == "no usable book in time" and seen:
                why += ": " + max(seen, key=seen.get)
            self.store.run("INSERT OR IGNORE INTO windows VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                           c, m, s, d["action"], why, run, int(gap), now)
            if d["action"] == "order":
                if m == 5:                                 # only kept with the order: `updown_combo` counts by it later
                    d.update(combo.tag(values, s))
                self.store.put_order(d, "resting")
                self.store.want_settlement(c, m, s)
                for k in range(1, core.MIN_RUN + 1):       # the boundaries that made the run of three
                    if self.store.values(c, s, official=True).get(s - k * 60 * m) is None:
                        self.store.want_settlement(c, 5, s - k * 60 * m - GRID)
                if m == 15:
                    self.looks.append((d["slug"], self.pool.submit(self.kalshi, c, s + 900)))

    def note_kalshi(self) -> None:
        for slug, f in [x for x in self.looks if x[1].done()]:
            self.looks.remove((slug, f))
            o = self.store.order(slug)
            try:
                bid = f.result()[o["side"]]
                o.update(kalshi=bid, route=core.route(bid, (o["price"], o["queue"])))
            except Exception as exc:                       # noqa: BLE001 — a failed look is no answer, not "no bid"
                o.update(kalshi_error=repr(exc)[:120])
            self.store.put_order(o, o["state"])

    # the end of an order ---------------------------------------------------
    def finish(self, now: float) -> None:
        for o in self.store.orders("resting"):
            if now < o["cancel_at"] + GRACE_S:
                continue
            why, prints = self.stream.record(o["slug"], o["placed"], o["cancel_at"])
            if why == "connection went quiet" and now < o["cancel_at"] + MARK_WAIT_S:
                continue
            state, at, why = resolve(o, why, prints)
            o.update({k: v for k, v in (("filled_at", at), ("why", why)) if v is not None})
            if why == BLANK:
                state = "two_ways"
                o["ways"] = {n: {"at": x[1]} if x[0] == "filled" else {"at": None, "mid": None}
                             for n, x in zip("ab", both_ways(o, prints))}
            try:
                o["seen"] = self.seen(o)
            except Exception as exc:                       # noqa: BLE001 — kept for a later test, never in the way
                log.warning("sizes not kept for %s: %r", o["slug"], exc)
            self.store.put_order(o, state, [list(p) for p in prints[-MAX_KEPT_PRINTS:]])
        for o in self.store.orders("filled"):
            if "mid" in o or now < o["filled_at"] + core.MARK_S:
                continue
            state, mid = self.stream.mid_at(o["slug"], o["filled_at"] + core.MARK_S)
            if state != "wait" or now > o["filled_at"] + core.MARK_S + MARK_WAIT_S:
                self.store.put_order({**o, "mid": mid}, "filled")
        for o in self.store.orders("two_ways"):
            for r in o["ways"].values():
                if "mid" in r or now < r["at"] + core.MARK_S:
                    continue
                state, mid = self.stream.mid_at(o["slug"], r["at"] + core.MARK_S)
                if state != "wait" or now > r["at"] + core.MARK_S + MARK_WAIT_S:
                    r["mid"] = mid
                    self.store.put_order(o, "two_ways")

    def seen(self, o: dict) -> dict:
        """Data for a later test; it judges nothing here. The touch in Up terms from one second before the order to its
        end, and how far the run moved the index beside its usual 5-minute move over the 288 before the run."""
        v, first = self.store.values(o["coin"], o["start"]), o["start"] - o["run"] * 60 * o["minutes"]
        out: dict[str, Any] = {"touch_from_1_s_before": self.stream.sizes(o["slug"], o["placed"] - 1, o["cancel_at"]),
                               "run_move": math.log(v[o["start"]] / v[first]) if o["start"] in v and first in v else None}
        back = [v.get(first - k * GRID) for k in range(289)]
        out["usual_5m_move"] = None if None in back else math.sqrt(
            sum(math.log(a / b) ** 2 for a, b in zip(back, back[1:])) / 288)
        return out

    def grade(self) -> None:
        for o in self.store.unchecked():
            if (o["state"] == "filled" and "mid" not in o) or \
                    (o["state"] == "two_ways" and any("mid" not in r for r in o["ways"].values())):
                continue
            judged = o["state"] in ("filled", "two_ways")
            step, official = 60 * o["minutes"], self.store.values(o["coin"], o["start"], official=True)
            need = [o["start"] - k * step for k in range(core.MIN_RUN + 1)]
            slugs = [core.slug(o["coin"], 5, b - GRID) for b in need if b not in official] + [o["slug"]]
            rows = {r["slug"]: r for r in self.store.all(
                f"SELECT * FROM settle WHERE slug IN ({','.join('?' * len(slugs))})", *slugs)}
            if any(r["done"] == 0 for r in rows.values()):
                continue
            if any(b not in official for b in need) or rows[o["slug"]]["done"] != 1:
                self.store.put_order({**o, "checked": "unsettled"}, "unsettled" if judged else o["state"])
                continue
            n, way = core.run_before({b: official[b] for b in need}, o["minutes"], o["start"])
            right = n >= core.MIN_RUN and way == ("down" if o["side"] == "up" else "up")
            o["checked"] = "ok" if right else "bad_run"
            if o["state"] == "filled" and right:
                o["graded"] = core.grade(o, o["filled_at"], o["mid"], bool(rows[o["slug"]]["up"]))
                self.store.put_order(o, "graded")
            elif o["state"] == "two_ways" and right:
                up_won = bool(rows[o["slug"]]["up"])
                o["graded_ways"] = {n: None if r["at"] is None else core.grade(o, r["at"], r["mid"], up_won)
                                    for n, r in o["ways"].items()}
                self.store.put_order(o, "two_ways_graded")
            else:
                self.store.put_order(o, "bad_run" if judged else o["state"])

    # bookkeeping -----------------------------------------------------------
    def save(self, now: float) -> None:
        self.saved_at = now
        self.store.set_kv("running", {"at": now, "boot": self.boot, "stream": self.stream.status(),
                                      "gateway": dict(self.gw.stats), "samples": self.stream.samples})

    def run(self, seconds: float = 0.0) -> None:
        stop = {"now": False}
        signal.signal(signal.SIGTERM, lambda *_: stop.update(now=True))
        signal.signal(signal.SIGINT, lambda *_: stop.update(now=True))
        self.store.note(self.boot, "start", "paper only: no order route")
        log.warning("updown paper test starting: %s, 5 and 15 minutes, no orders are sent", ",".join(core.COINS))
        self.watch(self.clock())
        self.stream.start()
        noted = 0.0
        while not stop["now"] and (not seconds or self.clock() < self.boot + seconds):
            try:
                self.step()
            except Exception as exc:                       # noqa: BLE001
                log.exception("updown step failed")
                if self.clock() - noted > 60:
                    noted = self.clock()
                    self.store.note(noted, "error", repr(exc))
            now = self.clock()                             # ticks fall 0.6 s after each whole second
            time.sleep(max(0.05, (int(now - 0.6) + 1.6) - now))
        self.save(self.clock())
        self.stream.stop()


# -------------------------------------------------------------------- report
def progress(orders: list[dict], minutes: int, since: float, capped: bool = True) -> dict:
    """Fills under the reading with fewer, and the two void counts. No mark and no result, not even at the end: with the
    fills there it says so, and the one read is made on purpose, under both readings on the same orders."""
    mine = [o for o in orders if o["placed"] >= since]
    lost = Counter("blank" if o.get("why") == BLANK else "other" for o in mine if o["state"] == "no_tape")
    two = [o for o in mine if "ways" in o]
    fills = {n: sum(1 for o in mine if not (capped and o["over_cap"]) and (
        o["state"] == "graded" or (o["state"] == "two_ways_graded" and o["graded_ways"][n]))) for n in "ab"}
    n, need, few = len(mine), core.MIN_FILLS[minutes], min(fills.values())
    blank = len(two) + lost["blank"]
    state = "collecting" if few < need else "void" if lost["other"] > VOID_LOST * n or blank > VOID_BLANK * n else "ready for the one read"
    return {"state": state, "fills": few, "needed": need, "counted_since": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(since)),
            "orders": n, "fills_if_blank_trades_can_fill_us": fills["a"], "fills_if_they_cannot": fills["b"],
            "lost_orders": lost["other"], "lost_pct_void_over_10": round(100 * lost["other"] / n, 1) if n else None,
            "blank_side_orders": blank, "blank_side_pct_void_over_35": round(100 * blank / n, 1) if n else None,
            "blank_side_left_out_books_not_kept": lost["blank"]}


def combo_counts(orders: list[dict]) -> dict:
    """The counts of `updown_combo`, by the same rules but without the price cap."""
    mine = [o for o in orders if combo.ours(o)]
    return progress(mine, 5, combo.COUNT_FROM, capped=False)


def status(store: Store, now: Optional[float] = None, since: float = COUNT_FROM) -> dict:
    """Counts only. Never an interim mark or result: the test is read once,
    at the registered number of fills."""
    now = time.time() if now is None else now
    orders = store.orders()
    run = store.get_kv("running") or {}
    out: dict[str, Any] = {
        "what": "paper only, no order is ever sent",
        "last_tick": f"{now - run['at']:.0f} s ago" if run else "never run",
        "up_since": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(run["boot"])) if run else None,
        "errors": len(store.all("SELECT 1 FROM notes WHERE kind = 'error'"))}
    for m in core.RULES:
        mine = [o for o in orders if o["minutes"] == m]
        w = store.all("SELECT * FROM windows WHERE minutes = ?", m)
        waits = [o["placed"] - o["start"] for o in mine]
        out[f"{m}_minutes"] = {
            "verdict": progress(mine, m, since), "windows": len(w), "orders": len(mine),
            "by_state": dict(Counter(o["state"] for o in mine)),
            "over_cap": sum(1 for o in mine if o["over_cap"]),
            "no_tape_why": dict(Counter(o.get("why") for o in mine if o["state"] == "no_tape")),
            "no_mark_after_60_s": sum(1 for o in mine if o["state"] in ("filled", *FINAL) and o.get("mid", 0) is None),
            "run_check": dict(Counter(o.get("checked") or "waiting" for o in mine)),
            "skips": dict(Counter(r["why"] for r in w if r["action"] == "skip")),
            "skips_with_an_index_gap": sum(r["gap"] for r in w),
            "seconds_from_open_to_order": _spread(waits)}
        if m == 15:
            out["15_minutes"]["would_go_to"] = dict(Counter(
                o.get("route") or ("kalshi not read" if "kalshi_error" in o else "waiting") for o in mine))
    out["5_minute_streak_inside_a_15_minute_streak"] = combo_counts(orders)
    pairs = store.all("SELECT value, official FROM idx WHERE value IS NOT NULL AND official IS NOT NULL")
    out["index_vs_published"] = {"checked": len(pairs), "equal": sum(1 for r in pairs if abs(r["value"] - r["official"]) < 1e-9)}
    out["stream"], out["gateway"] = run.get("stream"), run.get("gateway")
    out["newest_errors"] = [r["text"][:200] for r in store.all("SELECT text FROM notes WHERE kind = 'error' ORDER BY id DESC LIMIT 3")]
    out["first_messages"] = run.get("samples")
    return out
