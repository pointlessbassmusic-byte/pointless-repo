"""Kalshi's weekly 30-year mortgage-rate book (KXFRM / KX30YMORTW) against
free daily rate indices published before Freddie Mac's Thursday PMMS
release: is the daily index a leading reference for the book?
DATA ONLY — public reads, no orders, no keys.

PMMS (FRED MORTGAGE30US) is a Mon-Wed average of 30-year conforming rates,
released Thursday (10:00 ET until 2022-12-08, 12:00 ET after; Wednesday in a
holiday week). Optimal Blue's daily 30-year conforming lock index (FRED
OBMMIC30YF) prices nearly the same object, one business day behind; the
10-year Treasury (FRED DGS10) is the secondary reference.

PRE-REGISTRATION: docs/MORTGAGE_WEEKLY_PREREG_2026-12-21.md (repo root),
written before any Kalshi price was fetched. Primary model, fixed there:
  dx_t   = mean(ref over the current Mon-(release-1) window, usable at T)
           - mean(ref over the previous week's window)
  mu_t   = PMMS_{t-1} + beta_t * dx_t
  beta_t, sigma_t: OLS through the origin of dPMMS on dx over the 104 prior
           PMMS weeks (>= 52), each built at the same ET clock offset from
           its own release; sigma = residual sd, floor 0.02
  P(YES) = 1 - Phi((K + 0.005 - mu_t) / sigma_t)
A daily value dated D is usable from a fixed ET clock time on the first
business day after D (OBMMIC30YF 09:00, DGS10 16:30) — never earlier.
Decision H1 = min(release - 1 h, close); H2 = H1 - 24 h. Book: latest hourly
candle ENDED at or before T (and within 6 h); Kalshi stamps candles by end
time (checked against 1-minute candles, see the result doc).
Taker: YES at the ask when p - ask >= 0.05, NO at 1 - bid when
(1 - p) - (1 - bid) >= 0.05, one contract per order, net of the fee Kalshi
charges on that order, ceil_to_cent(0.07 p (1 - p)).
PASS: >= 60 scored events, >= 100 trades, mean > 0 with event-clustered
t >= 2, both chronological halves > 0, model Brier < book Brier with the CI
upper bound <= +0.002.

Run: `python -m src.mortgage_weekly_study [--cache DIR]` (fetch; every raw
response cached so a rerun is offline) then `--analyse`.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import math
import os
import re
import statistics
from bisect import bisect_right
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Optional

from .crypto_hourly_study import KALSHI, Fetcher, _clustered, _ts, phi
from .index_hourly_study import normalise_candle

log = logging.getLogger(__name__)

SERIES = ("KXFRM", "KX30YMORTW")
FRED = "https://fred.stlouisfed.org/graph/fredgraph.csv"
FRED_IDS = ("OBMMIC30YF", "DGS10", "MORTGAGE30US")
FRED_FROM = 2017                                    # OBMMIC30YF starts 2017-01-03; an empty range returns the whole series
CACHE = os.environ.get("MORTGAGE_STUDY_CACHE",
                       os.path.join(os.path.dirname(__file__), "..", "data", "mortgage_weekly"))

PUB_HOUR_ET = {"OBMMIC30YF": 9.0, "DGS10": 16.5}   # first business day after D, ET clock
CONSERVATIVE_OBMM_HOUR = 18.0                       # context arm C
RELEASE_SWITCH = date(2022, 12, 8)                  # 10:00 ET up to here, 12:00 ET after
LEAD_S = 3600
H2_SHIFT_S = 86400
STALE_S = 6 * 3600
TRAIN_N = 104
TRAIN_MIN = 52
SIGMA_FLOOR = 0.02
MARGIN = 0.05
TAKER_RATE = 0.07
MIN_EVENTS = 60
MIN_TRADES = 100


# ------------------------------------------------------------------ clock
def _nth_weekday(year: int, month: int, weekday: int, n: int) -> date:
    d = date(year, month, 1)
    d += timedelta(days=(weekday - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def _last_weekday(year: int, month: int, weekday: int) -> date:
    d = date(year, month + 1, 1) - timedelta(days=1) if month < 12 else date(year, 12, 31)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def et_offset_h(d: date, hour: float) -> int:
    """US Eastern UTC offset for an ET wall-clock time (2007+ DST rule)."""
    start = _nth_weekday(d.year, 3, 6, 2)       # second Sunday of March, 02:00
    end = _nth_weekday(d.year, 11, 6, 1)        # first Sunday of November, 02:00
    dst = (start < d < end) or (d == start and hour >= 2) or (d == end and hour < 2)
    return -4 if dst else -5


def et_to_ts(d: date, hour: float) -> float:
    base = datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp()
    return base + (hour - et_offset_h(d, hour)) * 3600


def ts_to_et(ts: float) -> tuple[date, float]:
    """(ET date, ET hour-of-day) of a UTC timestamp."""
    for off in (-4, -5):
        dt = datetime.fromtimestamp(ts + off * 3600, tz=timezone.utc)
        d, h = dt.date(), dt.hour + dt.minute / 60 + dt.second / 3600
        if et_offset_h(d, h) == off:
            return d, h
    dt = datetime.fromtimestamp(ts - 5 * 3600, tz=timezone.utc)   # the repeated hour in November
    return dt.date(), dt.hour + dt.minute / 60 + dt.second / 3600


def federal_holidays(year: int) -> set[date]:
    def observed(d: date) -> date:
        return d - timedelta(days=1) if d.weekday() == 5 else d + timedelta(days=1) if d.weekday() == 6 else d
    hs = {observed(date(year, 1, 1)), _nth_weekday(year, 1, 0, 3), _nth_weekday(year, 2, 0, 3),
          _last_weekday(year, 5, 0), observed(date(year, 7, 4)), _nth_weekday(year, 9, 0, 1),
          _nth_weekday(year, 10, 0, 2), observed(date(year, 11, 11)), _nth_weekday(year, 11, 3, 4),
          observed(date(year, 12, 25))}
    if year >= 2021:
        hs.add(observed(date(year, 6, 19)))
    return hs


def is_business_day(d: date) -> bool:
    return d.weekday() < 5 and d not in federal_holidays(d.year)


def next_business_day(d: date) -> date:
    d += timedelta(days=1)
    while not is_business_day(d):
        d += timedelta(days=1)
    return d


def usable_from(d: date, pub_hour: float) -> float:
    """First instant a daily value dated d may be used: pub_hour ET on the
    first business day after d."""
    return et_to_ts(next_business_day(d), pub_hour)


def release_instant(rd: date) -> float:
    return et_to_ts(rd, 10.0 if rd <= RELEASE_SWITCH else 12.0)


def survey_window(rd: date) -> list[date]:
    """Weekdays from the Monday of the release week to the day before release."""
    monday = rd - timedelta(days=rd.weekday())
    return [monday + timedelta(days=i) for i in range((rd - monday).days) if (monday + timedelta(days=i)).weekday() < 5]


# ------------------------------------------------------------------ model
class Reference:
    """A daily series that may be read only once published."""

    def __init__(self, obs: dict[date, float], pub_hour: float):
        self.obs = dict(obs)
        self.pub_hour = pub_hour
        self.days = sorted(obs)
        self.avail = [usable_from(d, pub_hour) for d in self.days]

    def usable(self, d: date, at: float) -> bool:
        return d in self.obs and usable_from(d, self.pub_hour) <= at

    def window_mean(self, days: list[date], at: float) -> Optional[float]:
        vals = [self.obs[d] for d in days if self.usable(d, at)]
        return statistics.mean(vals) if vals else None

    def latest(self, at: float) -> Optional[float]:
        i = bisect_right(self.avail, at) - 1          # publication time rises with the date
        return self.obs[self.days[i]] if i >= 0 else None


def delta_x(ref: Reference, releases: list[date], i: int, at: float) -> Optional[float]:
    if i < 1:
        return None
    cur = ref.window_mean(survey_window(releases[i]), at)
    if cur is None:
        cur = ref.latest(at)
    prev = ref.window_mean(survey_window(releases[i - 1]), at)
    return None if cur is None or prev is None else cur - prev


def same_clock(at: float, rd_from: date, rd_to: date) -> float:
    """The instant with the same ET clock offset from rd_to as `at` has from rd_from."""
    d, h = ts_to_et(at)
    return et_to_ts(rd_to + (d - rd_from), h)


def forecast(pmms: dict[date, float], ref: Optional[Reference], rd: date, at: float
             ) -> Optional[tuple[float, float, float]]:
    """(PMMS_{t-1}, mu_t, sigma_t) for the release on rd, decision at `at`.
    ref None = the zero-change arm. Uses only PMMS weeks before rd."""
    releases = sorted(pmms)
    if rd not in pmms:
        return None
    i = releases.index(rd)
    if i < 1:
        return None
    xs, ys = [], []
    for s in range(max(1, i - TRAIN_N), i):
        dy = pmms[releases[s]] - pmms[releases[s - 1]]
        if ref is None:
            xs.append(0.0)
            ys.append(dy)
            continue
        dx = delta_x(ref, releases, s, same_clock(at, rd, releases[s]))
        if dx is not None:
            xs.append(dx)
            ys.append(dy)
    if len(ys) < TRAIN_MIN:
        return None
    sxx = sum(x * x for x in xs)
    beta = sum(x * y for x, y in zip(xs, ys)) / sxx if sxx > 0 else 0.0
    sigma = max(math.sqrt(sum((y - beta * x) ** 2 for x, y in zip(xs, ys)) / (len(ys) - 1)), SIGMA_FLOOR)
    prev = pmms[releases[i - 1]]
    if ref is None:
        return prev, prev, sigma
    dx = delta_x(ref, releases, i, at)
    if dx is None:
        return None
    return prev, prev + beta * dx, sigma


def model_prob(strike: float, mu: float, sigma: float) -> float:
    p = 1.0 - phi((strike + 0.005 - mu) / sigma)
    return min(max(p, 0.001), 0.999)


# ------------------------------------------------------------------ fees
def fee_charged(price: float, rate: float = TAKER_RATE) -> float:
    """Kalshi's taker fee on a one-contract order: rounded UP to the cent."""
    return math.ceil(round(rate * price * (1.0 - price) * 100.0, 6)) / 100.0


