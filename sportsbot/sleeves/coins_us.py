"""The Kalshi coin bot's two rules on Polymarket US 15-minute Up/Down markets (sleeve `pmus15`).

Operator, 2026-12-26: "Go live with it on Polymarket with 1/2 bet sizes of current kalshi to start". Every
decision is `crypto15.Crypto15Sleeve`'s own code; this file is only the other venue under it, and the sizes.
docs/COINS_POLYMARKET_US_2026-12-26.md.

* Coins: BTC, ETH, SOL, BNB, ZEC, HYPE. Polymarket US lists no 15-minute NEAR market.
* Size: `size_x` (one half, the most the config may ask) of what the Kalshi bot would bet on the same coin and
  kind of bet at that moment, worked out from the Kalshi bot's own book, opened read-only. When that book cannot
  be read the size is half of the base size, never more. Since 2026-12-28 four coins bet twice as much on Kalshi
  (`coin_x`, the same list here), so half of that is what Kalshi bet on them until then.
* The run: the settlement index one second before each boundary (`updown_core`), the value both venues settle on.
  Every bet's published result is compared with it afterwards and a difference is counted.
* Books: the authenticated markets stream only. The public book is a copy up to 30 s old and is never used.
* Its own database and its own limits, the Kalshi bot's: $100 in all, $34 of it for everything but BTC/ETH/SOL streaks.

It bets beside the Kalshi bot, on the same windows: the two bets win and lose together.
"""
from __future__ import annotations

import logging
import re
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any, Optional

from sportsbot.core.types import Order, OrderStatus, OrderType, Side
from sportsbot.exchanges.polymarket_us import PolymarketUSClient, _px, sign_headers
from sportsbot.signals import updown_core as core
from sportsbot.sleeves.base import Guard, SleeveStore, _alert, clustered_mean
from sportsbot.sleeves.crypto15 import (CONF_BASE, CONF_STEPS, SMALL_MAX, STAKE_RANGE, WINDOW_S, Crypto15Sleeve, NotReady, _arm,
                                        confidence_size, markout)

log = logging.getLogger(__name__)

SERIES = ("KXBTC15M", "KXETH15M", "KXSOL15M", "KXZEC15M", "KXBNB15M", "KXHYPE15M")
SIZE_X_MAX, STOP_MAX, WIDE_STOP_MAX = 0.5, 150.0, 34.0      # the operator's, 2026-12-28 (doubled to $100 / $34, then $150)
FLOOR_USD_MAX = 5.57         # the least a coin over 60% won bets here, the same day; Kalshi's is twice it
SPREAD_MAX = 0.03            # streak bids only in a book this tight, the no-streak rule's own limit (PS-016, 2026-12-26)
FRESH_S = 5.0                # a book counts only while the connection carried something this recently ...
BOOK_S = 30.0                # ... and the book itself is no older than this (a quiet book does not move)
VALUE_S, RETRY_S = 115, 10.0 # the newest price value is asked for every second this far in; a missing one behind it, this often
LEAD_S = 60                  # subscribe this long before a window opens
QUIET_S = (780, 835)         # no order rests and no book is logged then: the connection may be renewed
BOUNDARIES = 5               # price values kept filled behind the window: a run of three needs four
SLUG = re.compile(r"^cpc[a-z]*-([a-z]+)-updown-15m-(\d{4}-\d\d-\d\d-\d{4})z$")
OWN_FILLS, OWN_WINDOWS, OWN_X = 40, 25, 0.5     # see `own_x`
FOUND = "position:"          # the order id of a lost order that is known only by the position it left


def coin_of(series: str) -> str:
    return series[2:-3].lower()                            # KXBTC15M -> btc


def slug_for(series: str, close_ts: int) -> str:
    return core.slug(coin_of(series), 15, close_ts - WINDOW_S)


def opens_at(slug: str) -> Optional[int]:
    """The unix time a coin market of this kind opens; None for every other market."""
    m = SLUG.match(slug)
    return None if not m else int(datetime.strptime(m.group(2), "%Y-%m-%d-%H%M").replace(tzinfo=timezone.utc).timestamp())


