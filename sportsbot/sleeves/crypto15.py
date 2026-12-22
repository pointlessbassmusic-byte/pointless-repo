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
settlement not published before the two-minute deadline (counted, as
`no_result_in_time`: a window the test should have judged and did not).
"""
from __future__ import annotations

import logging
import math
import re
import signal
import time
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional

from sportsbot.core.types import Order, OrderStatus, OrderType, Side
from sportsbot.sleeves.base import Guard, SleeveStore, _alert, clustered_mean, iso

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
CATEGORIES = ("Crypto", "Commodities", "Financials")    # where Kalshi files its 15-minute series
SETTLED = ("settled", "finalized", "determined")
MINUTES = (2, 13)                   # `_log_minutes`: the minutes of a window recorded for each open fill
CASH_CHECK_S = (420, 840)           # seconds into a window: well before the next one needs the money
MINUTE_READS = 4                    # fills recorded per pass of the loop, at most
PEERS = ("KXBTC15M", "KXETH15M", "KXSOL15M", "KXXRP15M", "KXDOGE15M")
WAKE_CHECK_S = 300                  # a series with no market is asked again this far into each window
LAGS_KEPT = 8                       # recent settlement delays remembered for each series
LAG_MARGIN_S = 0.3                  # a window is first asked for this long after the slowest of those
REFUSED_WAIT_S = 3.0                # a series whose read the venue refused (429) is left alone this long


# Operator, 2026-12-22: "only assign big bets (over $1) to our 3 coins ... all others should be $0.75 max,
# until we are confident they can move into the > $1 bucket". Raising a market is a new instruction.
SMALL_MAX = 0.75
REGISTERED = ("KXBTC15M", "KXETH15M", "KXSOL15M")      # T-967 as registered; its 150-fill read counts these only


def arm_of(series: Optional[str]) -> str:
    """`t967` for the three coins the rule was registered and tested on,
    `wide15` for every series added on the operator's instruction. Written
    on every order; the two are never counted together."""
    return "t967" if series in REGISTERED else "wide15"


CONF_BASE = {1: 0.10, 2: 0.25}          # dollars before there is a record, by run length
CONF_STEPS = ((300, 60, 1.00), (100, 20, 0.50))      # (fills, distinct windows, dollars), largest first


def confidence_size(run: int, ev: dict, least: float, most: float) -> tuple[float, str]:
    """$0.10 with a run of one, $0.25 with a run of two; $0.50 after 100
    graded fills in 20 windows and $1.00 after 300 in 60, only while the 60 s
    markout is above zero with 95% confidence and the group has not lost
    money; back to the least once 100 fills average below zero."""
    base = min(max(CONF_BASE[run], least), most)
    if ev["n"] < CONF_STEPS[-1][0]:
        return base, f"no record yet ({ev['n']}/{CONF_STEPS[-1][0]} graded fills)"
    if ev["mean"] < 0:
        return least, f"its fills lose: {100 * ev['mean']:+.2f}c after 60 s over {ev['n']}"
    if ev["lo"] is not None and ev["lo"] > 0 and ev["pnl"] >= 0:
        for fills, windows, dollars in CONF_STEPS:
            if ev["n"] >= fills and ev["windows"] >= windows:
                return min(dollars, most), f"its fills gain: {100 * ev['mean']:+.2f}c after 60 s over {ev['n']}"
    return base, f"not proven either way over {ev['n']} graded fills"


def _arm(row: dict) -> str:
    return (row.get("raw") or {}).get("arm") or arm_of(row.get("grp"))


def _refused(exc: Exception) -> bool:
    """Is this the venue's rate limit (HTTP 429)?"""
    resp = getattr(exc, "response", None)
    return resp is not None and getattr(resp, "status_code", None) == 429


