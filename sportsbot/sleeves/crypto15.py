"""Kalshi 15-minute streak maker (Mandel registry T-967, amendments 1-2).

The registered rule, executed as written and nothing more:

* Kalshi 15-minute Up/Down series (`series` in the config). Registered on
  crypto; since the operator's instructions of 2026-12-22 ("all active ...
  same for crypto", then "expand crypto to all 15 min markets - commodities
  etc.") every "price up in next 15 mins?" series Kalshi lists: coins,
  commodities, currency pairs, Treasury yields, stock indices. They are one
  contract: one binary market per window, on the same quarter-hour grid.
  A window is found by its EVENT (series + the close in US Eastern time),
  never by a built market ticker: the last part of the ticker differs by
  series ("-45" on coins, "-30" on currency pairs). A series with no
  market (a closed session, or one Kalshi is not running) is asked once a
  window, away from the open, and otherwise left alone.
* Streaks come from Kalshi's own settlements. When the window that just
  closed is the third or later in a row to settle the same way, place ONE
  post-only bid, at the best bid, on the reversal side of the window that
  just opened (three "yes" in a row -> bid on NO).
* One fixed order cost (`stake_usd`, $1-$3), never raised, not weighted.
* Orders outside the registered three coins' streak test (arms `wide15`,
  `explore`) may be sold early or switched when `learner.py` allows it;
  the registered arm (`t967`) is always held.
* Cancel whatever is unfilled two minutes into the window; the venue is
  also given that expiry. Hold a fill to settlement. One order per window,
  so never more than one position per market, and no adding.
* After a fill, log the book each second for five minutes.
* Judged on the mean 60-second markout per filled contract at 150 fills,
  clustered by window close, not on PnL. Halt for good at `stop_usd` ($250)
  realised loss.

Only the coin markets may take real orders (`COINS`); every other market
runs on paper as `other15`. A coin window with no run of three is left to
the `breakaway` arm (`_breakaway`), a separate small test.

The paper-rehearsal stage was waived by the operator (amendment 2,
2026-12-22). Not armed (see `base.Guard`) the sleeve runs the same
decisions and records a shadow order instead of sending one; a shadow
fills only when the public tape prints strictly through its price.

Nothing here adds a filter the registration does not have. The only
refusals are mechanical: no bid to join, a crossed or empty book, a size
under the venue minimum, a guard that blocks, or the previous window's
settlement not published before the two-minute deadline (counted, as
`no_result_in_time`: a window the test should have judged and did not).
"""
from __future__ import annotations

import json
import logging
import math
import os
import re
import signal
import time
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional

from sportsbot.core.types import Order, OrderStatus, OrderType, Side
from sportsbot.sleeves.base import Guard, SleeveStore, _alert, clustered_mean, iso
from sportsbot.sleeves.learner import POLICIES, ExitTable, feed, own_record, taker_fee

log = logging.getLogger(__name__)

WINDOW_S = 900
STAKE_RANGE = (1.0, 3.0)            # the operator's "$1-3 per bet"; amendment 1
# Every "price up in next 15 mins?" series Kalshi lists (read 2026-12-22), busiest first within a
# group: orders go out one after another, so this is the order they reach the venue. 27 had a market
# at 08:00 UTC that day; the rest (a closed session, or a series Kalshi is not running) cost one read
# a window. Not here, and never traded: KXCRYPTOLEAD15M and KXCRYPTOCOMP15M (several outcomes a
# window), KXKPOWMID15M (an election-night count) and KXGBPUSD15MTEST.
DEFAULT_SERIES = (
    "KXBTC15M", "KXETH15M", "KXXRP15M", "KXSOL15M", "KXDOGE15M", "KXNEAR15M", "KXZEC15M", "KXBNB15M",
    "KXHYPE15M", "KXADA15M", "KXBCH15M", "KXTON15M",                                         # coins
    "KXGOLD15M", "KXWTI15M", "KXSILVER15M", "KXNATGAS15M", "KXBRENT15M", "KXPLATINUM15M",
    "KXCOPPER15M", "KXPALLADIUM15M", "KXCOFFEE15M",                                           # commodities
    "KXINX15M", "KXNDQ15M", "KXDJIA15M",                                                      # stock indices
    "KXEURUSD15M", "KXUSDCAD15M", "KXAUDUSD15M", "KXGBPUSD15M", "KXUSDJPY15M", "KXUSDMXN15M",
    "KXUSDCNH15M", "KXUSDCNY15M", "KXUSDCZK15M", "KXUSDHKD15M", "KXUSDHUF15M", "KXUSDIDR15M",
    "KXUSDINR15M", "KXUSDKRW15M", "KXUSDMYR15M", "KXUSDPHP15M", "KXUSDPLN15M", "KXUSDSGD15M",
    "KXUSDTHB15M", "KXUSDTRY15M", "KXUSDTWD15M", "KXUSDZAR15M",                               # currency pairs
    "KX5YRRATE15M", "KX2YRRATE15M", "KX10YRRATE15M", "KX30YRRATE15M",                         # Treasury yields
)
# Operator, 2026-12-24: "Move XRP and Dogecoin to paper on the Kalshi coin bot. Keep Bitcoin, Ethereum and Solana live."
PAPER_COINS = ("KXXRP15M", "KXDOGE15M")
# The only series that may take a real order (operator, 2026-12-23: "make crypto live but all other 15 min markets
# paper for now", less the two above); the rest run as `other15`.
COINS = tuple(s for s in DEFAULT_SERIES[:12] if s not in PAPER_COINS)
CATEGORIES = ("Crypto", "Commodities", "Financials")    # where Kalshi files its 15-minute series
SETTLED = ("settled", "finalized", "determined")
MINUTES = (2, 13)                   # `_log_minutes`: the minutes of a window recorded for each open fill
CASH_CHECK_S = (420, 840)           # seconds into a window: well before the next one needs the money
MINUTE_READS = 4                    # fills recorded per pass of the loop, at most
PEERS = ("KXBTC15M", "KXETH15M", "KXSOL15M", "KXXRP15M", "KXDOGE15M")
WAKE_CHECK_S = 300                  # a series with no market is asked again this far into each window
LAGS_KEPT = 8                       # recent settlement delays remembered for each series
LAG_MARGIN_S = 0.3                  # a window is first asked for this long after the slowest of those
BREAK_MINUTES = (2, 3, 4)           # the breakaway rule looks once at the start of each of these minutes
BREAK_LATE_S = 20.0                 # and not at all when a slow pass gets there later than this
BREAK_ASK = (0.10, 0.90)            # the prices it was tested at
BREAK_SPREAD = 0.03
BREAK_READ_OUT = 1500               # finished bets after which a rule that has not gained places no more
# Operator, 2026-12-27: "Make Bitcoin and Solana no-streak bets active even without the 20 cent gap ... 50 cents a bet
# on Kalshi and 25 cents on Polymarket, stop at $10 lost on Kalshi and $5 on Polymarket". Arm `lean`. An instruction,
# not an edge: it lost in both months of history (docs/COIN_BREAKAWAY_2026-12-23.md). Never raised by any record.
LEAN_COINS = ("KXBTC15M", "KXSOL15M")
REFUSED_WAIT_S = 3.0                # a series whose read the venue refused (429) is left alone this long


# Operator, 2026-12-22: only BTC, ETH and SOL may bet over $1, and only after a run of three. 2026-12-23, for
# every other order: "small bets only, $0.5-$0.99 max". Raising a market is a new instruction.
SMALL_MAX = 0.99
WIDE_STOP_MAX = 85.0                # the operator's: $20, $35, $17, $34, and $85 on 2026-12-28 with the $250 around it
# Operator, 2026-12-23: "1.25x for 54% and 2.5X for 75% or more"; 2026-12-26: "Let's double the kalshi bet size for
# all markets that are winning more than 55% of the time", then "let's 1.5X instead of 2x": both
# steps times 1.5, to 1.875 and 3.75. A coin's own share of
# finished bets won, each kind of bet apart, multiplies that kind's normal size. These are the most the config may ask.
WIN_55, WIN_75 = 0.55, 0.75
WIN_X55_MAX, WIN_X75_MAX = 1.875, 3.75
# Operator, 2026-12-24: "For the no streak rule, let's 1.5X the bet size since we are winning so far, for smaller
# coin streaks let's 0.5X the bet size until we optimize that strategy". The most each may be; 1 is the size before.
BREAK_X_MAX, WIDE_X_MAX = 1.5, 1.0
# Operator, 2026-12-28: "Double the loss limit in both Polymarket and kalshi for cryptocurrency, 2x bet size in the
# Polymarket venue for BNB SOLANA ZCASH AND BITCOIN so it matches current kalshi, then 2x the kalshi bet size for those
# ... both no streak and streak". `coin_x`: these four coins only, on top of every size above. An instruction, not an edge.
COIN_X_COINS, COIN_X_MAX = ("KXBTC15M", "KXSOL15M", "KXZEC15M", "KXBNB15M"), 2.0
# Same day: "Raise all on both Polymarket and kalshi to 2.81 minimum if over 60% win rate (unless already higher than that)".
# Later that day: "increase anything with >60% win rate to the 11.4 on Kalshi and 5.57 on Polymarket, set stop loss to $250 on
# Kalshi, $150 on Polymarket", then "only do that increase for things over 65%": a second, higher minimum over 65%, of $11.14
# (the figure in the table they answered). Polymarket US has its own (coins_us.py).
FLOOR_USD_MAX, FLOOR_WIN_MIN = 2.81, 0.60
FLOOR_TOP_MAX, FLOOR_TOP_WIN_MIN = 11.14, 0.65
STOP_MAX = 250.0                    # $50, then $100, then this; `wide_stop_usd` inside it went from $34 to $85
# Same day: "Keep approved sizes and add the $150 cap", on what both venues together may lose in one 15-minute window. Each bot
# holds its own fixed share, $100 here and $50 on Polymarket US, so the total holds without either having to read the other.
WINDOW_USD_MAX = 100.0
REGISTERED = ("KXBTC15M", "KXETH15M", "KXSOL15M")      # T-967 as registered; its 150-fill read counts these only


def arm_of(series: Optional[str]) -> str:
    """`t967` for the three coins the rule was registered and tested on,
    `wide15` for every series added on the operator's instruction. Written
    on every order; the two are never counted together."""
    return "t967" if series in REGISTERED else "wide15"


def _seed_table(path: Optional[str]) -> Optional[dict]:
    """The table built from Kalshi's public history, so a first start does not begin from nothing."""
    if path and not os.path.isabs(path):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), path)
    if not path or not os.path.exists(path):
        return None
    with open(path) as fh:
        return json.load(fh)


CONF_BASE = {1: 0.50, 2: 0.50, 3: 0.50}      # dollars before there is a record, by run length (3: the other coins)
CONF_STEPS = ((300, 60, 0.99), (100, 20, 0.75))      # (fills, distinct windows, dollars), largest first


def confidence_size(run: int, ev: dict, least: float, most: float, when: str = "after 60 s") -> tuple[float, str]:
    """$0.50 with no record; $0.75 after 100 graded fills in 20 windows and
    $0.99 after 300 in 60, only while the 60 s
    markout is above zero with 95% confidence and the group has not lost
    money; back to the least once 100 fills average below zero."""
    base = min(max(CONF_BASE[run], least), most)
    if ev["n"] < CONF_STEPS[-1][0]:
        return base, f"no record yet ({ev['n']}/{CONF_STEPS[-1][0]} graded fills)"
    if ev["mean"] < 0:
        return least, f"its fills lose: {100 * ev['mean']:+.2f}c {when} over {ev['n']}"
    if ev["lo"] is not None and ev["lo"] > 0 and ev["pnl"] >= 0:
        for fills, windows, dollars in CONF_STEPS:
            if ev["n"] >= fills and ev["windows"] >= windows:
                return min(dollars, most), f"its fills gain: {100 * ev['mean']:+.2f}c {when} over {ev['n']}"
    return base, f"not proven either way over {ev['n']} graded fills"


WIDE_WAIT_S = 20.0           # `max_spread`: how far into a window a wide book may still close up


def _tight_mid(book: dict) -> Optional[float]:
    """The YES mid of a two-sided book no wider than the breakaway rule was
    tested on, else None."""
    yb, nb = book.get("yes_bid"), book.get("no_bid")
    if yb is None or nb is None or yb <= 0 or nb <= 0 or not 0 < 1.0 - nb - yb <= BREAK_SPREAD + 1e-9:
        return None
    return (yb + 1.0 - nb) / 2.0


def _arm(row: dict) -> str:
    return (row.get("raw") or {}).get("arm") or arm_of(row.get("grp"))


def _refused(exc: Exception) -> bool:
    """Is this the venue's rate limit (HTTP 429)?"""
    resp = getattr(exc, "response", None)
    return resp is not None and getattr(resp, "status_code", None) == 429