def fee_marginal(price: float, rate: float = TAKER_RATE) -> float:
    return rate * price * (1.0 - price)


# ------------------------------------------------------------------ fetch
class CachedFetcher(Fetcher):
    """Every raw response is cached by URL + params, so reruns are offline."""

    def __init__(self, cache_dir: str, pause: float = 0.6, **kw):
        super().__init__(pause=pause, **kw)
        self.raw = os.path.join(cache_dir, "raw")
        os.makedirs(self.raw, exist_ok=True)

    def _path(self, url, params) -> str:
        key = url + "?" + "&".join(f"{k}={v}" for k, v in sorted((params or {}).items()))
        return os.path.join(self.raw, hashlib.sha1(key.encode()).hexdigest() + ".json")

    def _get(self, url, params=None):
        p = self._path(url, params)
        if os.path.exists(p):
            with open(p) as fh:
                return json.load(fh)
        data = super()._get(url, params)
        with open(p + ".tmp", "w") as fh:
            json.dump(data, fh)
        os.replace(p + ".tmp", p)
        return data

    def text(self, url, params) -> str:
        p = self._path(url, params)[:-5] + ".txt"
        if os.path.exists(p):
            with open(p) as fh:
                return fh.read()
        last = None
        for wait in (2.0, 4.0, 8.0, 16.0):
            try:
                # FRED drops requests that carry the study's custom User-Agent
                r = self.s.get(url, params=params, timeout=60, headers={"User-Agent": "python-requests"})
                r.raise_for_status()
                if r.text.strip():
                    with open(p, "w") as fh:
                        fh.write(r.text)
                    self.sleep(self.pause)
                    return r.text
            except Exception as exc:  # noqa: BLE001 — FRED drops big transfers; retry in chunks
                last = exc
            self.sleep(wait)
        raise RuntimeError(f"FRED read failed {params}: {last}")