class NoWindow(Exception):
    """The venue has no market for a window of this series: the series is not running."""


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

    # ------------------------------------------------------------ trading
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
        if not (0.0 <= self.explore <= 0.25) or not self.explore <= self.explore_max <= SMALL_MAX:
            raise ValueError(f"explore_stake_usd is $0-$0.25 and explore_max_usd at most ${SMALL_MAX:.2f}")
        # Only the registered coins may bet over $1; every other market is capped until its own record earns more.
        self.wide_stake = float(cfg.get("wide_stake_usd", min(self.stake, SMALL_MAX)))
        if not 0.0 < self.wide_stake <= SMALL_MAX:
            raise ValueError(f"wide_stake_usd is at most ${SMALL_MAX:.2f}")
        self._conf: dict[int, tuple] = {}                # run length -> (dollars, why, evidence)
        self._conf_at = 0.0
        self._marks: dict[int, Optional[float]] = {}     # position id -> its 60 s markout, once final
        # Operator, 2026-12-22: the arms outside the registered test (`wide15`, `explore`) get their own
        # smaller stop inside the sleeve's $50, so they cannot end the registered coin test early.
        self.wide_stop = float(cfg.get("wide_stop_usd", 20.0))
        if not 0 < self.wide_stop <= 20.0:
            raise ValueError("wide_stop_usd above the agreed $20")
        if set(self.series) - set(DEFAULT_SERIES):
            raise ValueError(f"series never registered: {sorted(set(self.series) - set(DEFAULT_SERIES))}")
        self.min_streak = int(cfg.get("min_streak", 3))
        if self.min_streak < 3:
            raise ValueError("min_streak below the registered 3")
        if float(cfg.get("stop_usd", 50.0)) > 50.0:
            raise ValueError("stop_usd above the agreed $50")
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
            except Exception as exc:                       # noqa: BLE001
                if _refused(exc):
                    self._read_refused(series, clock())
                    continue
                log.exception("%s entry step failed", series)
                self.store.log("error", series=series, where="entry", err=repr(exc)[:300])
        self._log_books(clock())
        self._log_minutes(clock())
        self._check_cash(clock())
        if self.explore_max > self.explore and clock() % WINDOW_S >= 300 and self._due("confidence", clock(), 600.0):
            self.explore_size(1, clock())                  # refreshed between windows, not when an order needs it
        if self._conf and self._conf_saved != self._conf_at:
            self._conf_saved = self._conf_at
            self.store.set_kv("explore_size", {f"run_of_{r}": {"usd": c[0], "why": c[1], **c[2]}
                                               for r, c in self._conf.items()})
        self._settle(clock())
        self._reconcile(clock())
        self._coverage(clock())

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
        stake, arm = self._full_stake(series), arm_of(series)
        if n < self.min_streak:
            if not self.explore:
                return self._decide(series, w, "no_streak", streak=n, direction=direction)
            stake, arm = self.explore_size(n, now)[0], "explore"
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
        size = math.floor(stake / bid * 100 + 1e-9) / 100
        cost = round(size * bid, 4)
        if size < self.min_size:
            return self._decide(series, w, "too_small", **base)
        if any(p["market"] == ticker for p in self.store.positions(self.mode, open_only=True)) or \
                any(o["market"] == ticker for o in self.store.orders(self.mode)):
            return self._decide(series, w, "already_in_market", **base)
        if ticker in self._by_hand:                        # never bet on top of the operator's own position
            return self._decide(series, w, "held_by_hand", **base)
        if arm != "t967" and not self._wide_room(cost):
            return self._decide(series, w, "wide_stopped", cost=cost, **base)
        if not self.guard.room(cost):
            return self._decide(series, w, "no_room", cost=cost, **base)
        sent_at = time.time() if self._real_clock else now # the reads above take time: judge the clock at the send
        if sent_at - w > self.latest_entry:
            return self._decide(series, w, "too_late_to_rest", waited_s=round(sent_at - w, 1), **base)
        client_id = f"c15-{self.mode[0]}-{ticker}"         # one order per market, restarts included
        deadline = w + self.cancel_after
        raw = {"series": series, "window_open": w, "window_close": market["close_ts"], "streak": n,
               "direction": direction, "book": book, "deadline": deadline, "queue_ahead": book.get(f"{side}_bid_size"),
               "s_into_window": round(now - w, 2), "arm": arm}
        rec = dict(client_id=client_id, ts=now, mode=self.mode, market=ticker, grp=series, side=side,
                   purpose="entry", price=bid, size=size, filled=0.0, fill_price=None, fee=0.0,
                   status="resting", order_id=None, raw=raw)
        if self.mode == "live":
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
                self.store.put_order(**rec)                # may be live: `_one_order` finds it by client id
                self.store.log("unconfirmed", market=ticker, ts=now, err=(o.raw or {}).get("error"))
                return self._decide(series, w, "unconfirmed", cost=cost, **base)
            raw.pop("unconfirmed")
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

    def _full_stake(self, series: str) -> float:
        """Dollars for an order after a run of three: `stake_usd` on the
        registered coins, `wide_stake_usd` everywhere else."""
        return self.stake if arm_of(series) == "t967" else self.wide_stake

    def explore_size(self, run: int, now: float) -> tuple[float, str, dict]:
        """Dollars for an order in a window with no run of three, by
        confidence (operator, 2026-12-22: "size them $.1 - $1 based on
        confidence"). Confidence is what can be measured: how close the run
        is to the registered three, then how that group's OWN fills have
        done 60 s later. Never a model's opinion (that failed:
        docs/EDGE_BUCKETS_2026-12-21.md) and never larger after a loss."""
        run = min(max(int(run), 1), 2)
        if self.explore_max <= self.explore:
            return self.explore, "fixed", {}
        # Asked by an order (seconds into a window) this answers from memory; the pass between windows is what
        # reads the record again. Until 2026-12-22 only orders asked, so it was never read again after a start.
        if run not in self._conf or (now - self._conf_at >= 590 and now % WINDOW_S >= 300):
            self._conf_at = now                            # away from the open: the orders come first
            for r in (1, 2):
                ev = self._explore_evidence(r, now)
                size, why = confidence_size(r, ev, self.explore, self.explore_max)
                if r in self._conf and self._conf[r][0] != size:
                    self.store.log("ladder", ts=now, stake=size, why=f"run of {r}: {why}", n=ev["n"], mean=ev["mean"],
                                   lo=ev["lo"], pnl=ev["pnl"])
                self._conf[r] = (size, why, ev)
        return self._conf[run]

    def _explore_evidence(self, run: int, now: float) -> dict:
        rows, pnl = [], 0.0
        for p in self.store.positions(self.mode):
            if _arm(p) != "explore" or min(int(p["raw"].get("streak") or 1), 2) != run:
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

    def _wide_room(self, cost: float) -> bool:
        """Money the arms outside the registered test have lost, plus what
        they have open or resting, plus this order, against their own stop.
        Once their realised loss reaches it they stop for good."""
        if self.store.get_kv(f"wide_stopped:{self.mode}"):
            return False
        pos = [p for p in self.store.positions(self.mode) if _arm(p) != "t967"]
        lost = -sum(float(p["pnl"] or 0) for p in pos if p["closed"] is not None)
        if lost >= self.wide_stop:
            self.store.set_kv(f"wide_stopped:{self.mode}", {"realised_loss": round(lost, 4)})
            self.store.log("wide_stopped", realised_loss=round(lost, 4), stop_usd=self.wide_stop, mode=self.mode)
            log.error("[%s] the wider arms lost $%.2f: stopped for good; the registered arm goes on", self.mode, lost)
            return False
        held = sum(float(p["cost"] or 0) for p in pos if p["closed"] is None)
        rest = sum((float(o["size"]) - float(o["filled"] or 0)) * float(o["price"])
                   for o in self.store.orders(self.mode, status="resting") if _arm(o) != "t967")
        return max(lost, 0.0) + held + rest + cost <= self.wide_stop + 1e-9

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
            if now - st["last"] < max(1.0, len(self._book_logs) / 6.0):   # about six book reads a second in all
                continue
            st["last"] = now
            try:
                b = self.venue.book(ticker)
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
            text = ("Kalshi cash is short on " + ", ".join(low) + ": orders there will be refused. Move cash at "
                    "kalshi.com/account/exchange-indexes")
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

    def _peers(self, w: int, minute: int) -> dict[str, Optional[float]]:
        """The big coins' YES mids in the window opening at `w`, read once a minute."""
        if self._peer_at != (w, minute):
            out: dict[str, Optional[float]] = {}
            for coin in PEERS:
                if coin not in self.series:
                    continue
                try:
                    b = self.venue.book(ticker_for(coin, w + WINDOW_S))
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
        ours_ever = self.store.traded("live")
        self._by_hand = {t for t in venue if t not in ours_ever}   # the operator's own bets: not ours to judge
        venue = {t: s for t, s in venue.items() if t in ours_ever}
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
        log.warning("crypto15 sleeve starting: mode=%s (%s) series=%s stake=$%.2f stop=$%.2f",
                    self.mode, self.guard.armed_reason, ",".join(self.series), self.stake, self.guard.stop_usd)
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
    listed = store.get_kv("series_listed") or []
    idle = [x for x in (store.get_kv("series_idle") or []) if x in listed]
    venue = store.get_kv("venue_15m") or {}
    hour = [r for r in store.logs("decision") if r["data"].get("mode") == mode and r["ts"] >= time.time() - 3600]
    by_arm: dict[str, dict] = {}
    for o in orders:                                   # the registered arm is read alone, never pooled with the rest
        a = by_arm.setdefault(_arm(o), {"orders": 0, "filled_orders": 0, "realised_pnl": 0.0})
        a["orders"] += o["status"] != "rejected"
        a["filled_orders"] += float(o["filled"] or 0) > 0
    for p in closed:
        a = by_arm.setdefault(_arm(p), {"orders": 0, "filled_orders": 0, "realised_pnl": 0.0})
        a["realised_pnl"] = round(a["realised_pnl"] + float(p["pnl"] or 0), 4)
    per: dict[str, dict] = {}                          # which market is positive, and on how much evidence
    for o in orders:
        if float(o["filled"] or 0) > 0:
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
        "wider_arms_stopped": store.get_kv(f"wide_stopped:{mode}"),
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
        "registered_read": f"{by_arm.get('t967', {}).get('filled_orders', 0)}/150 filled orders of arm t967 (BTC/ETH/SOL)",
        "minute_rows_for_exit_study": len(store.logs("minute")),
        "unconfirmed_orders": len([o for o in orders if o["raw"].get("unconfirmed")]),
        "stop_usd": stop_usd,
        "stopped": store.get_kv("stopped"),
    }