class NoWindow(Exception):
    """The venue has no market for a window of this series: the series is not running."""


class NotReady(Exception):
    """The venue adapter cannot answer yet (no live book, a price still to be read): asked again next pass, never guessed."""


class NotUpDown(Exception):
    """The window is not the one contract this rule trades (one binary Up/Down market on the
    quarter-hour grid). The series is skipped and reported; nothing is ordered."""


def _ts(s: Any) -> Optional[int]:
    try:
        return int(datetime.fromisoformat(str(s).replace("Z", "+00:00")).timestamp())
    except (TypeError, ValueError):
        return None


_STAMP = re.compile(r"^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(?:\.(\d+))?(Z|[+-]\d\d:\d\d)?$")


def _tsf(s: Any) -> Optional[float]:
    """A venue stamp with its fraction. Kalshi drops trailing zeros
    ("...:04.4775Z"), which Python 3.10's fromisoformat refuses."""
    m = _STAMP.match(str(s))
    if not m:
        return None
    zone = "+00:00" if m.group(3) in (None, "Z") else m.group(3)
    return datetime.fromisoformat(m.group(1) + zone).timestamp() + (float("0." + m.group(2)) if m.group(2) else 0.0)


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


def event_for(series: str, close_ts: int) -> str:
    """The event ticker of the window closing at `close_ts`: the series and
    the close in US Eastern time (KXEURUSD15M-26DEC220315 closes 03:15 ET).
    Every 15-minute series names its events this way; the market ticker
    adds a part that differs by series."""
    from zoneinfo import ZoneInfo
    t = datetime.fromtimestamp(close_ts, ZoneInfo("America/New_York"))
    return f"{series}-{t:%y}{_MON[t.month - 1]}{t:%d}{t:%H%M}"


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
        self.signed_reads = 0

    def _get(self, path: str, params: Optional[dict] = None) -> dict:
        """One attempt, no backoff: a refused read is retried by the next
        tick, never by sleeping inside this one. Public reads are metered per
        IP address, which this box shares with other readers; when that
        budget refuses one (429), the same read is sent once signed, which
        Kalshi charges to the account's own read budget instead (docs: rate
        limits). Only when the keys are for the exchange being read."""
        import httpx
        try:
            return self.reader._request_once("GET", f"{self.root}{path}", params=params) or {}
        except httpx.HTTPStatusError as exc:
            refused = exc.response is not None and exc.response.status_code == 429
            if not refused or not self._can_sign():
                raise
        self.signed_reads += 1
        return self.reader._request_once("GET", f"{self.root}{path}", params=params, auth=True) or {}

    def _can_sign(self) -> bool:
        r, t = self.reader, self.trader
        return bool(getattr(r, "api_key_id", None) and getattr(r, "private_key_path", None)
                    and getattr(t, "base", None) == getattr(r, "base", ""))

    @staticmethod
    def _row(m: dict) -> dict:
        close = _ts(m.get("close_time"))
        # when the result became readable: Kalshi stamps the settlement, then rewrites the market a
        # fraction of a second later (BTC: settled +3.9 s, rewritten +4.25 s, 2026-12-22)
        stamps = [t for t in (_tsf(m.get("settlement_ts")), _tsf(m.get("updated_time"))) if t is not None]
        idx = m.get("exchange_index")
        lags = [t - close for t in stamps if close is not None and 0 < t - close < 120]
        return {"ticker": m.get("ticker"), "open_ts": _ts(m.get("open_time")),
                "close_ts": close, "status": m.get("status"),
                "result": (m.get("result") or "").lower() or None,
                "lag_s": round(max(lags), 2) if lags else None, "index": None if idx is None else int(idx)}

    def window(self, series: str, close_ts: int) -> Optional[dict]:
        """The Up/Down market of the window closing at `close_ts`, read by
        its event (edge-cached 5 s, like one market's page). None when the
        venue has no such event. `NotUpDown` when the event is not one
        binary market on the quarter-hour grid."""
        from sportsbot.exchanges.kalshi import KalshiClientError
        try:
            data = self._get(f"/events/{event_for(series, close_ts)}", {"with_nested_markets": "true"})
        except KalshiClientError as exc:
            if exc.response is not None and exc.response.status_code == 404:
                return None
            raise
        markets = data.get("markets") or (data.get("event") or {}).get("markets") or []
        if not markets:
            return None
        m = markets[0]
        row = self._row(m)
        if len(markets) != 1 or str(m.get("market_type") or "binary") != "binary" \
                or not str(m.get("ticker") or "").startswith(series + "-") \
                or row["close_ts"] != close_ts or row["open_ts"] != close_ts - WINDOW_S:
            raise NotUpDown(f"{series}: {len(markets)} market(s), type {m.get('market_type')}, "
                            f"open {m.get('open_time')} close {m.get('close_time')}")
        return row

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
        if m is None or m["status"] not in SETTLED:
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

    def fifteen_minute_series(self) -> list[dict]:
        """Every 15-minute series Kalshi lists in the categories it files
        them under, whatever the contract. Three large reads (the whole
        series list is 23 MB): hourly at most."""
        out = []
        for cat in CATEGORIES:
            data = self._get("/series", {"category": cat})
            out += [{"ticker": s.get("ticker"), "title": s.get("title"), "category": cat,
                     "fee_type": s.get("fee_type")} for s in data.get("series", []) or []
                    if s.get("frequency") == "fifteen_min" and s.get("ticker")]
        return out

    def trades(self, ticker: str, since: float, until: float) -> list[dict]:
        from sportsbot.exchanges.kalshi import trade_taker_side
        data = self._get("/markets/trades", {"ticker": ticker, "min_ts": int(since),
                                             "max_ts": int(until) + 1, "limit": 1000})
        return [{"yes_price": _f(t.get("yes_price_dollars")), "size": _f(t.get("count_fp")),
                 "taker": trade_taker_side(t)} for t in data.get("trades", []) or []]

    def settled_since(self, series: str, since: int) -> list[dict]:
        """Finished windows closing at or after `since` (three days of one series is under 300)."""
        data = self._get("/markets", {"series_ticker": series, "status": "settled", "limit": 1000,
                                      "min_close_ts": int(since)})
        return [self._row(m) for m in data.get("markets", []) or []]

    def candles(self, tickers: list[str], start: int, end: int) -> dict[str, list[dict]]:
        """One-minute quotes of several markets in one read."""
        if not tickers:
            return {}
        data = self._get("/markets/candlesticks", {"market_tickers": ",".join(tickers), "start_ts": int(start),
                                                   "end_ts": int(end), "period_interval": 1})
        return {str(m["market_ticker"]): m.get("candlesticks") or [] for m in data.get("markets") or []}

    # ------------------------------------------------------------ trading
    def take(self, ticker: str, side: str, price: float, size: float, client_id: str, reduce_only: bool) -> Order:
        """Buy `side` now at `price` or better, or not at all. Buying the
        other side of a holding is how Kalshi sells it; `reduce_only` makes
        the venue itself cap that at what the account holds."""
        order = Order(client_id=client_id, market_id=ticker, side=Side.YES if side == "yes" else Side.NO,
                      price=price, size=size, order_type=OrderType.IOC, reduce_only=reduce_only)
        return self.trader.place_order(order)

    def place(self, ticker: str, side: str, price: float, size: float, expires_ts: int,
              client_id: str) -> Order:
        order = Order(client_id=client_id, market_id=ticker,
                      side=Side.YES if side == "yes" else Side.NO, price=price, size=size,
                      order_type=OrderType.LIMIT_GTD, post_only=True,
                      expires_at=datetime.fromtimestamp(expires_ts, timezone.utc))
        return self.trader.place_order(order)

    # One signed attempt each, raising on failure: the loop's next pass is the retry (the client's own
    # retries sleep up to 15 s inside a one-second loop), and "could not read" is never "nothing there".
    def _signed(self, method: str, path: str, params: Optional[dict] = None) -> dict:
        return self.trader._request_once(method, f"{self.root}{path}", params=params, auth=True) or {}

    def order(self, order_id: str) -> Optional[Order]:
        o = self._signed("GET", f"/portfolio/orders/{order_id}").get("order")
        return self.trader._parse_order(o) if o else None

    def find(self, ticker: str, client_id: str) -> Optional[Order]:
        """The order this sleeve sent under `client_id`, or None when the
        venue has none: how a lost answer to an order is settled."""
        rows = self._signed("GET", "/portfolio/orders", {"ticker": ticker, "limit": 100}).get("orders") or []
        o = next((o for o in rows if o.get("client_order_id") == client_id), None)
        return self.trader._parse_order(o) if o else None

    def fill_time(self, order_id: str) -> Optional[float]:
        """The venue's own time of the order's first fill."""
        rows = self._signed("GET", "/portfolio/fills", {"order_id": order_id, "limit": 100}).get("fills") or []
        ts = [t for t in (_tsf(r.get("created_time")) for r in rows) if t is not None]
        return min(ts) if ts else None

    def net_by_order(self, ticker: str) -> dict[str, float]:
        """{order id: net contracts filled, YES positive} for every fill this
        account has in one market, whoever placed the order."""
        out: dict[str, float] = {}
        params: dict[str, Any] = {"ticker": ticker, "limit": 200}
        for _ in range(10):
            data = self._signed("GET", "/portfolio/fills", params)
            for r in data.get("fills") or []:
                qty, side = _f(r.get("count_fp")), r.get("outcome_side")
                if qty is None or side not in ("yes", "no") or not r.get("order_id"):
                    raise RuntimeError("a fill without a count, a side or an order id")
                oid = str(r["order_id"])
                out[oid] = out.get(oid, 0.0) + (qty if side == "yes" else -qty)
            if not data.get("cursor"):
                return out
            params["cursor"] = data["cursor"]
        raise RuntimeError("fills: too many pages")

    def cancel(self, order_id: str, ticker: str) -> bool:
        try:
            self._signed("DELETE", f"/portfolio/events/orders/{order_id}", {"market_ticker": ticker})
            return True
        except Exception as exc:                           # noqa: BLE001 — the order read that follows decides
            log.info("cancel %s: %s", order_id, exc)
            return False

    def positions(self) -> dict[str, float]:
        out: dict[str, float] = {}
        params: dict[str, Any] = {"limit": 200}
        for _ in range(20):
            data = self._signed("GET", "/portfolio/positions", params)
            for p in data.get("market_positions") or []:
                qty = _f(p.get("position_fp") if p.get("position_fp") not in (None, "") else p.get("position"))
                if qty:
                    out[str(p.get("ticker"))] = qty
            if not data.get("cursor"):
                return out
            params["cursor"] = data["cursor"]
        raise RuntimeError("positions: too many pages")

    def balance(self) -> float:
        return self.trader.get_balance()

    def cash_by_index(self) -> dict[int, float]:
        """Dollars on each Kalshi exchange index. An order spends only the
        cash on its market's index, and an API order is never topped up from
        another (docs: exchange sharding): crypto and commodities are index
        2, currencies and rates index 0. The total says nothing about either."""
        rows = self._signed("GET", "/portfolio/balance").get("balance_breakdown") or []
        return {int(r["exchange_index"]): float(_f(r.get("balance")) or 0.0) for r in rows
                if r.get("exchange_index") is not None}