def parse_fred(texts: list[str]) -> dict[date, float]:
    out = {}
    for t in texts:
        for line in t.splitlines()[1:]:
            parts = line.strip().split(",")
            if len(parts) != 2 or parts[1] in ("", "."):
                continue
            try:
                out[date.fromisoformat(parts[0])] = float(parts[1])
            except ValueError:
                continue
    return out


def fetch_fred(f: CachedFetcher, series: str, until: int) -> dict[date, float]:
    # one year per request: the whole-history CSV is cut off by the proxy
    return parse_fred([f.text(FRED, {"id": series, "cosd": f"{y}-01-01", "coed": f"{y}-12-31"})
                       for y in range(FRED_FROM, until + 1)])


def _strike(m: dict) -> Optional[float]:
    if m.get("floor_strike") is not None:
        return float(m["floor_strike"])
    hit = re.search(r"-T(\d+(?:\.\d+)?)$", m.get("ticker", ""))
    return float(hit.group(1)) if hit else None


def listing(f: CachedFetcher) -> list[dict]:
    """Settled events of both series, markets merged from /events and /historical/markets."""
    by: dict[str, dict] = {}
    for s in SERIES:
        cursor = None
        while True:
            params = {"series_ticker": s, "limit": 200, "with_nested_markets": "true"}
            if cursor:
                params["cursor"] = cursor
            data = f._get(f"{KALSHI}/events", params) or {}
            for e in data.get("events") or []:
                for m in e.get("markets") or []:
                    by.setdefault(m["event_ticker"], {"series": s, "markets": {}})["markets"].setdefault(
                        m["ticker"], dict(m, historical=False))
            cursor = data.get("cursor")
            if not cursor or not data.get("events"):
                break
        cursor = None
        while True:
            params = {"series_ticker": s, "limit": 1000}
            if cursor:
                params["cursor"] = cursor
            data = f._get(f"{KALSHI}/historical/markets", params) or {}
            for m in data.get("markets") or []:
                by.setdefault(m["event_ticker"], {"series": s, "markets": {}})["markets"][m["ticker"]] = \
                    dict(m, historical=True)
            cursor = data.get("cursor")
            if not cursor or not data.get("markets"):
                break
    out = []
    for ev, e in sorted(by.items()):
        ms = [m for m in e["markets"].values() if m.get("result") in ("yes", "no")]
        if ms:
            out.append({"event_ticker": ev, "series": e["series"], "markets": ms})
    return out


