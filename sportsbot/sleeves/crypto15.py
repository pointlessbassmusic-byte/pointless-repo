"""Kalshi 15-minute crypto streak maker (Mandel registry T-967, amendments 1-2).

The registered rule, executed as written and nothing more:

* Kalshi 15-minute crypto Up/Down series (`series` in the config).
* Streaks come from Kalshi's own settlements. When the window that just
  closed is the third or later in a row to settle the same way, place ONE
  post-only bid, at the best bid, on the reversal side of the window that
  just opened (three "yes" in a row -> bid on NO).
* One fixed order cost (`stake_usd`, $1-$3), never raised, not weighted.
* Cancel whatever is unfilled two minutes into the window; the venue is
  also given that expiry. Hold a fill to settlement. One order per window,
  so never more than one position per market, and no adding.
* After a fill, log the book each second for five minutes.
* Judged on the mean 60-second markout per filled contract at 150 fills,
  clustered by window close, not on PnL. Halt for good at `stop_usd` ($50)
  realised loss.

The paper-rehearsal stage was waived by the operator (amendment 2,
2026-12-22). Not armed (see `base.Guard`) the sleeve runs the same
decisions and records a shadow order instead of sending one; a shadow
fills only when the public tape prints strictly through its price.

Nothing here adds a filter the registration does not have. The only
refusals are mechanical: no bid to join, a crossed or empty book, a size
under the venue minimum, a guard that blocks, or the previous window's
settlement not published before the two-minute deadline.
"""
from __future__ import annotations

import logging
import math
import signal
import time
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional

from sportsbot.core.types import Order, OrderStatus, OrderType, Side
from sportsbot.sleeves.base import Guard, SleeveStore, clustered_mean, iso

log = logging.getLogger(__name__)

WINDOW_S = 900
STAKE_RANGE = (1.0, 3.0)            # the operator's "$1-3 per bet"; amendment 1
DEFAULT_SERIES = ("KXBTC15M", "KXETH15M", "KXSOL15M")


def _ts(s: Any) -> Optional[int]:
    try:
        return int(datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp())
    except (TypeError, ValueError):
        return None


def _f(v: Any) -> Optional[float]:
    try:
        return float(Decimal(str(v)))
    except Exception:                                  # noqa: BLE001
        return None


_MON = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


def ticker_for(series: str, close_ts: int) -> str:
    """The market ticker of the window closing at `close_ts`. Kalshi names
    these by the close in US Eastern time: KXBTC15M-26DEC220115-15 closes
    2026-12-22 01:15 ET. Read directly, a market's page is edge-cached for
    5 s; the series' market LIST is cached for 15 s, too stale for an order
    that has two minutes to live (measured 2026-12-22)."""
    from zoneinfo import ZoneInfo
    t = datetime.fromtimestamp(close_ts, ZoneInfo("America/New_York"))
    return f"{series}-{t:%y}{_MON[t.month - 1]}{t:%d}{t:%H%M}-{t:%M}"


def streak(settled: list[dict], window_open: int) -> tuple[int, Optional[str]]:
    """(length, direction) of the run of same-result windows ending with the
    window that closed at `window_open`. (0, None) when that window's
    settlement is not in `settled` yet. Windows must be contiguous: a gap in
    the venue's list ends the run."""
    by_close = {m["close_ts"]: m for m in settled if m.get("result") in ("yes", "no")}
    last = by_close.get(window_open)
    if last is None:
        return 0, None
    n, t = 0, window_open
    while t in by_close and by_close[t]["result"] == last["result"]:
        n += 1
        t -= WINDOW_S
    return n, last["result"]