class Crypto15Sleeve:
    name = "crypto15"
    CID = "c15"
    FLOOR_TOP_MAX, WINDOW_USD_MAX = FLOOR_TOP_MAX, WINDOW_USD_MAX
    LEAN_MAX, LEAN_STOP_MAX = 0.50, 10.0                   # the operator's dollars a bet, and lost, for arm `lean`
    CASH_AT, CASH_FIX = "Kalshi", "Move cash at kalshi.com/account/exchange-indexes"

    def __init__(self, cfg: dict, store: SleeveStore, venue, guard: Optional[Guard] = None) -> None:
        self.cfg = cfg
        self.store = store
        self.venue = venue
        self.series = tuple(cfg.get("series") or DEFAULT_SERIES)
        self.stake = float(cfg.get("stake_usd", 1.0))
        if not (STAKE_RANGE[0] <= self.stake <= STAKE_RANGE[1]):
            raise ValueError(f"stake_usd {self.stake} outside the registered ${STAKE_RANGE[0]:.0f}-"
                             f"${STAKE_RANGE[1]:.0f} range; sizes change only by a new amendment")
        # Operator, 2026-12-22: "do not skip any 15 min intervals ... if little to no confidence always do
        # minimum bet". A window whose run is shorter than the registered three gets the same order (a
        # post-only bid against the last window's direction) at this small fixed cost, tagged arm
        # `explore`: data only, never counted with the registered arm. 0 switches it off.
        self.explore = float(cfg.get("explore_stake_usd", 0.0))
        self.explore_max = float(cfg.get("explore_max_usd", self.explore))
        if not 0.0 <= self.explore <= self.explore_max <= SMALL_MAX:
            raise ValueError(f"explore_stake_usd is $0 up to explore_max_usd, itself at most ${SMALL_MAX:.2f}")
        # Only the registered coins may bet over $1; every other market is capped until its own record earns more.
        self.streaks = bool(cfg.get("streaks", True))      # both only ever take bets away; Kalshi sets neither
        self.max_spread = None if cfg.get("max_spread") is None else float(cfg["max_spread"])
        self.wide_stake = float(cfg.get("wide_stake_usd", min(self.stake, SMALL_MAX)))
        if not 0.0 < self.wide_stake <= SMALL_MAX:
            raise ValueError(f"wide_stake_usd is at most ${SMALL_MAX:.2f}")
        self.x55, self.x75 = float(cfg.get("win_x_55", 1.0)), float(cfg.get("win_x_75", 1.0))
        if not (1.0 <= self.x55 <= WIN_X55_MAX and self.x55 <= self.x75 <= WIN_X75_MAX):
            raise ValueError(f"win_x_55 is at most {WIN_X55_MAX} and win_x_75 at most {WIN_X75_MAX}, never under 1 "
                             "(docs/COIN_WIN_RATE_SIZING_2026-12-23.md)")
        self._conf: dict[int, tuple] = {}                # run length -> (dollars, why, evidence)
        self._conf_at = 0.0
        self._market_ev: dict[str, dict] = {}            # market -> its own 60 s record, for its own size
        self._marks: dict[int, Optional[float]] = {}     # position id -> its 60 s markout, once final
        # Operator, 2026-12-22: the arms outside the registered test (`wide15`, `explore`) get their own
        # smaller stop inside the sleeve's own, so they cannot end the registered coin test early. $20, then
        # "$15 more" the same evening: $35.
        self.arm_x = {"breakaway": float(cfg.get("breakaway_x", 1.0)), "wide15": float(cfg.get("wide_x", 1.0))}
        if not (0.0 < self.arm_x["breakaway"] <= BREAK_X_MAX and 0.0 < self.arm_x["wide15"] <= WIDE_X_MAX):
            raise ValueError(f"breakaway_x is at most {BREAK_X_MAX} and wide_x at most {WIDE_X_MAX}, both above 0")
        self.coin_x = {str(k): float(v) for k, v in (cfg.get("coin_x") or {}).items()}
        if set(self.coin_x) - set(COIN_X_COINS) or not all(0.0 < v <= COIN_X_MAX for v in self.coin_x.values()):
            raise ValueError(f"coin_x is at most {COIN_X_MAX}, and only for {', '.join(COIN_X_COINS)}")
        self.floor_usd, self.floor_win = float(cfg.get("floor_usd", 0.0)), float(cfg.get("floor_win", FLOOR_WIN_MIN))
        if not (0.0 <= self.floor_usd <= FLOOR_USD_MAX and FLOOR_WIN_MIN <= self.floor_win < 1.0):
            raise ValueError(f"floor_usd is at most ${FLOOR_USD_MAX}, for a win rate over {FLOOR_WIN_MIN:.0%} or more")
        self.floor_top, self.floor_top_win = float(cfg.get("floor_top_usd", 0.0)), float(cfg.get("floor_top_win", FLOOR_TOP_WIN_MIN))
        if not (0.0 <= self.floor_top <= self.FLOOR_TOP_MAX and FLOOR_TOP_WIN_MIN <= self.floor_top_win < 1.0):
            raise ValueError(f"floor_top_usd is at most ${self.FLOOR_TOP_MAX}, for a win rate over {FLOOR_TOP_WIN_MIN:.0%} or more")
        self.window_usd = None if cfg.get("window_usd") is None else float(cfg["window_usd"])     # None: no such cap
        if self.window_usd is not None and not 0.0 < self.window_usd <= self.WINDOW_USD_MAX:
            raise ValueError(f"window_usd is more than 0 and at most ${self.WINDOW_USD_MAX:.0f}")
        self.wide_stop = float(cfg.get("wide_stop_usd", 20.0))
        if not 0 < self.wide_stop <= WIDE_STOP_MAX:
            raise ValueError(f"wide_stop_usd above the agreed ${WIDE_STOP_MAX:.0f}")
        self.learn = bool(cfg.get("learn_exits", False))
        self.table = ExitTable.load(store.get_kv("exit_table") or (_seed_table(cfg.get("learn_seed")) if self.learn
                                                                   else None))
        if self.learn and self.table.upto and not store.get_kv("exit_table"):
            store.set_kv("exit_table", self.table.dump())  # the status page reads it from here
        self._feed: Any = None
        self._ungraded: Optional[list[int]] = None       # sold positions whose window's result is still to be read
        if set(self.series) - set(DEFAULT_SERIES):
            raise ValueError(f"series never registered: {sorted(set(self.series) - set(DEFAULT_SERIES))}")
        self.min_streak = int(cfg.get("min_streak", 3))
        if self.min_streak < 3:
            raise ValueError("min_streak below the registered 3")
        if float(cfg.get("stop_usd", 50.0)) > STOP_MAX:
            raise ValueError(f"stop_usd above the agreed ${STOP_MAX:.0f}")
        if float(cfg.get("cancel_after_s", 120)) != 120 or not 0 < float(cfg.get("latest_entry_s", 110)) < 120:
            raise ValueError("the registered cancel is two minutes into the window; it changes only by an amendment")
        self.cancel_after = float(cfg.get("cancel_after_s", 120))
        self.latest_entry = float(cfg.get("latest_entry_s", 110))     # leave the order time to rest
        # A window's result is readable 4.3 s (coins) to 24 s (the rest) after its close (2026-12-22).
        # Asking sooner is worse than useless: the venue's edge cache then holds the unsettled answer
        # for 5 s. Each series is first asked just after the slowest of its last few settlements
        # (`_ask_at`, from the venue's own stamps); `first_read_s` is the floor, and the time used
        # for a series with no settled window to learn from.
        self.first_read = float(cfg.get("first_read_s", 5.0))
        self.book_log_s = float(cfg.get("book_log_s", 300))
        self.min_size = float(cfg.get("min_contracts", 0.01))
        self.poll_s = float(cfg.get("order_poll_s", 1.0))
        self.guard = guard or Guard(self.name, store, str(cfg.get("mode", "paper")),
                                    float(cfg.get("stop_usd", 50.0)))
        # `other15`: every market that is not a coin, on paper only and for the record, so no loss limit ends it.
        self.brk_gap = float(cfg.get("breakaway_gap", 0.0))                # 0 = off
        self.record_only = bool(cfg.get("record_only", False))
        # The paper run compares its own coins with BTC, ETH and SOL without betting on those three; it names the
        # coins that follow this rule, and their windows with no run of three are left to it, as in the live run.
        self.brk_series = tuple(cfg.get("breakaway_series") or (self.series if self.brk_gap else ()))
        if self.brk_gap and (not 0.20 <= self.brk_gap <= 1.0 or not set(self.brk_series) <= set(self.series) or not
                             (self.record_only or set(REGISTERED) <= set(self.series))):
            raise ValueError("breakaway_gap is 0.20 or more (docs/COIN_BREAKAWAY_2026-12-23.md) and needs BTC, ETH and SOL")
        if cfg.get("breakaway_series") and not self.brk_gap:
            raise ValueError("breakaway_series needs breakaway_gap")
        self._brk_at: tuple = (0, 0)
        self.lean_series = tuple(cfg.get("lean_series") or ())             # empty = off
        self.lean_usd = float(cfg.get("lean_usd", self.LEAN_MAX))
        self.lean_stop = float(cfg.get("lean_stop_usd", self.LEAN_STOP_MAX))
        if not set(self.lean_series) <= set(LEAN_COINS) & set(self.brk_series):
            raise ValueError("lean_series is BTC and SOL only (operator, 2026-12-27) and needs breakaway_gap")
        if not (0.0 < self.lean_usd <= self.LEAN_MAX and 0.0 < self.lean_stop <= self.LEAN_STOP_MAX):
            raise ValueError(f"lean_usd is at most ${self.LEAN_MAX:.2f} and lean_stop_usd at most ${self.LEAN_STOP_MAX:.0f}")
        self._no_run: dict[str, int] = {}                # series -> the last window known to follow no run of three
        if self.record_only:
            self.name = "other15"
        if self.guard.mode == "live" and (self.record_only or set(self.series) - set(COINS)):
            raise ValueError("only the coin markets may take real orders; the others are paper only (other15): "
                             f"{sorted(set(self.series) - set(COINS))}")
        self.mode = self.guard.mode
        self._fee_types: dict[str, Optional[str]] = {}
        self._results: dict[str, dict[int, str]] = {}    # series -> {close_ts: "yes" | "no"}
        self._next: dict[str, float] = {}                # throttles, by name
        self._conf_saved = 0.0
        self._mismatch_seen: Optional[str] = None
        self._asked: dict[str, int] = {}                 # idle series -> the window it was last asked about
        self._tried: dict[str, tuple] = {}               # series -> (window, what it was waiting for)
        self._idle: set[str] = set(store.get_kv("series_idle") or []) & set(self.series)
        self._skip: dict[str, str] = {}                  # series whose window is not this contract -> why
        self._lags: dict[str, list[float]] = {k: [float(x) for x in v][-LAGS_KEPT:] for k, v in
                                              (store.get_kv("settle_lags") or {}).items()}
        self._refused = {"w": 0, "n": 0}                 # reads the venue refused (429) in the current window
        self._n_resting = 0
        self._real_clock = False
        self._index: dict[str, int] = {}                 # series -> the exchange index its cash comes from
        self._hand_said: dict[str, float] = {}           # market -> the operator's own contracts, last logged
        self._by_hand: set[str] = set()                  # markets the operator holds and this book never traded
        self._minute: dict[int, int] = {}                # position id -> the last minute logged for it
        self._peer_at: tuple = (0, 0)
        self._peer_mids: dict[str, Optional[float]] = {}
        self._seeded: dict[str, int] = {}                # series -> the window its history was last read in
        self._book_logs: dict[str, dict] = {}            # ticker -> {"t0", "until", "last"}
        for pos in store.positions(self.mode, open_only=True):   # resume a fill's book log after a restart
            t0 = float(pos["opened"])
            self._book_logs[pos["market"]] = {"t0": t0, "until": t0 + self.book_log_s, "last": 0.0}

    # ------------------------------------------------------------------ util
    # What another venue under the same rule (`coins_us.py`) answers for itself.
    def _ticker(self, series: str, close_ts: int) -> str:
        return ticker_for(series, close_ts)

    def _mine(self, ticker: str, now: float) -> bool:
        """Is this venue position in a market of this test?"""
        return any(ticker.startswith(ser + "-") for ser in DEFAULT_SERIES)

    def _wide_size(self, now: float, series: str) -> float:
        """The other coins' size after a run of three: by what these fills have done, up to the cap."""
        return min(self.wide_stake, self.explore_size(3, now, series)[0]) if self.learn else self.wide_stake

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
        """One pass. Left to itself the clock is read again for each part:
        with dozens of series a pass takes seconds, and an order's time must
        be its own, not the pass's. A caller's `now` (tests) is used as given."""
        clock = time.time if now is None else (lambda: now)
        self._real_clock = now is None
        if self._refused["n"] and self._refused["w"] != int(clock() // WINDOW_S) * WINDOW_S:
            self._flush_refused()
        self._orders(clock())
        for series in self.series:
            try:
                self._entry(series, clock())
            except NotReady as exc:
                self._tried[series] = (int(clock() // WINDOW_S) * WINDOW_S, str(exc))
            except Exception as exc:                       # noqa: BLE001
                if _refused(exc):
                    self._read_refused(series, clock())
                    continue
                log.exception("%s entry step failed", series)
                self.store.log("error", series=series, where="entry", err=repr(exc)[:300])
        try:
            self._breakaway(clock())
        except Exception as exc:                           # noqa: BLE001
            log.exception("breakaway step failed")
            self.store.log("error", where="breakaway", err=repr(exc)[:300])
        self._log_books(clock())
        self._log_minutes(clock())
        self._check_cash(clock())
        if (self.explore_max > self.explore or self.learn) and clock() % WINDOW_S >= 300 and self._due("confidence", clock(), 600.0):
            self.explore_size(3 if self.learn else 1, clock())                  # refreshed between windows, not when an order needs it
        if self._conf and self._conf_saved != self._conf_at:
            self._conf_saved = self._conf_at
            self.store.set_kv("explore_size", {f"run_of_{r}": {"usd": c[0], "why": c[1], **c[2]}
                                               for r, c in self._conf.items()})
        if self.brk_gap and clock() % WINDOW_S >= 300 and self._due("break_size", clock(), 600.0):
            b = self.break_size()
            self.store.set_kv("break_size", {"usd": b[0], "why": b[1], **b[2]})
            self.store.set_kv("arm_x", self.arm_x)
            self.store.set_kv("coin_x", self.coin_x)
        if self.x75 > 1.0 and clock() % WINDOW_S >= 300 and self._due("win_size", clock(), 600.0):
            self._save_win_sizes(clock())
        self._settle(clock())
        self._grade(clock())
        self._reconcile(clock())
        self._coverage(clock())
        self._learn(clock())

    # ---------------------------------------------------------------- streak
    def _read_refused(self, series: str, now: float) -> None:
        """The venue refused a read (429, and the signed retry too, or no key
        to sign with). The series is left alone for a few seconds; one row a
        window says how many, not one row a read."""
        self._next[f"entry:{series}"] = now + REFUSED_WAIT_S
        w = int(now // WINDOW_S) * WINDOW_S
        if self._refused["w"] != w:
            self._flush_refused()
            self._refused = {"w": w, "n": 0}
        self._refused["n"] += 1

    def _flush_refused(self) -> None:
        if self._refused["n"]:
            self.store.log("refused", ts=self._refused["w"] + WINDOW_S, window_open=iso(self._refused["w"]),
                           reads_refused=self._refused["n"], signed_reads=getattr(self.venue, "signed_reads", None))
            log.warning("[%s] the venue refused %d reads in the window opening %s (rate limit)", self.mode,
                        self._refused["n"], iso(self._refused["w"]))
        self._refused = {"w": self._refused["w"], "n": 0}

    def _note_lag(self, series: str, row: dict) -> None:
        lag = row.get("lag_s")
        if lag is None:
            return
        got = self._lags.setdefault(series, [])
        got.append(float(lag))
        del got[:-LAGS_KEPT]

    def _ask_at(self, series: str) -> float:
        """Seconds into a window at which the one before it is first asked for."""
        got = self._lags.get(series)
        return max(self.first_read, max(got) + LAG_MARGIN_S) if got else self.first_read

    def _seed(self, series: str, w: int, now: float) -> None:
        """The windows before `w`, and how long each took to settle, from the
        venue's list (edge-cached 15 s: fine for history, not for `w`). Read
        when a recent window is missing (a window the sleeve could not read
        in time must not shorten later streaks) or the series' settlement
        delay is not known yet, at most every 20 s."""
        known = self._results.setdefault(series, {})
        gap = any(t not in known for t in (w - WINDOW_S, w - 2 * WINDOW_S))
        learn = series not in self._lags
        if not (gap or learn) or self._seeded.get(series) == w or not self._due(f"seed:{series}", now, 20.0):
            return
        rows = [m for m in self.venue.settled(series) if m.get("result") in ("yes", "no") and m.get("close_ts")]
        self._seeded[series] = w                           # once a window; a read that failed is tried again
        for m in sorted(rows, key=lambda m: m["close_ts"]):
            known.setdefault(m["close_ts"], m["result"])
            if learn:
                self._note_lag(series, m)
        if learn and series in self._lags:
            self.store.set_kv("settle_lags", self._lags)

    def _streak(self, series: str, w: int, now: float) -> tuple[int, Optional[str]]:
        """Streak ending with the window that closed at `w`, from Kalshi's
        own settlements: each closed window is read directly, by its event
        (its result is readable 4 to 24 s after the close), and the venue's
        list fills in the windows before it (`_seed`). (0, None) until that
        window's result is published; `NoWindow` when the venue has no such
        window."""
        known = self._results.setdefault(series, {})
        if w not in known:
            m = self.venue.window(series, w)
            if m is None:
                raise NoWindow(series)
            if m["status"] not in SETTLED or m["result"] not in ("yes", "no"):
                return 0, None
            known[w] = m["result"]
            self._note_lag(series, m)
            self.store.set_kv("settle_lags", self._lags)
        self._seed(series, w, now)
        if self._seeded.get(series) != w and any(t not in known for t in (w - WINDOW_S, w - 2 * WINDOW_S)):
            return 0, None                                 # the windows before it could not be read: not a run of one
        for old_ts in [t for t in known if t < w - 40 * WINDOW_S]:
            known.pop(old_ts)
        return streak([{"close_ts": t, "result": r} for t, r in known.items()], w)

    # ----------------------------------------------------------------- entry
    def _entry(self, series: str, now: float) -> None:
        w = int(now // WINDOW_S) * WINDOW_S
        if series in self._skip:
            return
        if series in self._idle:
            return self._wake(series, w, now)
        if self._decided(series) >= w:
            return
        if now - w > self.latest_entry:
            tried = self._tried.pop(series, None)
            if tried and tried[0] == w:                    # asked in time and never answered: a window missed
                self._decide(series, w, tried[1], waited_s=round(now - w, 1))
            return
        if now - w < 1.0:
            return
        self._seed(series, w, now)                         # history and the settlement delay, before the first ask
        if now - w < self._ask_at(series) or not self._due(f"entry:{series}", now, 1.0):
            return
        self._tried[series] = (w, "no_result_in_time")
        try:
            n, direction = self._streak(series, w, now)
        except NoWindow:
            self._tried.pop(series, None)
            return self._running(series, False, now)       # asked again once a window, away from the open
        except NotUpDown as exc:
            self._tried.pop(series, None)
            return self._not_this_contract(series, exc, now)
        if direction is None:
            return                                         # settlement not published yet: ask again
        arm = arm_of(series)
        stake = self.stake if arm == "t967" else self._wide_size(now, series)
        stake = self.bet_usd(series, arm, stake)
        if n < self.min_streak:
            self._no_run[series] = w
            if not self.explore or (self.record_only and series in self.brk_series):
                return self._decide(series, w, "no_streak", streak=n, direction=direction)
            stake, arm = self.explore_size(n, now, series)[0], "explore"
        elif not self.streaks:                             # and no other bet in a window that had a run
            self.store.set_kv(f"brk:{series}", w)
            return self._decide(series, w, "streaks_off", streak=n, direction=direction)
        blocked = self.guard.blocked()
        if blocked:
            return self._decide(series, w, "blocked", reason=blocked, streak=n, direction=direction)
        self._tried[series] = (w, "market_not_open_in_time")
        try:
            market = self.venue.window(series, w + WINDOW_S)
        except NotUpDown as exc:
            self._tried.pop(series, None)
            return self._not_this_contract(series, exc, now)
        if market is None:                                 # no next window: the session is over
            self._tried.pop(series, None)
            self._decide(series, w, "no_market", streak=n, direction=direction)
            return self._running(series, False, now)
        if market["open_ts"] != w or market["status"] not in ("active", "open"):
            return                                         # the new window's market is not open yet
        ticker = market["ticker"]
        if market.get("index") is not None:
            self._index[series] = market["index"]
        book = self.venue.book(ticker)
        side = "no" if direction == "yes" else "yes"       # the reversal side
        other = "yes" if side == "no" else "no"
        bid, opp = book.get(f"{side}_bid"), book.get(f"{other}_bid")
        base = {"ticker": ticker, "streak": n, "direction": direction, "side": side, "book": book, "arm": arm}
        if bid is None or bid <= 0:
            return self._decide(series, w, "no_bid", **base)
        if opp is not None and bid + opp >= 1.0 - 1e-9:
            return self._decide(series, w, "crossed_book", **base)
        if self.max_spread is not None and (opp is None or 1.0 - opp - bid > self.max_spread + 1e-9):
            self._tried[series] = (w, "wide_book")         # looked at again each second, then skipped and counted
            return self._decide(series, w, "wide_book", **base) if now - w > WIDE_WAIT_S else None
        size = math.floor(stake / bid * 100 + 1e-9) / 100
        cost = round(size * bid, 4)
        if size < self.min_size:
            return self._decide(series, w, "too_small", **base)
        if any(p["market"] == ticker for p in self.store.positions(self.mode, open_only=True)) or \
                any(o["market"] == ticker for o in self.store.orders(self.mode)):
            return self._decide(series, w, "already_in_market", **base)
        if ticker in self._by_hand:                        # never bet on top of the operator's own position
            return self._decide(series, w, "held_by_hand", **base)
        if arm != "t967" and not self.record_only and not self._wide_room(cost):
            return self._decide(series, w, "wide_stopped", cost=cost, **base)
        if not self.record_only and not self.guard.room(cost):
            return self._decide(series, w, "no_room", cost=cost, **base)
        if not self.record_only and not self._window_room(w, cost):
            return self._decide(series, w, "window_full", cost=cost, **base)
        sent_at = time.time() if self._real_clock else now # the reads above take time: judge the clock at the send
        if sent_at - w > self.latest_entry:
            return self._decide(series, w, "too_late_to_rest", waited_s=round(sent_at - w, 1), **base)
        raw = {"streak": n, "direction": direction}
        action = self._send(series, w, ticker, side, bid, size, arm, w + self.cancel_after, now, book, raw)
        if action == "order":
            return self._decide(series, w, "order", price=bid, size=size, cost=cost, **base)
        self._decide(series, w, action, cost=cost, **base)

    def _send(self, series: str, w: int, ticker: str, side: str, bid: float, size: float, arm: str, deadline: float,
              now: float, book: dict, extra: dict) -> str:
        """Rest one post-only bid until `deadline`, and say what became of it:
        order, rejected, unconfirmed or paper_only. Every entry goes through here."""
        client_id = f"{self.CID}-{self.mode[0]}-{ticker}" + {"breakaway": "-b", "lean": "-n"}.get(arm, "")      # one order per market
        raw = {"series": series, "window_open": w, "window_close": w + WINDOW_S, **extra,
               "book": book, "deadline": deadline, "queue_ahead": book.get(f"{side}_bid_size"),
               "s_into_window": round(now - w, 2), "arm": arm}
        rec = dict(client_id=client_id, ts=now, mode=self.mode, market=ticker, grp=series, side=side,
                   purpose="entry", price=bid, size=size, filled=0.0, fill_price=None, fee=0.0,
                   status="resting", order_id=None, raw=raw)
        if self.mode == "live" and series not in COINS:    # checked again at the order itself: never a real one
            return "paper_only"
        if self.mode != "live":
            self.store.put_order(**rec)
            return "order"
        # The row goes in before the order goes out, so neither a crash nor a lost answer can leave an
        # order at the venue that this book does not know (and does not count against its stop).
        raw["unconfirmed"] = True
        self.store.put_order(**rec)
        t0 = time.time()
        o = self.venue.place(ticker, side, bid, size, int(deadline), client_id)
        raw["placed_ms"] = round((time.time() - t0) * 1000)
        raw["response"] = (o.raw or {})
        self.guard.note_answer(o.raw)
        if not o.order_id and ((o.raw or {}).get("unknown") or o.status != OrderStatus.REJECTED):
            self.store.put_order(**rec)                    # may be live: `_one_order` finds it by client id
            self.store.log("unconfirmed", market=ticker, ts=now, err=(o.raw or {}).get("error"))
            return "unconfirmed"
        raw.pop("unconfirmed")
        if o.status == OrderStatus.REJECTED or not o.order_id:
            rec.update(status="rejected")
            self.store.put_order(**rec)
            return "rejected"
        rec.update(order_id=o.order_id)
        self.store.put_order(**rec)
        if o.filled > 0:
            self._book_fill(rec, o.filled, now)
        return "order"

    # ------------------------------------------------------------- breakaway
    def _breakaway(self, now: float) -> None:
        """Windows with no run of three (docs/COIN_BREAKAWAY_2026-12-23.md):
        two, three and four minutes in, the first time a coin's price of "up"
        stands `gap` or more away from the average of BTC, ETH and SOL (of the
        other two, for one of those), rest a post-only bid on the side it broke
        away to, for two minutes. No fee; held to the end. One order a coin a
        window, and none where this window already has an order.
        Arm `lean`: on `lean_series`, at the last of those looks and only when
        no such gap has come, the same bid on the side the coin leans to,
        however little. Never where the run is three or longer, or unknown."""
        w = int(now // WINDOW_S) * WINDOW_S
        minute = int((now - w) // 60)
        if not self.brk_gap or minute not in BREAK_MINUTES or now - w - 60 * minute > BREAK_LATE_S \
                or self._brk_at == (w, minute) or not self._due("breakaway", now, 1.0):
            return
        todo = [c for c in self.brk_series if c not in self._idle and c not in self._skip
                and int(self.store.get_kv(f"brk:{c}", 0)) < w]
        if not todo:
            return
        # Every book of one look is read in the same pass. The venue refuses a read now and then (its rate
        # limit): while one is missing the look is taken again a second later, until it is too late in the minute.
        books: dict[str, dict] = {}
        want = tuple(dict.fromkeys(REGISTERED + tuple(todo)))
        for c in want:
            try:
                books[c] = self.venue.book(self._ticker(c, w + WINDOW_S))
            except Exception as exc:                       # noqa: BLE001 — an unread book is no signal
                log.info("breakaway: %s unread: %r", c, exc)
        if len(books) == len(want):
            self._brk_at = (w, minute)
        mids = {c: _tight_mid(b) for c, b in books.items()}
        for c in todo:
            anchors = [mids.get(x) for x in REGISTERED if x != c]
            if mids.get(c) is None or any(a is None for a in anchors):
                continue
            gap = mids[c] - sum(anchors) / len(anchors)
            if abs(gap) + 1e-9 >= self.brk_gap:
                self._break_order(c, w, minute, gap, books[c], now)
            elif c in self.lean_series and minute == BREAK_MINUTES[-1] and self._no_run.get(c) == w and abs(gap) > 1e-9:
                self._break_order(c, w, minute, gap, books[c], now, "lean")

    def _break_order(self, series: str, w: int, minute: int, gap: float, book: dict, now: float, arm: str = "breakaway") -> None:
        side, other = ("yes", "no") if gap > 0 else ("no", "yes")
        bid, ticker = float(book[f"{side}_bid"]), self._ticker(series, w + WINDOW_S)
        ask = 1.0 - float(book[f"{other}_bid"])
        if not BREAK_ASK[0] - 1e-9 <= ask <= BREAK_ASK[1] + 1e-9:
            return                                         # outside the tested prices: look again next minute
        self.store.set_kv(f"brk:{series}", w)
        if arm == "lean":                                  # one fixed size, whatever any record says
            dollars, ev = self.lean_usd, {"n": 0}
        else:
            dollars, _, ev = self.break_size()
            dollars = self.bet_usd(series, "breakaway", dollars)
        size = math.floor(dollars / bid * 100 + 1e-9) / 100
        cost = round(size * bid, 4)
        if any(o["market"] == ticker for o in self.store.orders(self.mode)) or \
                any(p["market"] == ticker for p in self.store.positions(self.mode, open_only=True)):
            action = "already_in_market"
        elif ticker in self._by_hand:
            action = "held_by_hand"
        elif self.guard.blocked():
            action = "blocked"
        elif ev["n"] >= BREAK_READ_OUT and ev["mean"] <= 0:
            action = "failed_its_read_out"
        elif size < self.min_size:
            action = "too_small"
        elif arm == "lean" and not self._lean_room(cost):
            action = "stopped"
        elif not self.record_only and not self._wide_room(cost):
            action = "wide_stopped"
        elif not self.record_only and not self.guard.room(cost):
            action = "no_room"
        elif not self.record_only and not self._window_room(w, cost):
            action = "window_full"
        else:
            at = time.time() if self._real_clock else now
            action = self._send(series, w, ticker, side, bid, size, arm, at + self.cancel_after, at, book,
                                {"gap": round(gap, 4), "minute": minute})
        self.store.log("decision", market=ticker, series=series, window_open=iso(w), action=f"{arm}_{action}",
                       mode=self.mode, gap=round(gap, 4), minute=minute, side=side, price=bid, cost=cost)
        log.info("[%s] %s %s %+.2f at minute %d: %s %s at %.3f", self.mode, series, arm, gap, minute, action, side, bid)

    def break_size(self) -> tuple[float, str, dict]:
        """$0.50, and up to the cap only as this rule's own finished bets prove
        it: judged on results held to the end, which is what was tested."""
        rows, pnl = [], 0.0
        for p in self.store.positions(self.mode):
            if _arm(p) == "breakaway" and p["closed"] is not None and p["raw"].get("final") in ("yes", "no"):
                rows.append((p["raw"].get("window_close"), (p["raw"]["final"] == p["side"]) - float(p["price"])))
                pnl += float(p["pnl"] or 0)
        m = clustered_mean(rows)
        ev = {"n": len(rows), "windows": m["clusters"] if m else 0, "mean": m["mean"] if m else None, "pnl": round(pnl, 4),
              "lo": None if m is None or m["se"] is None else m["mean"] - 1.645 * m["se"]}
        return (*confidence_size(1, ev, CONF_BASE[1], SMALL_MAX, "held to the end"), ev)

    def _full_stake(self, series: str) -> float:
        """The most one window can cost on this coin (it takes one order a
        window): `stake_usd` on the registered coins, `wide_stake_usd`
        everywhere else, times what its win rate, its kind of bet and the coin get."""
        arm = arm_of(series)
        most = self.bet_usd(series, arm, self.stake if arm == "t967" else self.wide_stake)
        if series in self.brk_series:
            most = max(most, self.bet_usd(series, "breakaway", self.break_size()[0]))
        return max(most, self.lean_usd) if series in self.lean_series else most

    def times(self, series: str, arm: str) -> float:
        """What multiplies a bet's plain size: the coin's win rate, the kind of bet, and the operator's coin list."""
        return self.win_x(series, arm)[0] * self.arm_x.get(arm, 1.0) * self.coin_x.get(series, 1.0)

    def bet_usd(self, series: str, arm: str, plain: float) -> float:
        """Dollars for one bet: its plain size times what applies, and at least `floor_usd` while this coin has won over
        `floor_win` of this kind of bet, `floor_top_usd` over `floor_top_win`. Read at every order: under a rate its
        minimum is gone on the next bet."""
        usd = plain * self.times(series, arm)
        _, won, n = self.win_x(series, arm)
        least = max([low for low, over in ((self.floor_usd, self.floor_win), (self.floor_top, self.floor_top_win))
                     if n and won / n > over + 1e-9], default=0.0)
        return max(usd, least * self.own_x(arm))

    def own_x(self, arm: str) -> float:
        """A cut on this venue's own losing record (Polymarket US only, coins_us.py)."""
        return 1.0

    def win_x(self, series: str, arm: str) -> tuple[float, int, int]:
        """(times the normal size, bets won, bets finished) for one coin and
        one kind of bet, from this book's own finished bets: over 55% won
        gives `win_x_55`, 75% or more gives `win_x_75`. The operator set no
        least number of bets. The rate is read at every order, so a coin that
        drops under a line is back at the smaller size on its next bet; a
        loss can only lower it. It says nothing about the next bet
        (docs/COIN_WIN_RATE_SIZING_2026-12-23.md): an instruction, not an edge."""
        if self.x75 <= 1.0:
            return 1.0, 0, 0
        won = n = 0
        for p in self.store.positions(self.mode):
            if p["closed"] is None or p["grp"] != series or _arm(p) != arm or p["raw"].get("switch_of"):
                continue
            final = p["raw"].get("final")                  # a bet sold early is judged by the window's result
            won += final == p["side"] if final in ("yes", "no") else float(p["pnl"] or 0) > 0
            n += 1
        if n and won / n >= WIN_75 - 1e-9:
            return self.x75, won, n
        return (self.x55 if n and won / n > WIN_55 + 1e-9 else 1.0), won, n

    def _save_win_sizes(self, now: float) -> None:
        out: dict[str, dict] = {}
        for s in self.series:
            for arm in (arm_of(s), "breakaway"):
                x, won, n = self.win_x(s, arm)
                if n:
                    plain = self.break_size()[0] if arm == "breakaway" else self.stake if arm == "t967" else self._wide_size(now, s)
                    out[f"{s} {arm}"] = {"won": won, "of": n, "pct": round(100 * won / n), "times": x,
                                         "usd": round(self.bet_usd(s, arm, plain), 2)}
        was = self.store.get_kv("win_sizes") or {}
        for k, v in out.items():
            if v["times"] != (was.get(k) or {}).get("times", 1.0):
                self.store.log("ladder", ts=now, stake=v["times"], why=f"{k}: won {v['won']} of {v['of']}", n=v["of"])
        self.store.set_kv("win_sizes", out)

    def explore_size(self, run: int, now: float, series: Optional[str] = None) -> tuple[float, str, dict]:
        """Dollars for an order in a window with no run of three, by
        confidence (operator, 2026-12-22: "size them $.1 - $1 based on
        confidence"). Confidence is what can be measured: how close the run
        is to the registered three, then how that group's OWN fills have
        done 60 s later. Never a model's opinion (that failed:
        docs/EDGE_BUCKETS_2026-12-21.md) and never larger after a loss."""
        run = min(max(int(run), 1), 3)
        if run < 3 and self.explore_max <= self.explore:
            return self.explore, "fixed", {}
        bounds = {r: (self.explore, self.explore_max) for r in (1, 2)} | {3: (min(CONF_BASE[3], self.wide_stake), self.wide_stake)}
        # Asked by an order (seconds into a window) this answers from memory; the pass between windows is what
        # reads the record again. Until 2026-12-22 only orders asked, so it was never read again after a start.
        if run not in self._conf or (now - self._conf_at >= 590 and now % WINDOW_S >= 300):
            self._conf_at = now                            # away from the open: the orders come first
            for r in [r for r in (1, 2, 3) if (r < 3 and self.explore_max > self.explore) or (r == 3 and self.learn)]:
                ev = self._explore_evidence(r, now)
                size, why = confidence_size(r, ev, *bounds[r])
                if r in self._conf and self._conf[r][0] != size:
                    self.store.log("ladder", ts=now, stake=size, why=f"run of {r}: {why}", n=ev["n"], mean=ev["mean"],
                                   lo=ev["lo"], pnl=ev["pnl"])
                self._conf[r] = (size, why, ev)
            if self.learn:
                self._market_ev = {s: self._explore_evidence(None, now, s) for s in self.series if s not in self._idle}
        own = self._market_ev.get(series or "")
        if own and own["n"] >= CONF_STEPS[-1][0] and (own["mean"] < 0 or ((own["lo"] or 0) > 0 and own["pnl"] >= 0)):
            size, why = confidence_size(run, own, *bounds[run])      # this market's own record decides
            return size, f"{series}: {why}", own
        return self._conf[run]

    def _explore_evidence(self, run: Optional[int], now: float, series: Optional[str] = None) -> dict:
        """The 60 s record of one run length, or of one market whatever the run."""
        rows, pnl = [], 0.0
        for p in self.store.positions(self.mode):
            if series is not None:
                if p["grp"] != series or _arm(p) not in ("wide15", "explore") or p["raw"].get("switch_of"):
                    continue
                run = min(int(p["raw"].get("streak") or 1), 2) if _arm(p) == "explore" else 3      # any run counts
            elif p["grp"] not in self.series:              # a market this test no longer trades says nothing about these
                continue
            if p["raw"].get("switch_of") or _arm(p) != ("wide15" if run == 3 else "explore") or \
                    (run < 3 and min(int(p["raw"].get("streak") or 1), 2) != run):
                continue
            pnl += float(p["pnl"] or 0) if p["closed"] is not None else 0.0
            if p["id"] not in self._marks and now - float(p["opened"]) > 90:
                self._marks[p["id"]] = markout(self.store, p)
            if self._marks.get(p["id"]) is not None:
                rows.append((p["raw"].get("window_close"), self._marks[p["id"]]))
        m = clustered_mean(rows)
        lo = None if m is None or m["se"] is None else m["mean"] - 1.645 * m["se"]
        return {"n": len(rows), "windows": m["clusters"] if m else 0, "mean": m["mean"] if m else None, "lo": lo,
                "pnl": round(pnl, 4)}

    def _window_room(self, w: int, cost: float) -> bool:
        """Can everything bet in the window that opened at `w`, plus this order, lose at most `window_usd`? Counts what is
        open or resting on every coin at its full cost, and what a bet sold early already lost."""
        if self.window_usd is None:
            return True
        here = {self._ticker(c, w + WINDOW_S) for c in self.series}
        used = sum(float(p["cost"] or 0) if p["closed"] is None else max(0.0, -float(p["pnl"] or 0))
                   for p in self.store.positions(self.mode) if p["market"] in here)
        used += sum((float(o["size"]) - float(o["filled"] or 0)) * float(o["price"]) for o in self.store.orders(self.mode)
                    if o["market"] in here and o["status"] in ("resting", "unknown") and o["purpose"] != "exit")
        return used + cost <= self.window_usd + 1e-9

    def _wide_room(self, cost: float) -> bool:
        """Money the arms outside the registered test have lost, plus what
        they have open or resting, plus this order, against their own stop.
        Once their realised loss reaches it they stop for good."""
        was = self.store.get_kv(f"wide_stopped:{self.mode}")
        since = self.store.count_from
        if was and since is not None and float(was.get("ts") or 0.0) < since:
            was = None                                     # that stop was before the operator's fresh start
        if was and float(was.get("stop_usd") or 20.0) >= self.wide_stop:
            return False
        pos = [p for p in self.store.positions(self.mode) if _arm(p) != "t967"]
        lost = -sum(float(p["pnl"] or 0) for p in pos if p["closed"] is not None and self.store.counts(p))
        if was and lost < self.wide_stop:                  # the operator raised this limit after it was hit
            self.store.set_kv(f"wide_stopped:{self.mode}", None)
            self.store.log("wide_reopened", realised_loss=round(lost, 4), old=was, stop_usd=self.wide_stop)
        if lost >= self.wide_stop:
            self.store.set_kv(f"wide_stopped:{self.mode}", {"realised_loss": round(lost, 4), "stop_usd": self.wide_stop, "ts": time.time()})
            self.store.log("wide_stopped", realised_loss=round(lost, 4), stop_usd=self.wide_stop, mode=self.mode)
            log.error("[%s] the wider arms lost $%.2f: stopped for good; the registered arm goes on", self.mode, lost)
            return False
        held = sum(float(p["cost"] or 0) for p in pos if p["closed"] is None)
        rest = sum((float(o["size"]) - float(o["filled"] or 0)) * float(o["price"])
                   for o in self.store.orders(self.mode) if _arm(o) != "t967" and
                   (o["status"] == "resting" or (o["status"] == "unknown" and o["purpose"] == "switch")))
        return max(lost, 0.0) + held + rest + cost <= self.wide_stop + 1e-9

    def _lean_room(self, cost: float) -> bool:
        """Arm `lean` against its own stop: what it has lost, has open and has resting, plus this bet. It ends for good
        when the next bet no longer fits with nothing open, so its loss never passes the operator's limit. Its cost
        also counts against the two wider limits (`_wide_room`, `Guard.room`)."""
        key, since = f"lean_stopped:{self.mode}", self.store.count_from
        was = self.store.get_kv(key)
        if was and float(was["stop_usd"]) >= self.lean_stop and not (since is not None and float(was["ts"]) < since):
            return False
        pos = [p for p in self.store.positions(self.mode) if _arm(p) == "lean"]
        lost = -sum(float(p["pnl"] or 0) for p in pos if p["closed"] is not None and self.store.counts(p))
        out = sum(float(p["cost"] or 0) for p in pos if p["closed"] is None) + \
            sum((float(o["size"]) - float(o["filled"] or 0)) * float(o["price"])
                for o in self.store.orders(self.mode, status="resting") if _arm(o) == "lean")
        if max(lost, 0.0) + out + cost <= self.lean_stop + 1e-9:
            return True
        if out <= 1e-9:
            self.store.set_kv(key, {"realised_loss": round(lost, 4), "stop_usd": self.lean_stop, "ts": time.time()})
            self.store.log("lean_stopped", realised_loss=round(lost, 4), stop_usd=self.lean_stop, mode=self.mode)
            _alert("halt", f"sleeve {self.name}: the Bitcoin and Solana bets without the 20c gap lost ${lost:.2f} and are stopped for good")
        return False

    # -------------------------------------------------------------- coverage
    def _running(self, series: str, running: bool, now: float) -> None:
        """Keep the list of series with no market on the venue, and say so
        once when one stops or starts."""
        if running == (series not in self._idle):
            return
        (self._idle.discard if running else self._idle.add)(series)
        self.store.set_kv("series_idle", sorted(self._idle))
        self.store.log("series", ts=now, series=series,
                       state="running" if running else "no market on the venue", mode=self.mode)
        log.info("[%s] %s: %s", self.mode, series, "markets are back" if running else
                 "no market on the venue; asking once a window")

    def _wake(self, series: str, w: int, now: float) -> None:
        """An idle series is asked once a window whether it has a market
        now, five minutes in (never in the open's rush: it could not trade
        before three of its windows have settled anyway)."""
        if now - w < WAKE_CHECK_S or self._asked.get(series) == w:
            return
        self._asked[series] = w
        try:
            if self.venue.window(series, w + WINDOW_S) is not None:
                self._running(series, True, now)
        except NotUpDown as exc:
            self._not_this_contract(series, exc, now)

    def _not_this_contract(self, series: str, exc: Exception, now: float) -> None:
        self._skip[series] = str(exc)[:200]
        self.store.log("series", ts=now, series=series, state="not an Up/Down window: skipped",
                       detail=self._skip[series], mode=self.mode)
        log.error("[%s] %s is not a 15-minute Up/Down series and is skipped: %s", self.mode, series, exc)

    def _coverage(self, now: float) -> None:
        """Hourly, and never in a window's first minutes: every 15-minute
        series Kalshi lists against the ones this test trades. For the
        status page only; a series is added by the operator, never by this
        read."""
        if now % WINDOW_S < 180 or not hasattr(self.venue, "fifteen_minute_series") \
                or not self._due("coverage", now, 3600.0):
            return
        try:
            listed = self.venue.fifteen_minute_series()
        except Exception as exc:                           # noqa: BLE001
            log.info("coverage read failed: %r", exc)
            self._next["coverage"] = now + 600.0
            return
        others = sorted((s for s in listed if s["ticker"] not in self.series), key=lambda s: s["ticker"])
        was = self.store.get_kv("venue_15m") or {}
        self.store.set_kv("venue_15m", {"at": iso(now), "on_venue": len(listed), "not_traded": others})
        if [s["ticker"] for s in others] != [s["ticker"] for s in was.get("not_traded", [])]:
            self.store.log("coverage", ts=now, on_venue=len(listed), not_traded=others)

    # ---------------------------------------------------------------- orders
    def _orders(self, now: float) -> None:
        for rec in self.store.orders("live", status="unknown") if self.mode == "live" else []:
            try:
                self._find_taken(rec, now)
            except Exception as exc:                       # noqa: BLE001
                log.info("order %s not found out yet: %r", rec["client_id"], exc)
        resting = self.store.orders(self.mode, status="resting")
        self._n_resting = len(resting)
        for rec in resting:
            try:
                self._one_order(rec, now)
            except Exception as exc:                       # noqa: BLE001
                if _refused(exc):                          # rate limited: the next poll asks again
                    log.info("order %s read refused", rec["client_id"])
                    continue
                log.exception("order %s step failed", rec["client_id"])
                self.store.log("error", market=rec["market"], where="order", err=repr(exc)[:300])

    def _one_order(self, rec: dict, now: float) -> None:
        raw = rec["raw"]
        due = now >= float(raw["deadline"])
        if self.mode != "live":
            if due:
                self._paper_finish(rec, now)
            return
        # with an order in every market, one read a second each would pass the account's read budget
        if not due and not self._due(f"poll:{rec['client_id']}", now, max(self.poll_s, self._n_resting / 8.0)):
            return
        if not rec["order_id"]:
            o = self.venue.find(rec["market"], rec["client_id"])
            if o is None:
                if now < float(raw["deadline"]) + 60:      # reads can trail the order: ask until it has expired
                    return
                rec["status"] = "rejected"
                raw.update(never_placed=True)
                raw.pop("unconfirmed", None)
                return self.store.put_order(**rec)
            rec["order_id"] = o.order_id
            raw.pop("unconfirmed", None)
            raw["found_by_client_id"] = now
            self.store.put_order(**rec)
            self.store.log("found", market=rec["market"], ts=now, filled=o.filled)
        if due and (not raw.get("canceled_at") or (not raw.get("cancel_ok") and now - raw["canceled_at"] >= 5)):
            # the venue expiry normally got there first; a cancel of an order
            # that is already gone is refused, which the read below settles
            ok = self.venue.cancel(rec["order_id"], rec["market"])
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
        with self.store.atomic():
            self._book_fill_rows(rec, total, now)

    def _book_fill_rows(self, rec: dict, total: float, now: float) -> None:
        """The venue reports `total` contracts filled on this order: book the
        increment as position and start the per-second book log."""
        inc = total - float(rec["filled"])
        if inc <= 1e-9:
            return
        seen = now
        if rec["mode"] == "live" and rec.get("order_id"):  # the 60 s markout runs from the venue's own fill time
            try:
                at = self.venue.fill_time(rec["order_id"])
            except Exception as exc:                       # noqa: BLE001
                log.info("fill time unread for %s: %r", rec["order_id"], exc)
                at = None
            if at is not None and float(rec["ts"]) - 5 <= at <= now + 5 and not rec["filled"]:
                now = min(at, now)
        price = float(rec["price"])
        rec["filled"], rec["fill_price"] = total, price
        fills = rec["raw"].setdefault("fills", [])
        fills.append({"t": now, "seen": seen, "size": inc, "rested_s": round(now - float(rec["ts"]), 2)})
        self.store.put_order(**rec)
        pos = next((p for p in self.store.positions(rec["mode"], open_only=True)
                    if p["market"] == rec["market"]), None)
        if pos is None:
            booked = sum(float(p["size"]) for p in self.store.positions(rec["mode"]) if p["closed"] is not None
                         and p["raw"].get("client_id") == rec["client_id"])     # an earlier part already settled
            part = total - booked
            self.store.open_position(rec["mode"], rec["market"], rec["side"], part, price,
                                     round(part * price, 6), now, grp=rec["grp"],
                                     raw={k: rec["raw"].get(k) for k in
                                          ("series", "window_open", "window_close", "streak", "direction", "arm")}
                                     | {"client_id": rec["client_id"]})
        else:
            self.store.update_position(pos["id"], size=total, cost=round(total * price, 6))
        self.store.log("fill", market=rec["market"], ts=now, side=rec["side"], price=price, size=inc,
                       total=total, mode=rec["mode"], rested_s=round(now - float(rec["ts"]), 2))
        self._book_logs.setdefault(rec["market"], {"t0": now, "until": now + self.book_log_s + 15, "last": 0.0})
        log.info("[%s] FILL %s %s %.2f @ %.3f", rec["mode"], rec["market"], rec["side"], inc, price)

    def _paper_finish(self, rec: dict, now: float) -> None:
        """A shadow order's two minutes are up: it filled only if the public
        tape printed strictly through its price while it would have rested."""
        if now < self._next.get(f"tape:{rec['client_id']}", 0.0):
            return
        price, side = float(rec["price"]), rec["side"]
        try:
            prints = self.venue.trades(rec["market"], float(rec["ts"]), float(rec["raw"]["deadline"]))
        except Exception:                                  # noqa: BLE001
            if now < float(rec["raw"]["deadline"]) + 600:  # unread is not unfilled: ask again
                self._next[f"tape:{rec['client_id']}"] = now + 10.0
                return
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
            if now - st["last"] < max(1.0, len(self._book_logs) / (2.0 if self.record_only else 6.0)):   # reads a second, in all: the paper run leaves room for the live one
                continue
            st["last"] = now
            try:
                b = self.venue.book(ticker)
            except NotReady:
                continue
            except Exception as exc:                       # noqa: BLE001
                self.store.log("error", market=ticker, where="book_log", err=repr(exc)[:200])
                continue
            self.store.log("book", market=ticker, ts=now, t_rel=round(now - st["t0"], 2), **b)

    def _check_cash(self, now: float) -> None:
        """Before each window opens: does every exchange index this test
        trades on hold enough for one full window of orders? Refusals on
        2026-12-22 (9 in one window) came from an empty index 2 while the
        account's total looked fine. The status says enough or low, never the
        amount: it is published."""
        into = now % WINDOW_S
        if self.mode != "live" or not CASH_CHECK_S[0] <= into <= CASH_CHECK_S[1] or not self._index \
                or not hasattr(self.venue, "cash_by_index") or not self._due("cash", now, 400.0):
            return
        try:
            cash = self.venue.cash_by_index()
        except Exception as exc:                           # noqa: BLE001
            log.info("cash read failed: %r", exc)
            return
        if not cash:
            return
        out, low = {}, []
        for idx in sorted(set(self._index.values())):
            need = round(sum(self._full_stake(s) for s, i in self._index.items() if i == idx and s not in self._idle), 2)
            ok = cash.get(idx, 0.0) >= need
            out[str(idx)] = f"enough for a full window (${need:.2f})" if ok else f"LOW: under the ${need:.2f} a full window can need"
            if not ok:
                low.append(f"index {idx} (needs up to ${need:.2f} a window)")
        was = self.store.get_kv("cash_by_index") or {}
        self.store.set_kv("cash_by_index", out)
        if low and out != was:
            text = f"{self.CASH_AT} cash is short on " + ", ".join(low) + f": orders there will be refused. {self.CASH_FIX}"
            self.store.log("cash_low", ts=now, detail=text)
            log.error(text)
            _alert("halt", text)

    def _log_minutes(self, now: float) -> None:
        """Data for the exit question (Mandel T-990), no order: for every open
        fill, once in each of minutes 2 to 13 of its window, what our side
        could be sold and bought at, and where the five big coins stand. Any
        exit or switch rule can then be scored on these real fills. A few
        reads a pass, so it never holds up an order."""
        budget = MINUTE_READS
        for pos in self.store.positions(self.mode, open_only=True):
            w = int(pos["raw"].get("window_open") or 0)
            minute = int((now - w) // 60)
            if budget <= 0:
                return
            if not w or not MINUTES[0] <= minute <= MINUTES[1] or self._minute.get(pos["id"]) == minute:
                continue
            budget -= 1
            try:
                b = self.venue.book(pos["market"])
                peers = self._peers(w, minute)
            except Exception as exc:                       # noqa: BLE001 — a missing row, never a stall
                log.info("minute row unread for %s: %r", pos["market"], exc)
                self._minute[pos["id"]] = minute
                continue
            self._minute[pos["id"]] = minute
            own, opp = pos["side"], "yes" if pos["side"] == "no" else "no"
            other = b.get(f"{opp}_bid")
            self.store.log("minute", market=pos["market"], ts=now, minute=minute, s_into_window=round(now - w, 1),
                           side=own, paid=pos["price"], size=pos["size"], arm=_arm(pos), mode=self.mode,
                           bid=b.get(f"{own}_bid"), bid_size=b.get(f"{own}_bid_size"),
                           ask=None if other is None else round(1 - other, 4), ask_size=b.get(f"{opp}_bid_size"),
                           peers_yes_mid=peers)
            if self.learn and _arm(pos) in ("wide15", "explore") and not pos["raw"].get("switch_of"):
                try:
                    self._consider_exit(pos, minute, b.get(f"{own}_bid"), b.get(f"{own}_bid_size"),
                                        None if other is None else round(1 - other, 4), now)
                except Exception as exc:                   # noqa: BLE001 — a failed exit leaves a held bet, never a stall
                    log.exception("exit step failed for %s", pos["market"])
                    self.store.log("error", market=pos["market"], where="exit", err=repr(exc)[:300])

    # --------------------------------------------------- learned exits (every arm but the registered one)
    def _learn(self, now: float) -> None:
        """Keep learning from every finished window Kalshi publishes, traded
        or not: one read a pass, away from the open, a round every hour."""
        if not self.learn or not 240 <= now % WINDOW_S <= 840 or not hasattr(self.venue, "candles"):
            return
        if self._feed is None:
            if not self._due("learn", now, 3000.0):
                return
            self._feed = feed(self.table, self.venue, [s for s in self.series if s not in self._skip and
                                                       s not in self._idle], now)
        if not self._due("learn_read", now, 2.0):
            return
        try:
            if next(self._feed) == "refused":
                self._next["learn_read"] = now + 5.0
            return
        except StopIteration:
            self.store.set_kv("exit_table", self.table.dump())
        except Exception as exc:                           # noqa: BLE001 — what went in whole is kept; asked again
            log.info("learning read failed: %r", exc)
            self._next["learn"] = now + 300.0
        self._feed = None

    def _calls(self) -> list[dict]:
        """The learner's own finished exit calls: what selling made over
        holding, a contract, after the fee."""
        out = []
        for p in self.store.positions(self.mode):
            c = p["raw"].get("exit_call")
            if c and p["raw"].get("final") in ("yes", "no"):
                out.append({"ts": c["at"], "gain": c["net_price"] - (1.0 if p["raw"]["final"] == p["side"] else 0.0),
                            "acted": c.get("acted", False)})
        return out

    def _consider_exit(self, pos: dict, minute: int, bid: Optional[float], depth: Optional[float],
                       ask: Optional[float], now: float) -> None:
        """Sell this bet now if finished windows like it say selling beats
        holding after the fee AND such calls have been paying; buy the other
        side with the money only at the stricter bar. One call a bet."""
        if pos["raw"].get("exit_call") or bid is None or ask is None or pos["market"] in self._hand_said \
                or pos["market"] in self._by_hand:
            return
        seen = self.table.look(pos["raw"].get("series") or pos["grp"], minute, bid, ask)
        if seen is None or seen["act"] == "hold":
            return
        if any(o["market"] == pos["market"] and o["status"] in ("resting", "unknown")
               for o in self.store.orders(self.mode)):
            return                                         # our own order is still being settled: look next minute
        rec = own_record(self._calls())
        call = {"at": now, "minute": minute, "bid": bid, "net_price": round(bid - taker_fee(bid), 5),
                "seen": seen, "acted": bool(rec["may_act"])}
        raw = {**pos["raw"], "exit_call": call}
        self.store.update_position(pos["id"], raw=raw)
        self.store.log("exit_call", market=pos["market"], ts=now, side=pos["side"], paid=pos["price"], **call)
        if not rec["may_act"]:
            return                                         # its last calls lost to holding: noted and graded, not sent
        pos["raw"] = raw
        sold = self._sell(pos, bid, depth, now)
        if sold and seen["act"] == "switch":
            self._switch(pos, minute, bid, sold, now)

    def _take(self, pos: dict, purpose: str, side: str, price: float, size: float, depth: Optional[float],
              now: float) -> Optional[tuple[float, float, float]]:
        """Send one take-it-now order: (contracts, price, fee a contract), or
        None when nothing is known to have filled. The row is written first."""
        cid = f"{self.CID}-{self.mode[0]}-{pos['market']}-{'x' if purpose == 'exit' else 's'}"
        raw = {"arm": _arm(pos), "series": pos["raw"].get("series"), "of": pos["id"]}
        rec = dict(client_id=cid, ts=now, mode=self.mode, market=pos["market"], grp=pos["grp"], side=side,
                   purpose=purpose, price=price, size=size, filled=0.0, fill_price=None, fee=0.0,
                   status="unknown" if self.mode == "live" else "done",
                   order_id=None, raw=raw)
        self.store.put_order(**rec)
        if self.mode != "live":
            got, at, fee = min(size, float(depth or 0.0)), price, taker_fee(price)
        else:
            o = self.venue.take(pos["market"], side, price, size, cid, purpose == "exit")
            self.guard.note_answer(o.raw)
            if not o.order_id and ((o.raw or {}).get("unknown") or o.status != OrderStatus.REJECTED):
                raw["unconfirmed"] = True
                self.store.put_order(**rec)
                self.store.log("unconfirmed", market=pos["market"], ts=now, err=(o.raw or {}).get("error"))
                return None                                # `_find_taken` asks the venue what happened
            rec["order_id"] = o.order_id or None
            raw["response"] = o.raw or {}
            got, at, fee = float(o.filled or 0.0), *self._paid(o, side, price)
        rec.update(filled=got, fill_price=at if got else None, fee=round(got * fee, 6),
                   status="filled" if got >= size - 1e-9 else "done" if rec["order_id"] or self.mode != "live" else "rejected")
        self.store.put_order(**rec)
        return (got, at, fee) if got > 1e-9 else None

    @staticmethod
    def _paid(o: Order, side: str, limit: float) -> tuple[float, float]:
        """Average price of the side bought and the fee a contract, from the
        venue's answer (its prices are in YES terms); the limit and the fee
        schedule when it does not say, or says something worse than the limit."""
        r = (o.raw or {}).get("response") or {}
        r = r.get("order", r) if isinstance(r, dict) else {}
        px, fee = _f(r.get("average_fill_price")), _f(r.get("average_fee_paid"))
        at = limit if px is None else px if side == "yes" else round(1.0 - px, 6)
        at = at if 0 < at <= limit + 1e-6 else limit
        return at, taker_fee(at) if fee is None or not 0 <= fee < 0.05 else fee

    def _sell(self, pos: dict, bid: float, depth: Optional[float], now: float) -> Optional[float]:
        """Sell the whole bet at its bid. Returns the dollars it brought, only
        when all of it is gone."""
        other = "yes" if pos["side"] == "no" else "no"
        got = self._take(pos, "exit", other, round(1.0 - bid, 4), float(pos["size"]), depth, now)
        return None if got is None else self._book_sale(pos, *got, now)

    def _book_sale(self, pos: dict, size: float, at: float, fee: float, now: float) -> Optional[float]:
        """`size` contracts of the other side bought at `at`: that much of the
        bet is sold at 1 - at. A part sold comes off the cost, so what is
        left carries exactly the money still at risk."""
        money = round(size * (1.0 - at - fee), 6)
        left = round(float(pos["size"]) - size, 6)
        self.store.log("exit", market=pos["market"], ts=now, side=pos["side"], paid=pos["price"], sold=round(1 - at, 4),
                       size=size, fee=round(size * fee, 6), left=max(left, 0.0), mode=self.mode)
        if left > 1e-6:
            self.store.update_position(pos["id"], size=left, cost=round(float(pos["cost"]) - money, 6))
            return None
        self.store.update_position(pos["id"], closed=now, proceeds=money, pnl=round(money - float(pos["cost"]), 6),
                                   how="sold early", raw={**pos["raw"], "sold_size": size})
        if self._ungraded is not None:
            self._ungraded.append(pos["id"])
        self.guard.check_stop()
        return money

    def _switch(self, pos: dict, minute: int, bid: float, money: float, now: float) -> None:
        """Put at most what the sale brought (and never over the cap) on the
        other side, held to the end. Everything that stops a new bet stops this."""
        if self.guard.blocked() or money <= 0:
            return
        book = self.venue.book(pos["market"])
        side = "yes" if pos["side"] == "no" else "no"
        now_bid, opp = book.get(f"{pos['side']}_bid"), book.get(f"{side}_bid")
        if now_bid is None or opp is None:
            return
        again = self.table.look(pos["raw"].get("series") or pos["grp"], minute, now_bid, round(1 - opp, 4))
        if again is None or again["act"] != "switch":
            return                                         # the price moved: the case for it is gone
        price = round(1.0 - now_bid, 4)
        each = price + taker_fee(price)
        size = math.floor(min(money, self.wide_stake) / each * 100 + 1e-9) / 100
        w = int(pos["raw"].get("window_open") or 0)
        if size < self.min_size or not self._wide_room(size * each) or not self.guard.room(size * each) or \
                not self._window_room(w, size * each):
            return
        got = self._take(pos, "switch", side, price, size, book.get(f"{pos['side']}_bid_size"), now)
        if got is not None:
            self._book_switch(pos, side, *got, now)

    def _book_switch(self, pos: dict, side: str, size: float, at: float, fee: float, now: float) -> None:
        self.store.open_position(self.mode, pos["market"], side, size, at, round(size * (at + fee), 6), now,
                                 grp=pos["grp"], raw={k: pos["raw"].get(k) for k in
                                                      ("series", "window_open", "window_close", "streak", "arm")}
                                 | {"switch_of": pos["id"]})
        self.store.log("switch", market=pos["market"], ts=now, side=side, price=at, size=size, mode=self.mode)

    def _find_taken(self, rec: dict, now: float) -> None:
        """An exit or switch whose answer was lost: the venue says what
        happened. A take-it-now order is final at once, so what it reports is all."""
        if not self._due(f"poll:{rec['client_id']}", now, 2.0):
            return
        o = self.venue.find(rec["market"], rec["client_id"])
        if o is None and now < float(rec["ts"]) + 60:
            return                                         # reads can trail the order
        rec["raw"].pop("unconfirmed", None)
        pos = next((p for p in self.store.positions(self.mode) if p["id"] == rec["raw"].get("of")), None)
        got = float(o.filled or 0.0) if o is not None else 0.0
        at, fee = float(rec["price"]), taker_fee(float(rec["price"]))
        rec.update(order_id=o.order_id if o is not None else None, filled=got, fill_price=at if got else None,
                   fee=round(got * fee, 6), status="rejected" if o is None else "filled" if
                   got >= float(rec["size"]) - 1e-9 else "done")
        with self.store.atomic():
            self.store.put_order(**rec)
            if got > 1e-9 and pos is not None:
                if rec["purpose"] == "switch":
                    self._book_switch(pos, rec["side"], got, at, fee, now)
                elif pos["closed"] is None:
                    self._book_sale(pos, got, at, fee, now)
        self.store.log("found", market=rec["market"], ts=now, filled=got)

    def _grade(self, now: float) -> None:
        """How each bet sold early would have ended, so every exit is judged
        against holding, and the learner against itself."""
        if not self.learn:
            return
        if self._ungraded is None:
            self._ungraded = [p["id"] for p in self.store.positions(self.mode)
                              if p["how"] == "sold early" and not p["raw"].get("final")]
        if not self._ungraded or not self._due("grade", now, 5.0):
            return
        rows = {p["id"]: p for p in self.store.positions(self.mode) if p["id"] in self._ungraded}
        for i in list(self._ungraded):
            p = rows.get(i)
            if p is None or now < float(p["raw"].get("window_close") or 0) + 10:
                continue
            result = self.venue.result(p["market"])
            if result is not None:
                self.store.update_position(i, raw={**p["raw"], "final": result})
                self._ungraded.remove(i)
            return                                         # one read a pass

    def _peers(self, w: int, minute: int) -> dict[str, Optional[float]]:
        """The big coins' YES mids in the window opening at `w`, read once a minute."""
        if self._peer_at != (w, minute):
            out: dict[str, Optional[float]] = {}
            for coin in PEERS:
                if coin not in self.series:
                    continue
                try:
                    b = self.venue.book(self._ticker(coin, w + WINDOW_S))
                    yb, nb = b.get("yes_bid"), b.get("no_bid")
                    out[coin] = None if yb is None or nb is None else round((yb + 1 - nb) / 2, 4)
                except Exception:                          # noqa: BLE001
                    out[coin] = None
            self._peer_at, self._peer_mids = (w, minute), out
        return self._peer_mids

    # ---------------------------------------------------------------- settle
    def _settle(self, now: float) -> None:
        # an unarmed process still settles what the live book holds (a public read, no order)
        rows = self.store.positions(self.mode, open_only=True)
        rows += self.store.positions("live", open_only=True) if self.mode != "live" else []
        for pos in rows:
            close_ts = float(pos["raw"].get("window_close") or 0)
            if now < close_ts + 3 or any(o["market"] == pos["market"] and o["status"] == "unknown"
                                         for o in self.store.orders(pos["mode"], status="unknown")):
                continue
            late = now - close_ts > 300
            if not self._due(f"settle:{pos['market']}", now, 30.0 if late else 3.0):
                continue
            try:
                result = self.venue.result(pos["market"])
            except NotReady:
                self._next.pop(f"settle:{pos['market']}", None)      # nothing was asked: the next pass asks
                continue
            except Exception:                              # noqa: BLE001
                log.exception("settlement read failed for %s", pos["market"])
                continue
            if result is None:
                continue
            fee = 0.0 if pos["raw"].get("switch_of") else self._maker_fee(   # a switch's fee is already in its cost
                pos["raw"].get("series") or pos["grp"] or "", float(pos["price"]), float(pos["size"]))
            proceeds = round(float(pos["size"]) * (1.0 if result == pos["side"] else 0.0) - fee, 6)
            pnl = round(proceeds - float(pos["cost"]), 6)
            self.store.update_position(pos["id"], closed=now, proceeds=proceeds, pnl=pnl, how=f"settled {result}",
                                       raw={**pos["raw"], "fee": fee, "final": result})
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
                     if self._mine(t, now)}                # bets still open in a market now on paper too
        except Exception:                                  # noqa: BLE001
            log.exception("reconcile: positions read failed")
            return
        ours_ever = self.store.traded("live")
        self._by_hand = {t for t in venue if t not in ours_ever}   # the operator's own bets: not ours to judge
        venue = {t: s for t, s in venue.items() if t in ours_ever}
        ours: dict[str, float] = {}
        closing = set()
        for p in self.store.positions("live", open_only=True):
            ours[p["market"]] = ours.get(p["market"], 0.0) + (p["size"] if p["side"] == "yes" else -p["size"])
            if now >= float(p["raw"].get("window_close") or 0) - 5:
                closing.add(p["market"])
        resting = {o["market"] for s in ("resting", "unknown") for o in self.store.orders("live", status=s)}
        diffs = []
        for t in set(venue) | set(ours):
            if t in closing or t in resting:
                continue                                   # settling, or a fill the next poll will book
            if abs(venue.get(t, 0.0) - ours.get(t, 0.0)) > 1e-6 \
                    and not self._bet_by_hand(t, venue.get(t, 0.0) - ours.get(t, 0.0), now):
                diffs.append(f"{t}: venue {venue.get(t, 0.0):+.2f} book {ours.get(t, 0.0):+.2f}")
        found = "; ".join(sorted(diffs)) or None
        if found and self._mismatch_seen:
            self.guard.set_mismatch(found)
        elif not found:
            self.guard.set_mismatch(None)
        self._mismatch_seen = found

    def _bet_by_hand(self, ticker: str, extra: float, now: float) -> bool:
        """Is the whole difference the operator's own orders in a market this
        book also trades? Kalshi names the order behind every fill, so it can
        be known, not guessed: the fills of orders this book did not send must
        add up to exactly the difference. An order of ours with no id yet, or
        fills that cannot be read, explain nothing (fail closed)."""
        mine = [o for o in self.store.orders("live") if o["market"] == ticker]
        if any(not o["order_id"] and not o["raw"].get("never_placed") and o["status"] != "rejected" for o in mine) \
                or not hasattr(self.venue, "net_by_order"):
            return False
        ids = {str(o["order_id"]) for o in mine if o["order_id"]}
        try:
            other = sum(q for oid, q in self.venue.net_by_order(ticker).items() if oid not in ids)
        except Exception as exc:                           # noqa: BLE001
            log.warning("fills unread for %s: %r", ticker, exc)
            return False
        if abs(other - extra) > 1e-6:
            return False
        if self._hand_said.get(ticker) != round(extra, 2):
            self._hand_said[ticker] = round(extra, 2)
            self.store.log("by_hand", market=ticker, ts=now, detail=f"{extra:+.2f} contracts from orders this test did not send")
        return True

    # ---------------------------------------------------------------- shutdown
    def cancel_resting(self, reason: str) -> int:
        n = 0
        if self.mode != "live":
            return n
        for rec in self.store.orders("live", status="resting"):
            if (rec["raw"].get("canceled_at") and rec["raw"].get("cancel_ok")) or not rec.get("order_id"):
                continue                                   # an unconfirmed order expires at the venue by itself
            ok = self.venue.cancel(rec["order_id"], rec["market"])
            rec["raw"].update(canceled_at=time.time(), cancel_ok=bool(ok), canceled_reason=reason)
            self.store.put_order(**rec)
            n += 1
        return n

    def run(self, tick_s: float = 1.0) -> None:
        stop = {"now": False}
        signal.signal(signal.SIGTERM, lambda *_: stop.update(now=True))
        log.warning("%s sleeve starting: mode=%s (%s) series=%s stake=$%.2f stop=$%.2f",
                    self.name, self.mode, self.guard.armed_reason, ",".join(self.series), self.stake, self.guard.stop_usd)
        self.store.log("start", mode=self.mode, reason=self.guard.armed_reason, series=list(self.series),
                       stake=self.stake, stop_usd=self.guard.stop_usd)
        self.store.set_kv("series_listed", list(self.series))
        self.guard.warn_left_live()
        while not stop["now"]:
            t0 = time.time()
            if self.guard.blocked() and self._due("halt_cancel", t0, 5.0):
                self.cancel_resting("halt")                # a halt also pulls what is resting
            try:
                self.step()
            except Exception:                              # noqa: BLE001
                log.exception("step failed")
            time.sleep(max(0.05, tick_s - (time.time() - t0)))
        n = self.cancel_resting("shutdown")
        log.warning("%s sleeve stopping: cancelled %d resting order(s)", self.name, n)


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


def _exits_report(store: SleeveStore, mode: str, closed: list[dict]) -> dict:
    """What the learner knows, what it sold, and what holding would have made."""
    table = ExitTable.load(store.get_kv("exit_table"))
    sold = [p for p in closed if p["how"] == "sold early" and p["raw"].get("final") in ("yes", "no")]
    held = sum(float(p["raw"].get("sold_size") or 0) * (p["raw"]["final"] == p["side"]) - float(p["cost"]) for p in sold)
    sw = [p for p in closed if p["raw"].get("switch_of")]
    calls = [{"ts": p["raw"]["exit_call"]["at"], "gain": p["raw"]["exit_call"]["net_price"]
              - (1.0 if p["raw"]["final"] == p["side"] else 0.0)}
             for p in closed if p["raw"].get("exit_call") and p["raw"].get("final") in ("yes", "no")]
    return {"learned_up_to": iso(table.upto) if table.upto else "nothing learned yet",
            "days_of_windows": len(table.days),
            "calls_graded_on_every_window": {k: table.record(k) for k in POLICIES},
            "sold_early": {"n": len(sold), "pnl": round(sum(float(p["pnl"] or 0) for p in sold), 4),
                           "if_held": round(held, 4)},
            "switched": {"n": len(sw), "pnl": round(sum(float(p["pnl"] or 0) for p in sw), 4)},
            "own_record": own_record(calls)}


def report(store: SleeveStore, mode: str, stop_usd: float) -> dict:
    pos = store.positions(mode)
    closed = [p for p in pos if p["closed"] is not None]
    marks = [(p["raw"].get("window_close"), m, float(p["size"]))
             for p in pos if not p["raw"].get("switch_of") and (m := markout(store, p)) is not None]
    per_fill = [(k, m) for k, m, _ in marks]
    orders = store.orders(mode)
    actions: dict[str, int] = {}
    for r in store.logs("decision"):
        if r["data"].get("mode") == mode:
            actions[r["data"].get("action")] = actions.get(r["data"].get("action"), 0) + 1
    listed = store.get_kv("series_listed") or []
    idle = [x for x in (store.get_kv("series_idle") or []) if x in listed]
    venue = store.get_kv("venue_15m") or {}
    hour = [r for r in store.logs("decision") if r["data"].get("mode") == mode and r["ts"] >= time.time() - 3600]
    by_arm: dict[str, dict] = {}
    for o in [o for o in orders if o["purpose"] == "entry"]:   # the registered arm is read alone, never pooled with the rest
        a = by_arm.setdefault(_arm(o), {"orders": 0, "filled_orders": 0, "realised_pnl": 0.0})
        a["orders"] += o["status"] != "rejected"
        a["filled_orders"] += float(o["filled"] or 0) > 0
    for p in closed:
        a = by_arm.setdefault(_arm(p), {"orders": 0, "filled_orders": 0, "realised_pnl": 0.0})
        a["realised_pnl"] = round(a["realised_pnl"] + float(p["pnl"] or 0), 4)
    per: dict[str, dict] = {}                          # which market is positive, and on how much evidence
    for o in orders:
        if float(o["filled"] or 0) > 0 and o["purpose"] == "entry":
            per.setdefault(str(o["grp"]), {"filled": 0, "pnl": 0.0, "m": []})["filled"] += 1
    for p in pos:
        r = per.setdefault(str(p["grp"]), {"filled": 0, "pnl": 0.0, "m": []})
        r["pnl"] += float(p["pnl"] or 0) if p["closed"] is not None else 0.0
        m = markout(store, p)
        if m is not None:
            r["m"].append((p["raw"].get("window_close"), m))
    by_market = {}
    for g, r in sorted(per.items(), key=lambda kv: -kv[1]["pnl"]):
        c = clustered_mean(r["m"])
        by_market[g] = {"filled": r["filled"], "pnl": round(r["pnl"], 2),
                        "after_60s_cents": None if c is None else round(100 * c["mean"], 2),
                        "lower_bound_cents": None if c is None or c["se"] is None else
                        round(100 * (c["mean"] - 1.645 * c["se"]), 2)}
    return {
        "mode": mode,
        "by_market": by_market,
        "markets": (f"{len(listed) - len(idle)} of {len(listed)} listed series have a market now"
                    + (f"; none on Kalshi for: {', '.join(idle)}" if idle else "")) if listed else None,
        "on_kalshi_not_traded": ([f"{s['ticker']} ({s.get('title')})" for s in venue.get("not_traded", [])]
                                 if venue else "not read yet"),
        "last_hour": {"windows_judged": len(hour),
                      "orders": len([r for r in hour if r["data"].get("action") == "order"]),
                      "missed": len([r for r in hour if str(r["data"].get("action")).endswith("in_time")])},
        "reads_refused_last_hour": sum(int(r["data"].get("reads_refused") or 0) for r in store.logs("refused")
                                       if r["ts"] >= time.time() - 3600),
        "by_arm": by_arm,
        "cash_by_exchange_index": store.get_kv("cash_by_index") or "not read yet",
        "small_bet_size": store.get_kv("explore_size"),
        "breakaway": store.get_kv("break_size"),
        "win_rate_sizes": store.get_kv("win_sizes"),
        "times_by_kind_of_bet": store.get_kv("arm_x"),
        "times_by_coin": store.get_kv("coin_x"),
        "wider_arms_stopped": store.get_kv(f"wide_stopped:{mode}"),
        "lean_stopped": store.get_kv(f"lean_stopped:{mode}"),
        "windows_decided": actions,
        "orders": len([o for o in orders if o["status"] != "rejected" and o["purpose"] == "entry"]),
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
        "registered_read": f"{by_arm.get('t967', {}).get('filled_orders', 0)}/150 filled orders of arm t967 (BTC/ETH/SOL)",
        "learned_exits": _exits_report(store, mode, closed),
        "minute_rows_for_exit_study": len(store.logs("minute")),
        "unconfirmed_orders": len([o for o in orders if o["raw"].get("unconfirmed")]),
        "stop_usd": stop_usd,
        "stopped": store.get_kv("stopped"),
    }