def candles(f: CachedFetcher, series: str, m: dict, start: float, end: float) -> list[dict]:
    span = {"start_ts": int(start), "end_ts": int(end), "period_interval": 60}
    data = {}
    if not m.get("historical"):
        try:
            data = f._get(f"{KALSHI}/series/{series}/markets/{m['ticker']}/candlesticks", span) or {}
        except Exception as exc:  # noqa: BLE001
            log.debug("live candles failed %s: %s", m["ticker"], exc)
    if not data.get("candlesticks"):
        try:
            data = f._get(f"{KALSHI}/historical/markets/{m['ticker']}/candlesticks", span) or {}
        except Exception as exc:  # noqa: BLE001 — a strike that never traded has no candles
            log.debug("no candles for %s: %s", m["ticker"], exc)
            data = {}
    return [normalise_candle(c) for c in data.get("candlesticks") or []]


def map_release(close_ts: float, releases: list[date]) -> Optional[date]:
    """Earliest PMMS release on or after the close's ET date (within 7 days)."""
    d, _ = ts_to_et(close_ts)
    i = bisect_right(releases, d - timedelta(days=1))
    if i < len(releases) and (releases[i] - d).days <= 7:
        return releases[i]
    return None


def results_agree(markets: list[dict], value: float) -> bool:
    """Every settled strike's result matches 'PMMS > K' for this value."""
    ks = [(_strike(m), m.get("result")) for m in markets]
    return bool(ks) and all(k is not None and (r == "yes") == (value > k + 1e-9) for k, r in ks)


def decision_times(rd: date, close_ts: float) -> tuple[float, float]:
    t1 = min(release_instant(rd) - LEAD_S, close_ts)
    return t1, t1 - H2_SHIFT_S


def fetch(cache_dir: str = CACHE, fetcher: Optional[CachedFetcher] = None) -> dict:
    f = fetcher or CachedFetcher(cache_dir)
    year = datetime.now(timezone.utc).year
    fred = {s: fetch_fred(f, s, year) for s in FRED_IDS}
    releases = sorted(fred["MORTGAGE30US"])
    events, dropped = [], []
    for e in listing(f):
        close = max(_ts(m.get("close_time")) or 0 for m in e["markets"])
        rd = map_release(close, releases)
        val = next((m.get("expiration_value") for m in e["markets"] if m.get("expiration_value")), None)
        try:
            val = float(str(val).rstrip("%")) if val is not None else None
        except ValueError:
            val = None
        if val is None and rd is not None and results_agree(e["markets"], fred["MORTGAGE30US"][rd]):
            val = fred["MORTGAGE30US"][rd]   # amendment 1: no value published, every result agrees with FRED
        if rd is None or val is None or abs(val - fred["MORTGAGE30US"][rd]) > 0.005:
            dropped.append({"event": e["event_ticker"], "release": str(rd), "value": val,
                            "fred": fred["MORTGAGE30US"].get(rd) if rd else None})
            continue
        t1, t2 = decision_times(rd, close)
        ms = []
        for m in e["markets"]:
            k = _strike(m)
            if k is None or m.get("strike_type") not in (None, "greater"):
                continue
            ms.append({"ticker": m["ticker"], "strike": k, "result": m["result"],
                       "candles": candles(f, e["series"], m, t2 - STALE_S - 3600, t1)})
        events.append({"event": e["event_ticker"], "series": e["series"], "release": rd.isoformat(),
                       "close": close, "value": val, "markets": ms})
        log.info("fetched %s -> PMMS %s (%d strikes)", e["event_ticker"], rd, len(ms))
    dump = {"fred": {s: {d.isoformat(): v for d, v in sorted(o.items())} for s, o in fred.items()},
            "events": events, "dropped": dropped}
    with open(os.path.join(cache_dir, "dump.json"), "w") as fh:
        json.dump(dump, fh)
    return dump