class KalshiCryptoVenue:
    """The few Kalshi calls the sleeve needs. Market data is always read
    from prod (demo data is synthetic); orders go where the keyed client
    points, which `sleeve-doctor` requires to be prod for a live run."""

    def __init__(self, trader=None, reader=None) -> None:
        from sportsbot.exchanges.kalshi import API_ROOT, KalshiClient
        self.root = API_ROOT
        self.reader = reader or KalshiClient(env="prod")
        self.trader = trader or KalshiClient()

    def _get(self, path: str, params: Optional[dict] = None) -> dict:
        """One attempt, no backoff: a refused read is retried by the next
        tick, never by sleeping inside this one."""
        return self.reader._request_once("GET", f"{self.root}{path}", params=params) or {}

    @staticmethod
    def _row(m: dict) -> dict:
        return {"ticker": m.get("ticker"), "open_ts": _ts(m.get("open_time")),
                "close_ts": _ts(m.get("close_time")), "status": m.get("status"),
                "result": (m.get("result") or "").lower() or None}

    def settled(self, series: str, limit: int = 12) -> list[dict]:
        """Recent settled windows. Edge-cached up to 15 s: good for history,
        not for the window that closed seconds ago (use `market`)."""
        data = self._get("/markets", {"series_ticker": series, "status": "settled", "limit": limit})
        return [self._row(m) for m in data.get("markets", []) or []]

    def market(self, ticker: str) -> Optional[dict]:
        """One market by ticker; None when the venue does not know it."""
        from sportsbot.exchanges.kalshi import KalshiClientError
        try:
            data = self._get(f"/markets/{ticker}")
        except KalshiClientError as exc:
            if exc.response is not None and exc.response.status_code == 404:
                return None
            raise
        m = data.get("market", data)
        return self._row(m) if m.get("ticker") else None

    def result(self, ticker: str) -> Optional[str]:
        m = self.market(ticker)
        if m is None or m["status"] not in ("settled", "finalized", "determined"):
            return None
        return m["result"] if m["result"] in ("yes", "no") else None

    def book(self, ticker: str) -> dict:
        data = self._get(f"/markets/{ticker}/orderbook", {"depth": 1})
        ob = data.get("orderbook_fp") or data.get("orderbook") or {}

        def best(rows) -> tuple[Optional[float], Optional[float]]:
            lv = [(_f(p), _f(s)) for p, s in rows or []]
            lv = [x for x in lv if x[0] is not None]
            return max(lv, key=lambda x: x[0]) if lv else (None, None)

        yb, ys = best(ob.get("yes_dollars"))
        nb, ns = best(ob.get("no_dollars"))
        return {"yes_bid": yb, "yes_bid_size": ys, "no_bid": nb, "no_bid_size": ns}

    def fee_type(self, series: str) -> Optional[str]:
        data = self._get(f"/series/{series}")
        return (data.get("series") or {}).get("fee_type")

    def trades(self, ticker: str, since: float, until: float) -> list[dict]:
        from sportsbot.exchanges.kalshi import trade_taker_side
        data = self._get("/markets/trades", {"ticker": ticker, "min_ts": int(since),
                                             "max_ts": int(until) + 1, "limit": 1000})
        return [{"yes_price": _f(t.get("yes_price_dollars")), "size": _f(t.get("count_fp")),
                 "taker": trade_taker_side(t)} for t in data.get("trades", []) or []]

    # ------------------------------------------------------------ trading
    def place(self, ticker: str, side: str, price: float, size: float, expires_ts: int,
              client_id: str) -> Order:
        order = Order(client_id=client_id, market_id=ticker,
                      side=Side.YES if side == "yes" else Side.NO, price=price, size=size,
                      order_type=OrderType.LIMIT_GTD, post_only=True,
                      expires_at=datetime.fromtimestamp(expires_ts, timezone.utc))
        return self.trader.place_order(order)

    def order(self, order_id: str) -> Optional[Order]:
        return self.trader.get_order(order_id)

    def cancel(self, order_id: str) -> bool:
        return self.trader.cancel_order(order_id)

    def positions(self) -> dict[str, float]:
        out = {}
        for p in self.trader.get_positions():
            out[p.market_id] = p.size if p.side == Side.YES else -p.size
        return out

    def balance(self) -> float:
        return self.trader.get_balance()