class OneTry(PolymarketUSClient):
    """The venue client with one attempt a read: the loop's next pass is the retry, never a sleep inside it."""

    def _get(self, path: str, params: Any = None, auth: bool = False) -> Any:
        from sportsbot.exchanges.polymarket_us import API, GATEWAY
        r = self.http.get(f"{API if auth else GATEWAY}{path}", params=params,
                          headers=sign_headers(self.key_id, self.secret_key, "GET", path) if auth else {})
        r.raise_for_status()
        return r.json()


class PMUSCoinVenue:
    """The calls `Crypto15Sleeve` makes, answered by Polymarket US. Prices are each side's own (YES = Up)."""

    def __init__(self, client=None, stream=None, gateway=None, clock=time.time) -> None:
        from sportsbot.signals.updown_paper import Gateway, Stream
        self.client = client or OneTry(timeout=5.0)
        self.client.idempotent = True                      # one order a market: the client id is unique
        self.clock = clock
        self.stream = stream or Stream(self.client.key_id, self.client.secret_key)
        self.gw = gateway or Gateway()
        self.values: dict[str, dict[int, float]] = {}      # coin -> {boundary: settlement index}
        self.checked = self.wrong = 0
        self.sent = lambda client_id: None                 # the sleeve's own row of an order
        self._started = False
        self._asked: dict[int, float] = {}                 # boundary -> when it was last read

    # ------------------------------------------------------------ each pass
    def tick(self, series, now: float, busy: bool = False) -> None:
        """Watch the current and the next window, and read at most one price value."""
        w = int(now // WINDOW_S) * WINDOW_S
        into = now - w
        self.stream.watch({slug_for(s, w + WINDOW_S) for s in series}
                          | ({slug_for(s, w + 2 * WINDOW_S) for s in series} if into >= WINDOW_S - LEAD_S else set()))
        if not self._started:
            self._started = True
            self.stream.start()
        elif QUIET_S[0] <= into <= QUIET_S[1] and not busy and self.stream.used() > 2:
            self.stream.restart()                          # a connection holds ten subscriptions
        coins = {coin_of(s) for s in series}
        if into >= 0.5 and self.gw.ready():
            gaps = [t for t in (w - k * WINDOW_S for k in range(BOUNDARIES))
                    if any(t not in self.values.get(c, {}) for c in coins)
                    and now - self._asked.get(t, 0.0) >= (1.0 if t == w and into < VALUE_S else RETRY_S)]
            if gaps:                                       # one never read goes first; a missing one never takes every read,
                t = min(gaps, key=lambda t: (self._asked.get(t, 0.0) > 0, -t))        # so results keep being read too
                self._asked[t] = now
                self._read(t, sorted(coins), now)
        self._asked = {t: at for t, at in self._asked.items() if t > w - 40 * WINDOW_S}
        for c in self.values:
            self.values[c] = {t: v for t, v in self.values[c].items() if t > w - 40 * WINDOW_S}

    def _read(self, t: int, coins: list[str], now: float) -> None:
        """The settlement index at boundary `t`: the one-second candle stamped t-1, for every coin in one read."""
        d = self.gw._get("/v1/asset-prices/history", [("assets", f"crypto:{c}") for c in coins] + [
            ("from", t - 2), ("to", t), ("bucket", "ASSET_PRICE_BUCKET_1S")])
        for s in (d or {}).get("series") or []:
            coin = (s.get("asset") or {}).get("symbol")
            for c in s.get("candles") or []:
                if coin in coins and c.get("timestamp") == t - 1 and (int(c.get("tickCount") or 0) > 0 or now - t > 5):
                    self.values.setdefault(coin, {}).setdefault(t, float(c["close"]))

    def _went(self, coin: str, close_ts: int) -> Optional[str]:
        v = self.values.get(coin, {})
        a, b = v.get(close_ts - WINDOW_S), v.get(close_ts)
        return None if a is None or b is None else "yes" if b >= a else "no"      # level counts as Up

    def _row(self, series: str, close_ts: int, status: str, result: Optional[str]) -> dict:
        return {"ticker": slug_for(series, close_ts), "open_ts": close_ts - WINDOW_S, "close_ts": close_ts,
                "status": status, "result": result, "lag_s": None, "index": 0}

    # ---------------------------------------------------------------- reads
    def window(self, series: str, close_ts: int) -> dict:
        """A closed window with its result, or the open one: `active` once its live two-sided book is here."""
        now = self.clock()
        if close_ts <= now:
            r = self._went(coin_of(series), close_ts)
            return self._row(series, close_ts, "settled" if r else "closed", r)
        q = self._quote(slug_for(series, close_ts))
        live = q is not None and q["bid"] is not None and q["ask"] is not None
        return self._row(series, close_ts, "active" if live else "unopened", None)

    def _quote(self, slug: str) -> Optional[dict]:
        """The live book, or None: a connection that has gone quiet is a dead one long before it says so."""
        q = self.stream.quote(slug)
        return q if q is not None and self.stream.silent_s() <= FRESH_S and self.clock() - q["at"] <= BOOK_S else None

    def settled(self, series: str, limit: int = 12) -> list[dict]:
        """The windows before the last one. Until the run of three can be judged there is no answer."""
        w = int(self.clock() // WINDOW_S) * WINDOW_S
        rows = [(w - k * WINDOW_S, self._went(coin_of(series), w - k * WINDOW_S)) for k in range(1, limit)]
        if any(r is None for _, r in rows[:2]):
            raise NotReady("no_history_in_time")
        return [self._row(series, t, "settled", r) for t, r in rows if r]

    def book(self, ticker: str) -> dict:
        q = self._quote(ticker)
        if q is None:
            raise NotReady("no_live_book_in_time")
        return {"yes_bid": q["bid"], "yes_bid_size": q["bid_qty"] if q["bid"] is not None else None,
                "no_bid": None if q["ask"] is None else round(1.0 - q["ask"], 4),
                "no_bid_size": q["ask_qty"] if q["ask"] is not None else None}

    def result(self, ticker: str) -> Optional[str]:
        """The published result only; compared with the index the next runs are read from."""
        now, w = self.clock(), int(self.clock() // WINDOW_S) * WINDOW_S
        if not self.gw.ready() or (now - w < VALUE_S and any(w not in v for v in self.values.values())):
            raise NotReady("the one read a second is taken")         # the value the next bets wait for comes first
        got = self.gw.settlement(ticker)
        if got is None:
            return None
        m, start = SLUG.match(ticker), opens_at(ticker)
        out = "yes" if got["up"] else "no"
        was = self._went(m.group(1), start + WINDOW_S) if m and start else None
        if was is not None:
            self.checked += 1
            if was != out:
                self.wrong += 1
                log.error("%s: the index said %s, the venue settled %s", ticker, was, out)
        return out

    def fee_type(self, series: str) -> str:
        return "quadratic"                                 # makers pay nothing here (docs.polymarket.us/fees.md)

    def trades(self, ticker: str, since: float, until: float) -> list[dict]:
        """Paper only: the prints of the stream, or an error when the record has a hole."""
        why, prints = self.stream.record(ticker, since, until)
        if why:
            raise RuntimeError(why)
        return [{"yes_price": p, "size": q, "taker": {"up": "yes", "down": "no"}.get(k or "")}
                for t, p, q, k in prints if since < t <= until]

    # -------------------------------------------------------------- trading
    def place(self, ticker: str, side: str, price: float, size: float, expires_ts: int, client_id: str) -> Order:
        return self.client.place_order(Order(
            client_id=client_id, market_id=ticker, side=Side.YES if side == "yes" else Side.NO, price=price, size=size,
            order_type=OrderType.LIMIT_GTD, post_only=True, expires_at=datetime.fromtimestamp(expires_ts, timezone.utc)))

    def order(self, order_id: str) -> Optional[Order]:
        if order_id.startswith(FOUND):
            return self._from_position(order_id[len(FOUND):])
        d = self.client._get(f"/v1/order/{order_id}", auth=True) or {}
        o = d.get("order") or d
        return self.client.order_from_venue(o) if isinstance(o, dict) and (o.get("id") or o.get("marketSlug")) else None

    def find(self, ticker: str, client_id: str) -> Optional[Order]:
        """An order whose answer was lost. The venue does not give our id back, so it is looked for by what was sent
        (market, side, price, size) among the open orders, then by the position it left. None: neither is there."""
        row = self.sent(client_id)
        if row is None:
            return None
        for o in (self.client._get("/v1/orders/open", auth=True) or {}).get("orders") or []:
            v = self.client.order_from_venue(o)
            if v.market_id == ticker and v.side == (Side.YES if row["side"] == "yes" else Side.NO) \
                    and abs(v.price - row["price"]) < 1e-6 and abs(v.size - row["size"]) < 1e-6:
                return v
        o = self._from_position(client_id)
        return o if o is not None and o.filled > 0 else None

    def _from_position(self, client_id: str) -> Optional[Order]:
        """What a lost order that is not resting any more has filled: this market's position on its side, never more
        than was sent. It is reported as still open, so a later fill is seen, until its time is up."""
        row = self.sent(client_id)
        if row is None:
            return None
        net = self.client.net_positions(row["market"]).get(row["market"], 0.0)
        got = min(max(net if row["side"] == "yes" else -net, 0.0), float(row["size"]))
        over = got >= float(row["size"]) - 1e-9 or self.clock() > float(row["raw"]["deadline"]) + 5
        return Order(order_id=FOUND + client_id, client_id=client_id, market_id=row["market"],
                     side=Side.YES if row["side"] == "yes" else Side.NO, price=row["price"], size=row["size"], filled=got,
                     status=OrderStatus.CANCELED if over else OrderStatus.OPEN)

    def fill_time(self, order_id: str) -> Optional[float]:
        return None                                        # the poll that sees the fill is a second behind it

    def cancel(self, order_id: str, ticker: str) -> bool:
        if order_id.startswith(FOUND):
            return False                                   # it carries an expiry at the venue
        try:
            self.client._post_once(f"/v1/order/{order_id}/cancel", {"marketSlug": ticker})
            return True
        except Exception as exc:                           # noqa: BLE001 — the order read that follows decides
            log.info("cancel %s: %s", order_id, exc)
            return False

    def positions(self) -> dict[str, float]:
        return self.client.net_positions()

    def balance(self) -> float:
        for b in (self.client._get("/v1/account/balances", auth=True) or {}).get("balances") or []:
            if str(b.get("currency", "USD")).upper() == "USD":
                v = b.get("buyingPower", b.get("currentBalance"))
                v = _px(v)
                if v is not None:
                    return v
        raise RuntimeError("no US dollar balance in the venue's answer")

    def cash_by_index(self) -> dict[int, float]:
        return {0: self.balance()}


class KalshiSizes:
    """The Kalshi bot's own finished bets and settings, opened read-only: what it would bet now."""

    def __init__(self, path: str) -> None:
        self.path = path
        self._at, self._rows = 0.0, []
        self.marks: dict[int, Optional[float]] = {}        # its position ids -> their 60 s markout, once final

    def _open(self) -> SleeveStore:
        s = SleeveStore.__new__(SleeveStore)               # no schema write, no file made: it is another bot's book
        s.path, s.count_from = self.path, None
        s.conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True, timeout=2)
        s.conn.row_factory = sqlite3.Row
        return s

    def positions(self, mode: str = "live", open_only: bool = False) -> list[dict]:
        if time.time() - self._at > 20:
            s = self._open()
            try:
                self._rows, self._at = s.positions("live"), time.time()
            finally:
                s.conn.close()
        return self._rows

    def get_kv(self, key: str) -> Any:
        s = self._open()
        try:
            return s.get_kv(key)
        finally:
            s.conn.close()

    def logs(self, kind: str, market: Optional[str] = None) -> list[dict]:
        s = self._open()
        try:
            return s.logs(kind, market)
        finally:
            s.conn.close()

    def stake(self) -> float:
        """The dollars per order the Kalshi bot last started live with."""
        return float([r["data"]["stake"] for r in self.logs("start") if r["data"].get("mode") == "live"][-1])


class CoinsUSSleeve(Crypto15Sleeve):
    name = "pmus15"
    CID = "us15"
    LEAN_MAX, LEAN_STOP_MAX = 0.25, 5.0                    # half of Kalshi's, as every bet here (operator, 2026-12-27)
    CASH_AT, CASH_FIX = "Polymarket US", "Add cash to the Polymarket US account"

    def __init__(self, cfg: dict, store: SleeveStore, venue, guard: Optional[Guard] = None, sizes=None) -> None:
        self.size_x = float(cfg.get("size_x", SIZE_X_MAX))
        if not 0.0 < self.size_x <= SIZE_X_MAX:
            raise ValueError(f"size_x is at most {SIZE_X_MAX}: half of the Kalshi bot's bet (operator, 2026-12-26)")
        if float(cfg.get("stop_usd", STOP_MAX)) > STOP_MAX or float(cfg.get("wide_stop_usd", WIDE_STOP_MAX)) > WIDE_STOP_MAX:
            raise ValueError(f"stop_usd is at most ${STOP_MAX:.0f} and wide_stop_usd at most ${WIDE_STOP_MAX:.2f}")
        if float(cfg.get("floor_usd", 0.0)) > FLOOR_USD_MAX:
            raise ValueError(f"floor_usd is at most ${FLOOR_USD_MAX} here (operator, 2026-12-28)")
        if set(cfg.get("series") or SERIES) - set(SERIES):
            raise ValueError(f"no 15-minute market on Polymarket US for {sorted(set(cfg['series']) - set(SERIES))}")
        if cfg.get("learn_exits") or float(cfg.get("explore_stake_usd", 0.0)):
            raise ValueError("no early sales and no other kind of bet here")
        if not 0.0 < float(cfg.get("max_spread", SPREAD_MAX)) <= SPREAD_MAX:
            raise ValueError(f"max_spread is at most {SPREAD_MAX}")
        cfg = {"max_spread": SPREAD_MAX, "stop_usd": STOP_MAX, "wide_stop_usd": WIDE_STOP_MAX, **cfg, "series": list(cfg.get("series") or SERIES)}
        self.kalshi = sizes or KalshiSizes(str(cfg.get("size_from", "data/sleeve_crypto15.sqlite")))
        self._size_said = False
        self._own: dict[str, tuple[float, Optional[dict]]] = {}      # coin -> (read at, the Kalshi bot's record on it)
        self._own_marks: dict[int, Optional[float]] = {}   # this book's position ids -> their 60 s markout
        self._own_check: dict[str, dict] = {}
        super().__init__(cfg, store, venue, guard)
        self._own_check = store.get_kv(f"own_check:{self.mode}") or {}      # a restart keeps a cut
        self._base_stake = self.stake
        self.refresh_stake()
        if hasattr(venue, "sent"):
            venue.sent = lambda cid: next((o for o in self.store.orders(self.mode) if o["client_id"] == cid), None)

    # ---------------------------------------------------------------- venue
    def _ticker(self, series: str, close_ts: int) -> str:
        return slug_for(series, close_ts)

    def _mine(self, ticker: str, now: float) -> bool:
        """This test's markets whose window is still running: the venue may list a finished one a while longer."""
        t = opens_at(ticker)
        return t is not None and now < t + WINDOW_S - 5

    def _seed(self, series: str, w: int, now: float) -> None:
        """The windows before the last one, from memory: `NotReady` until the values that make them are in."""
        for m in self.venue.settled(series):
            self._results.setdefault(series, {}).setdefault(m["close_ts"], m["result"])
        self._seeded[series] = w

    def step(self, now: Optional[float] = None) -> None:
        t = time.time() if now is None else now
        self.venue.tick(self.series, t, busy=any(t < float(o["raw"]["deadline"]) + 5
                                                 for o in self.store.orders(self.mode, status="resting")))
        if self._due("stake", t, 60.0):
            self.refresh_stake()
        # after the entries of a window, never in front of them; a cut survives a restart in the book
        if t % WINDOW_S >= 300 and self._due("own_check", t, 300.0):
            self.check_own(t)
        super().step(now)
        if 300 <= t % WINDOW_S < QUIET_S[0] and self._due("feed_status", t, 60.0):      # not while it is renewed
            self.store.set_kv("feed", {"stream": self.venue.stream.status(), "results_checked": self.venue.checked,
                                       "results_wrong": self.venue.wrong})

    def _one_order(self, rec: dict, now: float) -> None:
        """An order whose answer was lost and that could not be looked for until its window was over: the position it
        may have left is gone by then, so it is not written off as never placed. Its cost stays held against the limits."""
        if self.mode == "live" and not rec["order_id"] and now >= float(rec["raw"]["window_close"]):
            if not rec["raw"].get("unresolved"):
                rec["raw"]["unresolved"] = True
                self.store.put_order(**rec)
                self.store.log("unresolved", market=rec["market"], ts=now)
                _alert("halt", f"sleeve {self.name}: the order in {rec['market']} was never confirmed or found; "
                               "check it in the Polymarket US app")
            return
        super()._one_order(rec, now)

    def _bet_by_hand(self, ticker: str, extra: float, now: float) -> bool:
        """The whole difference is the operator's own order when the venue confirms every order of ours in this market
        at exactly the fills this book has. Anything unread explains nothing (fail closed)."""
        mine = [o for o in self.store.orders("live") if o["market"] == ticker and o["status"] != "rejected"]
        try:
            for o in mine:
                v = self.venue.order(o["order_id"]) if o["order_id"] and not o["order_id"].startswith(FOUND) else None
                if v is None or abs(v.filled - float(o["filled"] or 0)) > 1e-6:
                    return False
        except Exception as exc:                           # noqa: BLE001
            log.warning("orders unread for %s: %r", ticker, exc)
            return False
        if self._hand_said.get(ticker) != round(extra, 2):
            self._hand_said[ticker] = round(extra, 2)
            self.store.log("by_hand", market=ticker, ts=now, detail=f"{extra:+.2f} contracts from orders this test did not send")
        return True

    # ---------------------------------------------------------------- sizes: half of the Kalshi bot's, read from its book
    def _from_kalshi(self, fn, fallback):
        try:
            return fn()
        except Exception as exc:                           # noqa: BLE001 — unread: the base size, never a bigger one
            if not self._size_said:
                self._size_said = True
                self.store.log("error", where="size", err=f"the Kalshi bot's book is unread, base sizes used: {exc!r}"[:300])
            return fallback

    def refresh_stake(self) -> None:
        """The BTC/ETH/SOL streak bet before the win rates: the Kalshi bot's, as it last started live."""
        got = self._from_kalshi(self.kalshi.stake, self._base_stake)
        self.stake = min(max(got, STAKE_RANGE[0]), STAKE_RANGE[1])

    def win_x(self, series: str, arm: str) -> tuple[float, int, int]:
        x, won, n = self._from_kalshi(lambda: self._as_kalshi(super(CoinsUSSleeve, self).win_x, series, arm), (1.0, 0, 0))
        return x * self.size_x * self.own_x(arm), won, n

    def own_x(self, arm: str) -> float:
        """This venue's own evidence on one kind of bet, and it can only cut: half size while its bets HERE have lost
        money and the price has moved against them after 60 s beyond doubt (one-sided 95%), over `OWN_FILLS` graded
        fills in `OWN_WINDOWS` windows. Full size again when either stops being true. Never above Kalshi's half."""
        return (self._own_check.get(arm) or {}).get("times", 1.0)

    def check_own(self, now: float) -> None:
        rows: dict[str, list] = {}
        pnl: dict[str, float] = {}
        for p in self.store.positions(self.mode):
            arm = _arm(p)
            if p["closed"] is None or arm == "lean":       # `lean` has one fixed size and its own stop
                continue
            pnl[arm] = pnl.get(arm, 0.0) + float(p["pnl"] or 0)
            if p["id"] not in self._own_marks:
                self._own_marks[p["id"]] = markout(self.store, p)
            if self._own_marks[p["id"]] is not None:
                rows.setdefault(arm, []).append((p["raw"].get("window_close"), self._own_marks[p["id"]]))
        out = {}
        for arm, total in pnl.items():
            m = clustered_mean(rows.get(arm, []))
            hi = None if m is None or m["se"] is None else m["mean"] + 1.645 * m["se"]
            bad = m is not None and hi is not None and m["n"] >= OWN_FILLS and m["clusters"] >= OWN_WINDOWS \
                and hi < 0 and total < 0
            out[arm] = {"times": OWN_X if bad else 1.0, "fills": m["n"] if m else 0, "windows": m["clusters"] if m else 0,
                        "after_60s_cents": round(100 * m["mean"], 2) if m else None, "pnl": round(total, 2)}
            if out[arm]["times"] != self.own_x(arm):
                self.store.log("own_size", ts=now, arm=arm, **out[arm])
                _alert("size", f"sleeve {self.name}: {arm} bets now {out[arm]['times']}x, on their own record here: "
                               f"${total:.2f}, {out[arm]['after_60s_cents']}c after 60 s over {out[arm]['fills']} fills")
        self._own_check = out
        self.store.set_kv(f"own_check:{self.mode}", out)

    def break_size(self) -> tuple[float, str, dict]:
        return self._from_kalshi(lambda: self._as_kalshi(super(CoinsUSSleeve, self).break_size),
                                 (CONF_BASE[1], "base size", {"n": 0, "mean": None}))

    def _as_kalshi(self, fn, *args):
        """Run one of the parent's size rules on the Kalshi bot's live bets instead of this book's."""
        own, self.store = self.store, self.kalshi
        try:
            return fn(*args)
        finally:
            self.store = own

    def _wide_size(self, now: float, series: str) -> float:
        got = self._from_kalshi(lambda: float(((self.kalshi.get_kv("explore_size") or {}).get("run_of_3") or {})["usd"]),
                                CONF_BASE[3])
        own = self._from_kalshi(lambda: self._own_record(series, now), None)
        if own and own["n"] >= CONF_STEPS[-1][0] and (own["mean"] < 0 or ((own["lo"] or 0) > 0 and own["pnl"] >= 0)):
            got = confidence_size(3, own, min(CONF_BASE[3], self.wide_stake), self.wide_stake)[0]     # the coin's own record decides
        return min(got, self.wide_stake, SMALL_MAX)

    def _own_record(self, series: str, now: float) -> dict:
        """What the Kalshi bot's bets on this coin have done after 60 s, read again every quarter hour."""
        at, own = self._own.get(series, (0.0, None))
        if own is None or now - at >= WINDOW_S:
            mine, self._marks = self._marks, self.kalshi.marks       # the two books number their bets separately
            try:
                own = self._as_kalshi(self._explore_evidence, None, now, series)
            finally:
                self._marks = mine
            self._own[series] = (now, own)
        return own


def report(store: SleeveStore, mode: str, stop_usd: float) -> dict:
    """The Kalshi bot's report in this venue's names, without the parts that are Kalshi's alone."""
    from sportsbot.sleeves.crypto15 import report as rep
    out = rep(store, mode, stop_usd)
    for k in ("on_kalshi_not_traded", "registered_read", "learned_exits", "minute_rows_for_exit_study", "small_bet_size",
              "reads_refused_last_hour", "markets"):
        out.pop(k, None)
    names = {"t967": "streak_btc_eth_sol", "wide15": "streak_other_coins", "breakaway": "no_streak", "lean": "no_streak_no_gap"}
    out["by_arm"] = {names.get(k, k): v for k, v in out["by_arm"].items()}
    out["by_market"] = {coin_of(k): v for k, v in out["by_market"].items()}
    out["cash"] = out.pop("cash_by_exchange_index")
    out["sizes_against_kalshi_base"] = {f"{coin_of(k.split()[0])} {names.get(k.split()[1])}": v for k, v in
                                        (out.pop("win_rate_sizes") or {}).items()}
    out["feed"] = store.get_kv("feed")
    out["own_results_check"] = {names.get(k, k): v for k, v in (store.get_kv(f"own_check:{mode}") or {}).items()} or "no finished bet yet"
    return out