def load(cache_dir: str = CACHE) -> dict:
    with open(os.path.join(cache_dir, "dump.json")) as fh:
        return json.load(fh)


# ------------------------------------------------------------------ score
def quote(cs: list[dict], at: float) -> tuple[Optional[float], Optional[float]]:
    """Book at `at`: the latest candle ENDED at or before it, no older than STALE_S."""
    best = None
    for c in cs:
        end = float(c.get("end_period_ts") or 0)
        if end <= at and end >= at - STALE_S and (best is None or end > float(best["end_period_ts"])):
            best = c
    if best is None:
        return None, None

    def px(side):
        try:
            v = float((best.get(side) or {}).get("close_dollars"))
        except (TypeError, ValueError):
            return None
        return v if 0.0 < v < 1.0 else None
    return px("yes_bid"), px("yes_ask")


def product(rd: date) -> str:
    if rd < date(2022, 6, 23):
        return "2021-22 single strike"
    return "2022-24 ladder" if rd.year < 2025 else "2026 ladder"


def rows(dump: dict, arm: str = "OBMMIC30YF", horizon: int = 1,
         pub_hour: Optional[float] = None) -> list[tuple]:
    """(event, release date, y, p, bid, ask) per scorable strike."""
    fred = {s: {date.fromisoformat(d): v for d, v in o.items()} for s, o in dump["fred"].items()}
    pmms = fred["MORTGAGE30US"]
    ref = None if arm == "zero" else Reference(fred[arm], pub_hour if pub_hour is not None else PUB_HOUR_ET[arm])
    out = []
    for e in dump["events"]:
        rd = date.fromisoformat(e["release"])
        t1, t2 = decision_times(rd, e["close"])
        at = t1 if horizon == 1 else t2
        fc = forecast(pmms, ref, rd, at)
        if fc is None:
            continue
        _, mu, sigma = fc
        for m in e["markets"]:
            bid, ask = quote(m["candles"], at)
            if bid is None or ask is None or not bid < ask or not 0.03 <= ask <= 0.97:
                continue
            out.append((e["event"], rd, 1.0 if m["result"] == "yes" else 0.0,
                        model_prob(m["strike"], mu, sigma), bid, ask))
    return out


def trades(rs: list[tuple], margin: float = MARGIN, fee: Callable[[float], float] = fee_charged) -> list[tuple]:
    out = []
    for ev, d, y, p, bid, ask in rs:
        if p - ask >= margin:
            out.append((ev, d, y - ask - fee(ask)))
        no = 1.0 - bid
        if (1.0 - p) - no >= margin:
            out.append((ev, d, (1.0 - y) - no - fee(no)))
    return out