class Crypto15Sleeve:
    name = "crypto15"

    def __init__(self, cfg: dict, store: SleeveStore, venue, guard: Optional[Guard] = None) -> None:
        self.cfg = cfg
        self.store = store
        self.venue = venue
        self.series = tuple(cfg.get("series") or DEFAULT_SERIES)
        self.stake = float(cfg.get("stake_usd", 1.0))
        if not (STAKE_RANGE[0] <= self.stake <= STAKE_RANGE[1]):
            raise ValueError(f"stake_usd {self.stake} outside the registered ${STAKE_RANGE[0]:.0f}-"
                             f"${STAKE_RANGE[1]:.0f} range; sizes change only by a new amendment")
        self.min_streak = int(cfg.get("min_streak", 3))
        if self.min_streak < 3:
            raise ValueError("min_streak below the registered 3")
        self.cancel_after = float(cfg.get("cancel_after_s", 120))
        self.latest_entry = float(cfg.get("latest_entry_s", 110))     # leave the order time to rest
        self.book_log_s = float(cfg.get("book_log_s", 300))
        self.min_size = float(cfg.get("min_contracts", 0.01))
        self.poll_s = float(cfg.get("order_poll_s", 1.0))
        self.guard = guard or Guard(self.name, store, str(cfg.get("mode", "paper")),
                                    float(cfg.get("stop_usd", 50.0)))
        self.mode = self.guard.mode
        self._fee_types: dict[str, Optional[str]] = {}
        self._results: dict[str, dict[int, str]] = {}    # series -> {close_ts: "yes" | "no"}
        self._next: dict[str, float] = {}                # throttles, by name
        self._mismatch_seen: Optional[str] = None
        self._book_logs: dict[str, dict] = {}            # ticker -> {"t0", "until", "last"}
        for pos in store.positions(self.mode, open_only=True):   # resume a fill's book log after a restart
            t0 = float(pos["opened"])
            self._book_logs[pos["market"]] = {"t0": t0, "until": t0 + self.book_log_s, "last": 0.0}

    # ------------------------------------------------------------------ util
    def _due(self, key: str, now: float, every: float) -> bool:
        if now < self._next.get(key, 0.0):
            return False
        self._next[key] = now + every
        return True

    def _decided(self, series: str) -> int:
        return int(self.store.get_kv(f"decided:{series}", 0))

    def _decide(self, series: str, w: int, action: str, **detail: Any) -> None:
        self.store.set_kv(f"decided:{series}", w)
        self.store.log("decision", market=detail.pop("ticker", None), series=series, window_open=iso(w),
                       action=action, mode=self.mode, **detail)
        log.info("[%s] %s %s: %s %s", self.mode, series, iso(w), action, detail or "")

    def _maker_fee(self, series: str, price: float, size: float) -> float:
        """Kalshi charges resting fills only on `quadratic_with_maker_fees`
        series; the 15-minute crypto series read plain `quadratic` on
        2026-12-22. An unreadable fee type is costed as if makers pay."""
        if series not in self._fee_types:
            try:
                self._fee_types[series] = self.venue.fee_type(series)
            except Exception:                              # noqa: BLE001
                log.exception("fee type read failed for %s", series)
                return math.ceil(round(0.0175 * size * price * (1 - price) * 100, 6)) / 100
        if self._fee_types[series] == "quadratic":
            return 0.0
        return math.ceil(round(0.0175 * size * price * (1 - price) * 100, 6)) / 100

    # ------------------------------------------------------------------ step
    def step(self, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        self._orders(now)
        for series in self.series:
            try:
                self._entry(series, now)
            except Exception as exc:                       # noqa: BLE001
                log.exception("%s entry step failed", series)
                self.store.log("error", series=series, where="entry", err=repr(exc)[:300])
        self._log_books(now)
        self._settle(now)
        self._reconcile(now)

    # ---------------------------------------------------------------- streak
    def _streak(self, series: str, w: int, now: float) -> tuple[int, Optional[str]]:
        """Streak ending with the window that closed at `w`, from Kalshi's
        own settlements: the list seeds the history once, then each closed
        window is read directly (its settlement lands about 4 s after the
        close). (0, None) until that window's result is published."""
        known = self._results.setdefault(series, {})
        # (re)seed when empty or when a recent window is missing (a window the
        # sleeve could not read in time must not shorten later streaks)
        gap = any(t not in known for t in (w - WINDOW_S, w - 2 * WINDOW_S))
        if (not known or gap) and self._due(f"seed:{series}", now, 20.0):
            for m in self.venue.settled(series):
                if m.get("result") in ("yes", "no") and m.get("close_ts"):
                    known[m["close_ts"]] = m["result"]
        if w not in known:
            r = self.venue.result(ticker_for(series, w))
            if r is None:
                return 0, None
            known[w] = r
        for old_ts in [t for t in known if t < w - 40 * WINDOW_S]:
            known.pop(old_ts)
        return streak([{"close_ts": t, "result": r} for t, r in known.items()], w)

    # ----------------------------------------------------------------- entry
    def _entry(self, series: str, now: float) -> None:
        w = int(now // WINDOW_S) * WINDOW_S
        if self._decided(series) >= w or now - w > self.latest_entry:
            return
        if not self._due(f"entry:{series}", now, 1.0):
            return
        n, direction = self._streak(series, w, now)
        if direction is None:
            return                                         # settlement not published yet: ask again
        if n < self.min_streak:
            return self._decide(series, w, "no_streak", streak=n, direction=direction)
        blocked = self.guard.blocked()
        if blocked:
            return self._decide(series, w, "blocked", reason=blocked, streak=n, direction=direction)
        market = self.venue.market(ticker_for(series, w + WINDOW_S))
        if market is None or market["open_ts"] != w or market["status"] not in ("active", "open"):
            return                                         # the new window's market is not open yet
        ticker = market["ticker"]
        book = self.venue.book(ticker)
        side = "no" if direction == "yes" else "yes"       # the reversal side
        other = "yes" if side == "no" else "no"
        bid, opp = book.get(f"{side}_bid"), book.get(f"{other}_bid")
        base = {"ticker": ticker, "streak": n, "direction": direction, "side": side, "book": book}
        if bid is None or bid <= 0:
            return self._decide(series, w, "no_bid", **base)
        if opp is not None and bid + opp >= 1.0 - 1e-9:
            return self._decide(series, w, "crossed_book", **base)
        size = math.floor(self.stake / bid * 100 + 1e-9) / 100
        cost = round(size * bid, 4)
        if size < self.min_size:
            return self._decide(series, w, "too_small", **base)
        if any(p["market"] == ticker for p in self.store.positions(self.mode, open_only=True)) or \
                any(o["market"] == ticker for o in self.store.orders(self.mode)):
            return self._decide(series, w, "already_in_market", **base)
        if not self.guard.room(cost):
            return self._decide(series, w, "no_room", cost=cost, **base)
        client_id = f"c15-{self.mode[0]}-{ticker}"         # one order per market, restarts included
        deadline = w + self.cancel_after
        raw = {"series": series, "window_open": w, "window_close": market["close_ts"], "streak": n,
               "direction": direction, "book": book, "deadline": deadline, "queue_ahead": book.get(f"{side}_bid_size")}
        rec = dict(client_id=client_id, ts=now, mode=self.mode, market=ticker, grp=series, side=side,
                   purpose="entry", price=bid, size=size, filled=0.0, fill_price=None, fee=0.0,
                   status="resting", order_id=None, raw=raw)
        if self.mode == "live":
            o = self.venue.place(ticker, side, bid, size, int(deadline), client_id)
            raw["placed_ms"] = round((time.time() - now) * 1000) if now > 1e9 else None
            raw["response"] = (o.raw or {})
            if o.status == OrderStatus.REJECTED or not o.order_id:
                rec.update(status="rejected")
                self.store.put_order(**rec)
                return self._decide(series, w, "rejected", cost=cost, **base)
            rec.update(order_id=o.order_id)
            self.store.put_order(**rec)
            if o.filled > 0:
                self._book_fill(rec, o.filled, now)
        else:
            self.store.put_order(**rec)
        self._decide(series, w, "order", price=bid, size=size, cost=cost, **base)

    # ---------------------------------------------------------------- orders
    def _orders(self, now: float) -> None:
        for rec in self.store.orders(self.mode, status="resting"):
            try:
                self._one_order(rec, now)
            except Exception as exc:                       # noqa: BLE001
                log.exception("order %s step failed", rec["client_id"])
                self.store.log("error", market=rec["market"], where="order", err=repr(exc)[:300])

    def _one_order(self, rec: dict, now: float) -> None:
        raw = rec["raw"]
        due = now >= float(raw["deadline"])
        if self.mode != "live":
            if due:
                self._paper_finish(rec, now)
            return
        if not due and not self._due(f"poll:{rec['client_id']}", now, self.poll_s):
            return
        if due and not raw.get("canceled_at"):
            # the venue expiry normally got there first; a cancel of an order
            # that is already gone is refused, which the read below settles
            ok = self.venue.cancel(rec["order_id"])
            raw["canceled_at"], raw["cancel_ok"] = now, bool(ok)
            self.store.put_order(**rec)
        o = self.venue.order(rec["order_id"])
        if o is None:
            return                                         # unreadable: keep asking, never guess
        if o.filled > float(rec["filled"]) + 1e-9:
            self._book_fill(rec, o.filled, now)
        if o.status in (OrderStatus.FILLED, OrderStatus.CANCELED) or \
                (due and o.status not in (OrderStatus.OPEN, OrderStatus.PARTIAL, OrderStatus.PENDING)):
            rec["status"] = "filled" if float(rec["filled"]) >= float(rec["size"]) - 1e-9 else "done"
            self.store.put_order(**rec)

    def _book_fill(self, rec: dict, total: float, now: float) -> None:
        """The venue reports `total` contracts filled on this order: book the
        increment as position and start the per-second book log."""
        inc = total - float(rec["filled"])
        if inc <= 1e-9:
            return
        price = float(rec["price"])
        rec["filled"], rec["fill_price"] = total, price
        fills = rec["raw"].setdefault("fills", [])
        fills.append({"t": now, "size": inc, "rested_s": round(now - float(rec["ts"]), 2)})
        self.store.put_order(**rec)
        pos = next((p for p in self.store.positions(rec["mode"], open_only=True)
                    if p["market"] == rec["market"]), None)
        if pos is None:
            self.store.open_position(rec["mode"], rec["market"], rec["side"], total, price,
                                     round(total * price, 6), now, grp=rec["grp"],
                                     raw={k: rec["raw"].get(k) for k in
                                          ("series", "window_open", "window_close", "streak", "direction")}
                                     | {"client_id": rec["client_id"]})
        else:
            self.store.update_position(pos["id"], size=total, cost=round(total * price, 6))
        self.store.log("fill", market=rec["market"], ts=now, side=rec["side"], price=price, size=inc,
                       total=total, mode=rec["mode"], rested_s=round(now - float(rec["ts"]), 2))
        self._book_logs.setdefault(rec["market"], {"t0": now, "until": now + self.book_log_s, "last": 0.0})
        log.info("[%s] FILL %s %s %.2f @ %.3f", rec["mode"], rec["market"], rec["side"], inc, price)

    def _paper_finish(self, rec: dict, now: float) -> None:
        """A shadow order's two minutes are up: it filled only if the public
        tape printed strictly through its price while it would have rested."""
        price, side = float(rec["price"]), rec["side"]
        try:
            prints = self.venue.trades(rec["market"], float(rec["ts"]), float(rec["raw"]["deadline"]))
        except Exception:                                  # noqa: BLE001
            log.exception("shadow tape read failed for %s", rec["market"])
            prints = None
        through = 0.0
        for t in prints or []:
            yp = t.get("yes_price")
            if yp is None:
                continue
            if side == "yes" and t.get("taker") == "no" and yp < price - 1e-9:
                through += t.get("size") or 0.0
            elif side == "no" and t.get("taker") == "yes" and yp > 1.0 - price + 1e-9:
                through += t.get("size") or 0.0
        rec["raw"]["shadow"] = {"rule": "strict through", "through": through, "tape": prints is not None}
        if through > 0:
            self._book_fill(rec, float(rec["size"]), float(rec["raw"]["deadline"]))
            rec["status"] = "filled"
        else:
            rec["status"] = "done"
        self.store.put_order(**rec)

    # ------------------------------------------------------------- book logs
    def _log_books(self, now: float) -> None:
        for ticker, st in list(self._book_logs.items()):
            if now > st["until"]:
                self._book_logs.pop(ticker)
                continue
            if now - st["last"] < 1.0:
                continue
            st["last"] = now
            try:
                b = self.venue.book(ticker)
            except Exception as exc:                       # noqa: BLE001
                self.store.log("error", market=ticker, where="book_log", err=repr(exc)[:200])
                continue
            self.store.log("book", market=ticker, ts=now, t_rel=round(now - st["t0"], 2), **b)

    # ---------------------------------------------------------------- settle
    def _settle(self, now: float) -> None:
        for pos in self.store.positions(self.mode, open_only=True):
            close_ts = float(pos["raw"].get("window_close") or 0)
            if now < close_ts + 3:
                continue
            late = now - close_ts > 300
            if not self._due(f"settle:{pos['market']}", now, 30.0 if late else 3.0):
                continue
            try:
                result = self.venue.result(pos["market"])
            except Exception:                              # noqa: BLE001
                log.exception("settlement read failed for %s", pos["market"])
                continue
            if result is None:
                continue
            fee = self._maker_fee(pos["raw"].get("series") or pos["grp"] or "", float(pos["price"]),
                                  float(pos["size"]))
            proceeds = round(float(pos["size"]) * (1.0 if result == pos["side"] else 0.0) - fee, 6)
            pnl = round(proceeds - float(pos["cost"]), 6)
            self.store.update_position(pos["id"], closed=now, proceeds=proceeds, pnl=pnl, how=f"settled {result}",
                                       raw={**pos["raw"], "fee": fee})
            self.store.log("settle", market=pos["market"], result=result, side=pos["side"], pnl=pnl, mode=self.mode)
            log.info("[%s] SETTLE %s %s -> %s pnl %+.2f", self.mode, pos["market"], pos["side"], result, pnl)
            self.guard.check_stop()

    # -------------------------------------------------------------- reconcile
    def _reconcile(self, now: float) -> None:
        """Live only: the venue's positions in our series must equal the
        book's, for windows still open. Seen twice in a row, a difference
        blocks new entries until they agree again."""
        if self.mode != "live" or not self._due("reconcile", now, 60.0):
            return
        try:
            venue = {t: s for t, s in self.venue.positions().items()
                     if any(t.startswith(ser + "-") for ser in self.series)}
        except Exception:                                  # noqa: BLE001
            log.exception("reconcile: positions read failed")
            return
        ours: dict[str, float] = {}
        closing = set()
        for p in self.store.positions("live", open_only=True):
            ours[p["market"]] = ours.get(p["market"], 0.0) + (p["size"] if p["side"] == "yes" else -p["size"])
            if now >= float(p["raw"].get("window_close") or 0) - 5:
                closing.add(p["market"])
        resting = {o["market"] for o in self.store.orders("live", status="resting")}
        diffs = []
        for t in set(venue) | set(ours):
            if t in closing or t in resting:
                continue                                   # settling, or a fill the next poll will book
            if abs(venue.get(t, 0.0) - ours.get(t, 0.0)) > 1e-6:
                diffs.append(f"{t}: venue {venue.get(t, 0.0):+.2f} book {ours.get(t, 0.0):+.2f}")
        found = "; ".join(sorted(diffs)) or None
        if found and self._mismatch_seen:
            self.guard.set_mismatch(found)
        elif not found:
            self.guard.set_mismatch(None)
        self._mismatch_seen = found

    # ---------------------------------------------------------------- shutdown
    def cancel_resting(self, reason: str) -> int:
        n = 0
        if self.mode != "live":
            return n
        for rec in self.store.orders("live", status="resting"):
            if rec["raw"].get("canceled_at") or not rec.get("order_id"):
                continue
            ok = self.venue.cancel(rec["order_id"])
            rec["raw"].update(canceled_at=time.time(), cancel_ok=bool(ok), canceled_reason=reason)
            self.store.put_order(**rec)
            n += 1
        return n

    def run(self, tick_s: float = 1.0) -> None:
        stop = {"now": False}
        signal.signal(signal.SIGTERM, lambda *_: stop.update(now=True))
        log.warning("crypto15 sleeve starting: mode=%s (%s) series=%s stake=$%.2f stop=$%.2f",
                    self.mode, self.guard.armed_reason, ",".join(self.series), self.stake, self.guard.stop_usd)
        self.store.log("start", mode=self.mode, reason=self.guard.armed_reason, series=list(self.series),
                       stake=self.stake, stop_usd=self.guard.stop_usd)
        while not stop["now"]:
            t0 = time.time()
            if self.guard.blocked() and self._due("halt_cancel", t0, 5.0):
                self.cancel_resting("halt")                # a halt also pulls what is resting
            try:
                self.step(t0)
            except Exception:                              # noqa: BLE001
                log.exception("step failed")
            time.sleep(max(0.05, tick_s - (time.time() - t0)))
        n = self.cancel_resting("shutdown")
        log.warning("crypto15 sleeve stopping: cancelled %d resting order(s)", n)


# ---------------------------------------------------------------------- report
def markout(store: SleeveStore, pos: dict, horizon: float = 60.0, slack: float = 15.0) -> Optional[float]:
    """Our side's mid `horizon` seconds after the fill, minus the price paid."""
    t0 = float(pos["opened"])
    for row in store.logs("book", market=pos["market"]):
        if t0 + horizon <= row["ts"] <= t0 + horizon + slack:
            yb, nb = row["data"].get("yes_bid"), row["data"].get("no_bid")
            if yb is None or nb is None:
                return None
            mid_yes = (yb + (1.0 - nb)) / 2.0
            return (mid_yes if pos["side"] == "yes" else 1.0 - mid_yes) - float(pos["price"])
    return None


def report(store: SleeveStore, mode: str, stop_usd: float) -> dict:
    pos = store.positions(mode)
    closed = [p for p in pos if p["closed"] is not None]
    marks = [(p["raw"].get("window_close"), m, float(p["size"]))
             for p in pos if (m := markout(store, p)) is not None]
    per_fill = [(k, m) for k, m, _ in marks]
    orders = store.orders(mode)
    actions: dict[str, int] = {}
    for r in store.logs("decision"):
        if r["data"].get("mode") == mode:
            actions[r["data"].get("action")] = actions.get(r["data"].get("action"), 0) + 1
    return {
        "mode": mode,
        "windows_decided": actions,
        "orders": len([o for o in orders if o["status"] != "rejected"]),
        "rejected": len([o for o in orders if o["status"] == "rejected"]),
        "resting": len([o for o in orders if o["status"] == "resting"]),
        "fills": len(pos),
        "contracts": round(sum(float(p["size"]) for p in pos), 2),
        "settled": len(closed),
        "wins": len([p for p in closed if (p["pnl"] or 0) > 0]),
        "realised_pnl": round(sum(float(p["pnl"] or 0) for p in closed), 4),
        "open_cost": round(store.open_cost(mode), 4),
        "markout60_per_contract": clustered_mean(marks),
        "markout60_per_fill": clustered_mean(per_fill),
        "gate": f"{len(per_fill)}/150 fills with a 60 s markout",
        "stop_usd": stop_usd,
        "stopped": store.get_kv("stopped"),
    }
