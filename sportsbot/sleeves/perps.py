"""Kalshi perpetual futures, PAPER ONLY (docs/PERPS_2026-12-22.md).

The operator, 2026-12-22: "build perps strategies to try live tomorrow night
after paper tests". Thirteen rules were fixed in writing and tested on
Kalshi's own prices first. Every one that pays the spread, and every resting
order, lost. One rule from elsewhere survived a second, independent test:

* `bounce_short` (Mandel T-556; the CANDIDATE). DOGE and SHIB, on Coinbase
  daily closes: a day in the top third of its own history of one-day returns
  while the three-day return is in the bottom third. Short at the next open;
  buy back 20% lower, or 10% higher, or after 14 days; one trade a coin in 14
  days. 113 trades since 2021: +2.4% each after costs, t 2.2, 45 of them
  stopped. About twenty signals a year, so most nights do nothing.

Two challengers run beside it so there is something to compare. Neither
earned money in the test and neither is a candidate:

* `trend_7d`: BTC, ETH, SOL, XRP in the direction of their last seven days,
  looked at once a day (+6 bp a day, t 0.7).
* `funding`: be on the side that is paid when the last three funding rates
  average beyond 2 bp, else flat (+0.4 bp a day, t 0.1).

There is no order path in this file: a process armed for live refuses to
start. Prices are Kalshi's live bid and ask; a position pays the spread, 12 bp
a side and its funding. Kalshi's weekly maintenance (Thursday 08:00-12:00 UTC)
leaves nonsense quotes up, which turned a losing rule into a winning backtest,
so nothing is decided on a quote wider than 1% or in that window.
"""
from __future__ import annotations

import logging
import signal
import time
from datetime import datetime, timezone
from typing import Any, Optional

from sportsbot.sleeves.base import Guard, SleeveStore, iso

log = logging.getLogger(__name__)

DAY = 86400
TAKER_FEE = 12e-4                    # a side; the docs' example rate, not yet confirmed for this account
NOTIONAL = 25.0                      # dollars a paper position
STOP, TARGET, MAX_DAYS, MIN_HISTORY = 0.10, 0.20, 14, 120
ENTRY_LATE_S = 3600                  # "the next open": a signal seen later than this into the day is missed
BOUNCE = {"DOGE-USD": "KXDOGEPERP", "SHIB-USD": "KXKSHIBPERP"}
TREND = ("KXBTCPERP", "KXETHPERP", "KXSOLPERP", "KXXRPPERP")
FUNDING = ("KXBTCPERP", "KXETHPERP", "KXSOLPERP", "KXXRPPERP", "KXDOGEPERP", "KXKSHIBPERP", "KXLTCPERP",
           "KXLINKPERP", "KXHYPEPERP", "KXBNBPERP", "KXNEARPERP", "KXSUIPERP")
FUNDING_MIN = 2e-4
MAX_SPREAD = 0.01
RULES = ("bounce_short", "trend_7d", "funding")


def quantile(xs: list[float], q: float) -> float:
    s = sorted(xs)
    k = (len(s) - 1) * q
    i = int(k)
    return s[i] + (k - i) * (s[min(i + 1, len(s) - 1)] - s[i])


def bounce_signal(closes: list[float]) -> Optional[dict]:
    """Does the last closed day fire? Terciles come from the days before it."""
    n = len(closes) - 1
    if n < MIN_HISTORY + 3:
        return None
    r1 = [closes[i] / closes[i - 1] - 1 for i in range(1, n + 1)]
    r3 = [closes[i] / closes[i - 3] - 1 for i in range(3, n + 1)]
    hi, lo = quantile(r1[:-1], 2 / 3), quantile(r3[:-1], 1 / 3)
    return {"fires": r1[-1] > hi and r3[-1] < lo, "day": round(r1[-1], 5), "day_needs_over": round(hi, 5),
            "three_day": round(r3[-1], 5), "three_day_needs_under": round(lo, 5)}


def in_maintenance(now: float) -> bool:
    t = datetime.fromtimestamp(now, timezone.utc)
    return t.weekday() == 3 and 8 <= t.hour < 12