def score(rs: list[tuple], fee: Callable[[float], float] = fee_charged) -> dict:
    g = [r[0] for r in rs]
    diffs = [(r[3] - r[2]) ** 2 - ((r[4] + r[5]) / 2 - r[2]) ** 2 for r in rs]
    bd, bse = _clustered(diffs, g)
    tr = trades(rs, fee=fee)
    tm, tse = _clustered([t[2] for t in tr], [t[0] for t in tr])
    dates = sorted({t[1] for t in tr})
    cut = dates[len(dates) // 2] if dates else None
    halves = []
    for keep in (lambda d: d < cut, lambda d: d >= cut):
        sub = [t for t in tr if cut and keep(t[1])]
        halves.append((_clustered([t[2] for t in sub], [t[0] for t in sub])[0], len(sub)))
    return {"rows": len(rs), "events": len(set(g)),
            "brier_model": statistics.mean((r[3] - r[2]) ** 2 for r in rs) if rs else None,
            "brier_book": statistics.mean(((r[4] + r[5]) / 2 - r[2]) ** 2 for r in rs) if rs else None,
            "brier_diff": bd, "brier_diff_se": bse,
            "trades": len(tr), "trade_events": len({t[0] for t in tr}), "mean": tm, "se": tse,
            "halves": halves, "cut": cut}


def verdict(s: dict) -> str:
    d, dse = s.get("brier_diff"), s.get("brier_diff_se")
    book_wins = d is not None and dse and d / dse >= 2
    if s["events"] < MIN_EVENTS or s["trades"] < MIN_TRADES:
        if book_wins:
            return "FAIL (book Brier beats the model, t >= 2)"
        return f"INCONCLUSIVE ({s['events']} events < {MIN_EVENTS} or {s['trades']} trades < {MIN_TRADES})"
    t = s["mean"] / s["se"] if s["se"] else 0.0
    ok = (s["mean"] > 0 and t >= 2 and all(h is not None and h > 0 for h, _ in s["halves"])
          and d is not None and dse is not None and d < 0 and d + 1.96 * dse <= 0.002)
    return "PASS" if ok else "FAIL"


def _line(name: str, s: dict) -> list[str]:
    if not s["rows"]:
        return [f"  {name}: no scorable rows"]
    t = s["mean"] / s["se"] if s["mean"] is not None and s["se"] else float("nan")
    halves = ", ".join("n/a" if h is None else f"{h:+.4f} (n {n})" for h, n in s["halves"])
    return [f"  {name}: {s['rows']} rows in {s['events']} events",
            f"    Brier model {s['brier_model']:.4f}  book {s['brier_book']:.4f}  "
            f"diff {s['brier_diff']:+.4f} +- {1.96 * (s['brier_diff_se'] or 0):.4f} "
            f"(t {s['brier_diff'] / s['brier_diff_se'] if s['brier_diff_se'] else float('nan'):+.2f})",
            f"    taker (edge >= {MARGIN:.2f}): {s['trades']} trades in {s['trade_events']} events, "
            f"mean net {s['mean'] if s['mean'] is not None else float('nan'):+.4f} "
            f"+- {s['se'] or float('nan'):.4f}/contract (t {t:.2f}); halves split {s['cut']}: {halves}"]


def format_analysis(dump: dict) -> str:
    evs = dump["events"]
    lines = [f"KXFRM + KX30YMORTW weekly 30y mortgage vs daily indices: {len(evs)} settled events mapped "
             f"to PMMS, {len(dump['dropped'])} dropped (value mismatch / unmapped), "
             f"{sum(len(e['markets']) for e in evs)} strikes"]
    for h in (1, 2):
        lines.append(f"H{h} ({'release - 1 h, capped at close' if h == 1 else 'H1 - 24 h'})")
        for arm in ("OBMMIC30YF", "DGS10", "zero"):
            s = score(rows(dump, arm, h))
            lines += _line(f"{arm}{' (PRIMARY)' if arm == 'OBMMIC30YF' and h == 1 else ''}", s)
            if arm == "OBMMIC30YF" and h == 1:
                lines.append(f"    VERDICT (pre-registered): {verdict(s)}")
    lines.append("Context (cannot pass):")
    prim = rows(dump, "OBMMIC30YF", 1)
    lines += _line("D. primary at the marginal fee", score(prim, fee=fee_marginal))
    lines += _line("C. OBMM usable only from 18:00 ET next business day",
                   score(rows(dump, "OBMMIC30YF", 1, CONSERVATIVE_OBMM_HOUR)))
    for prod in ("2021-22 single strike", "2022-24 ladder", "2026 ladder"):
        lines += _line(f"B. {prod}", score([r for r in prim if product(r[1]) == prod]))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--analyse", action="store_true", help="score the cached fetch (offline)")
    ap.add_argument("--cache", default=CACHE, help="cache directory (raw responses + dump.json)")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    os.makedirs(a.cache, exist_ok=True)
    dump = load(a.cache) if a.analyse else fetch(a.cache)
    print(format_analysis(dump))


if __name__ == "__main__":
    main()