class PerpsVenue:
    """Public reads only: Kalshi's margin market data and Coinbase's daily candles."""
    KALSHI = "https://external-api.kalshi.com/trade-api/v2/margin"
    COINBASE = "https://api.exchange.coinbase.com"

    def __init__(self, http: Any = None) -> None:
        import httpx
        self.http = http or httpx.Client(timeout=15.0, headers={"User-Agent": "sportsbot/1.0"})

    def _get(self, url: str, params: Optional[dict] = None) -> Any:
        r = self.http.get(url, params=params)
        r.raise_for_status()
        return r.json()

    def quotes(self, tickers) -> dict[str, dict]:
        rows = self._get(f"{self.KALSHI}/markets", {"tickers": ",".join(sorted(tickers))}).get("markets") or []
        out = {}
        for m in rows:
            try:
                b, a = float(m["bid"]), float(m["ask"])
            except (KeyError, TypeError, ValueError):
                continue
            if m.get("status") == "active" and 0 < b < a and (a - b) / ((a + b) / 2) <= MAX_SPREAD:
                out[m["ticker"]] = {"bid": b, "ask": a}
        return out

    def hourly_closes(self, ticker: str, now: float, hours: int) -> list[tuple[int, float]]:
        d = self._get(f"{self.KALSHI}/markets/{ticker}/candlesticks",
                      {"start_ts": int(now) - hours * 3600, "end_ts": int(now), "period_interval": 60})
        out = []
        for c in d.get("candlesticks") or []:
            try:
                b, a = float(c["bid"]["close"]), float(c["ask"]["close"])
            except (KeyError, TypeError, ValueError):
                continue
            if 0 < b < a and (a - b) / ((a + b) / 2) <= MAX_SPREAD:
                out.append((int(c["end_period_ts"]), (a + b) / 2))
        return sorted(out)

    def funding(self, ticker: str, since: float, until: float) -> list[tuple[float, float]]:
        d = self._get(f"{self.KALSHI}/funding_rates/historical",
                      {"ticker": ticker, "start_ts": int(since), "end_ts": int(until)})
        rows = [(datetime.fromisoformat(r["funding_time"].replace("Z", "+00:00")).timestamp(),
                 float(r["funding_rate"] or 0)) for r in d.get("funding_rates") or []]
        return sorted(r for r in rows if since < r[0] <= until)

    def daily_closes(self, product: str, now: float) -> list[tuple[int, float]]:
        """Closed UTC days as (day start, close), oldest first."""
        today, out = int(now // DAY) * DAY, {}
        for k in range(8):                                 # 300 a page: back to 2021, as the rule was tested
            end = today - k * 290 * DAY
            rows = self._get(f"{self.COINBASE}/products/{product}/candles",
                             {"granularity": DAY, "start": iso(end - 290 * DAY), "end": iso(end)})
            out.update({int(r[0]): float(r[4]) for r in rows})
        return sorted((t, c) for t, c in out.items() if t < today)


class PerpsSleeve:
    name = "perps"

    def __init__(self, cfg: dict, store: SleeveStore, venue, guard: Optional[Guard] = None) -> None:
        self.store, self.venue = store, venue
        self.guard = guard or Guard(self.name, store, str(cfg.get("mode", "paper")), float(cfg.get("stop_usd", 10.0)))
        if self.guard.mode != "paper" or str(cfg.get("mode", "paper")) != "paper":
            raise ValueError("perps is paper only: it has no order path")
        self.stake = float(cfg.get("notional_usd", NOTIONAL))
        self.every = float(cfg.get("tick_s", 60))
        self.series = tuple(sorted(set(BOUNCE.values()) | set(TREND) | set(FUNDING)))

    # ------------------------------------------------------------------ book
    def _open(self, rule: str) -> list[dict]:
        return self.store.positions(f"paper:{rule}", open_only=True)

    def _enter(self, rule: str, ticker: str, side: str, q: dict, now: float, **raw: Any) -> None:
        px = q["ask"] if side == "long" else q["bid"]
        size = round(self.stake / px, 2)
        self.store.open_position(f"paper:{rule}", ticker, side, size, px, round(size * px, 4), now, grp=rule, raw=raw)
        self.store.log("enter", market=ticker, ts=now, rule=rule, side=side, price=px, size=size, **raw)
        log.info("[paper] %s %s %s %.2f @ %.4f", rule, side, ticker, size, px)

    def _value(self, p: dict, q: dict, funding: float) -> float:
        """Dollars this position has made if closed now: price, both fees, funding."""
        s, px = (1.0, q["bid"]) if p["side"] == "long" else (-1.0, q["ask"])
        entry, size = float(p["price"]), float(p["size"])
        return size * (s * (px - entry) - TAKER_FEE * (entry + px)) - s * size * entry * funding

    def _funding(self, p: dict, now: float) -> float:
        """Sum of funding rates since the entry; a positive rate is paid by longs."""
        return sum(r for _, r in self.venue.funding(p["market"], float(p["opened"]), now))

    def _exit(self, p: dict, q: dict, how: str, now: float) -> None:
        f = self._funding(p, now)
        pnl = round(self._value(p, q, f), 4)
        self.store.update_position(p["id"], closed=now, proceeds=round(float(p["cost"]) + pnl, 4), pnl=pnl, how=how,
                                   raw={**p["raw"], "funding": f, "exit": q["bid"] if p["side"] == "long" else q["ask"]})
        self.store.log("exit", market=p["market"], ts=now, rule=p["grp"], how=how, pnl=pnl, funding=f)
        log.info("[paper] %s closed %s: %s %+.2f", p["grp"], p["market"], how, pnl)

    # ------------------------------------------------------------------ tick
    def tick(self, now: Optional[float] = None) -> None:
        now = time.time() if now is None else now
        if in_maintenance(now):
            return
        q = self.venue.quotes(self.series)
        self._part("stops", self._bounce_exits, q, now)
        day, into = int(now // DAY), now % DAY
        if into >= 120:                                    # the day's candle is final a moment after midnight UTC
            for coin in BOUNCE:
                if self.store.get_kv(f"day:{coin}", 0) < day:
                    self._part(f"bounce {coin}", self._bounce, coin, q, now, day)
            for rule, fn in (("trend_7d", self._trend), ("funding", self._carry)):
                if self.store.get_kv(f"day:{rule}", 0) < day:
                    self._part(rule, self._rebalance, rule, fn, q, now, day)
        if now - (self.store.get_kv("marked") or {}).get("t", 0) >= 600:
            self._part("marks", self._mark, q, now)

    def _part(self, what: str, fn, *a) -> None:
        try:
            fn(*a)
        except Exception as exc:                           # noqa: BLE001 — tried again next minute
            log.warning("%s failed: %r", what, exc)
            if self.store.get_kv("last_error") != f"{what}: {exc!r}"[:200]:
                self.store.set_kv("last_error", f"{what}: {exc!r}"[:200])
                self.store.log("error", where=what, err=repr(exc)[:200])

    def _bounce_exits(self, q: dict, now: float) -> None:
        for p in self._open("bounce_short"):
            x = q.get(p["market"])
            if x is None:
                continue
            entry = float(p["price"])
            how = ("stop" if x["ask"] >= entry * (1 + STOP) else "target" if x["ask"] <= entry * (1 - TARGET)
                   else "time" if now - float(p["opened"]) >= MAX_DAYS * DAY else None)
            if how:
                self._exit(p, x, how, now)

    def _bounce(self, coin: str, q: dict, now: float, day: int) -> None:
        rows = self.venue.daily_closes(coin, now)
        if not rows or rows[-1][0] != (day - 1) * DAY:     # yesterday's candle is not out yet: ask again
            return
        sig = bounce_signal([c for _, c in rows])
        if sig is None:
            return
        ticker, seen = BOUNCE[coin], self.store.get_kv(f"last:{coin}", 0)
        what = "no signal"
        if sig["fires"]:
            if day - 1 - seen < MAX_DAYS and seen:
                what = "signal, but within 14 days of the last trade"
            elif now % DAY > ENTRY_LATE_S:
                what = "signal seen too late in the day"
            elif ticker not in q:
                return                                     # no sane quote yet: ask again
            else:
                self._enter("bounce_short", ticker, "short", q[ticker], now, signal_day=day - 1)
                self.store.set_kv(f"last:{coin}", day - 1)
                what = "SHORT"
        self.store.set_kv(f"day:{coin}", day)
        self.store.set_kv(f"signal:{coin}", {"day": iso((day - 1) * DAY)[:10], "result": what, **sig})
        self.store.log("signal", market=ticker, ts=now, coin=coin, result=what, **sig)

    def _trend(self, now: float) -> dict[str, Optional[str]]:
        out: dict[str, Optional[str]] = {}
        for t in TREND:
            c = self.venue.hourly_closes(t, now, 172)
            old = [p for ts, p in c if ts <= now - 168 * 3600]
            if old and now - c[-1][0] < 3 * 3600:
                out[t] = "long" if c[-1][1] > old[-1] else "short"
        return out

    def _carry(self, now: float) -> dict[str, Optional[str]]:
        out: dict[str, Optional[str]] = {}
        for t in FUNDING:
            r = [x for _, x in self.venue.funding(t, now - 2 * DAY, now)][-3:]
            if len(r) == 3:
                m = sum(r) / 3
                out[t] = "short" if m > FUNDING_MIN else "long" if m < -FUNDING_MIN else None
        return out

    def _rebalance(self, rule: str, fn, q: dict, now: float, day: int) -> None:
        """Once a day: hold what the rule says. A market it could not read keeps what it has."""
        want = fn(now)
        have = {p["market"]: p for p in self._open(rule)}
        for t, side in want.items():
            if t not in q or (t in have and have[t]["side"] == side):
                continue
            if t in have:
                self._exit(have[t], q[t], "flip" if side else "flat", now)
            if side:
                self._enter(rule, t, side, q[t], now)
        self.store.set_kv(f"day:{rule}", day)

    def _mark(self, q: dict, now: float) -> None:
        out: dict[str, Any] = {"t": now}
        for rule in RULES:
            out[rule] = round(sum(self._value(p, q[p["market"]], self._funding(p, now)) for p in self._open(rule)
                                  if p["market"] in q), 4)
        self.store.set_kv("marked", out)

    def run(self) -> None:
        stop = {"now": False}
        signal.signal(signal.SIGTERM, lambda *_: stop.update(now=True))
        log.warning("perps sleeve starting: mode=paper (no order path) notional=$%.2f", self.stake)
        self.store.log("start", mode="paper", reason="paper only")
        while not stop["now"]:
            t0 = time.time()
            self._part("tick", self.tick)
            end = t0 + self.every
            while not stop["now"] and time.time() < end:
                time.sleep(0.5)
        log.warning("sleeve stopping (paper)")


def report(store: SleeveStore, mode: str = "paper", stop_usd: float = 0.0, cfg: Optional[dict] = None) -> dict:
    marked, out = store.get_kv("marked") or {}, {}
    for rule in RULES:
        ps = store.positions(f"paper:{rule}")
        done = [p for p in ps if p["closed"] is not None]
        out[rule] = {"trades": len(ps), "open": [f"{p['side']} {p['market']} from {p['price']}" for p in ps
                                                if p["closed"] is None],
                     "closed_pnl": round(sum(float(p["pnl"] or 0) for p in done), 4),
                     "open_pnl_after_costs": marked.get(rule), "won": len([p for p in done if p["pnl"] > 0]),
                     "exits": {h: len([p for p in done if p["how"] == h]) for h in sorted({p["how"] for p in done})}}
    return {"mode": "paper only", "candidate": "bounce_short", "rules": out,
            "bounce_signal": {c: store.get_kv(f"signal:{c}") for c in BOUNCE},
            "marked_at": iso(marked["t"]) if marked else None, "last_error": store.get_kv("last_error")}
