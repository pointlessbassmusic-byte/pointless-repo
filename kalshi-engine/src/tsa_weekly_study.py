"""Kalshi's weekly TSA ladder (TSAW / KXTSAW) against a partial-sum model of
the days TSA has already posted: is the book slow to a weekly average whose
first days are public?  DATA ONLY — public reads, no orders, no keys.

A week's ladder ("weekly average TSA airport screenings above K for the week
ending <Sunday>") trades Monday ~10:00 ET to Sunday 23:59 ET and settles on
the mean of the seven daily checkpoint counts AS FIRST PUBLISHED. TSA posts
the counts Monday-Friday by 09:00 ET (Monday posts Friday-Sunday), so by
Friday morning four of the seven days are public and stay the only public
days until the close.

PRE-REGISTRATION: docs/TSA_WEEKLY_PREREG_2026-12-21.md (repo root), written
before any model probability met a price. Primary model, fixed there:
  R_t  = sum V1(d) / sum V(d - 364) over the 7 latest days posted by t
  x_d  = V1(d) if d is posted by t, else R_t * V(d - 364), d in Mon..Sun
  mu   = mean(x_d); sigma_h = RMS of (actual / mu' - 1) of the same model
         at the same horizon over the 52 latest weeks that ended before
         this one began (>= 20), floor 0.002
  P(avg > K) = 1 - Phi((K / mu - 1) / sigma_h)
V1 = first print (earliest archived snapshot showing the day), V = TSA's
per-year page (revised). A day is posted at A(d): 09:00 ET on the first
non-holiday weekday after d, delayed (never advanced) to the first archived
snapshot showing d when a snapshot taken after that still lacked it, or to
Kalshi's KXTSAD determination of d when that is later (Amendment 1).
Horizons: Tue/Wed/Thu/Fri 12:00 ET (H1-H4; 10:00 as first registered, moved
before any scoring by Amendment 1) and close - 2 h (H5); primary =
H3+H4+H5 pooled. Book: the latest hourly candle that ENDED at or before t
(no staleness cut: Amendment 1). Rows: 0 < bid < ask, ask in [0.03, 0.97]. Taker: YES at the ask when
p - ask >= 0.05, NO at 1 - bid when (1 - p) - (1 - bid) >= 0.05, one
contract per order, fee ceil-to-cent(0.07 P (1 - P)) per order, paid at the
market's result. PASS: >= 100 trades in >= 30 events, mean > 0 with
event-clustered t >= 2, positive in each chronological half, model Brier -
book Brier CI upper <= +0.002.

Secondary (reported, same bar): the daily KXTSAD ladder against
R_t * V(d - 364), whose markets close before their day is posted.

TSA data: tsa.gov refuses datacenter clients (Akamai 403), so every TSA
number comes from the Internet Archive's copies of the passenger-volumes
pages (per-year pages + the first snapshot of each UTC day).

Run: `python -m src.tsa_weekly_study` (fetch; cached under data/tsa_weekly/)
then `--analyse`.
"""
from __future__ import annotations

import argparse
import gzip
import json
import logging
import math
import os
import re
import statistics
import time
from bisect import bisect_right
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from typing import Callable, Optional

from .crypto_hourly_study import KALSHI, Fetcher, _clustered, _ts, phi
from .index_hourly_study import normalise_candle

log = logging.getLogger(__name__)

CACHE = os.path.join(os.path.dirname(__file__), "..", "data", "tsa_weekly")
WAYBACK = "https://web.archive.org"
TSA_PAGES = ("tsa.gov/travel/passenger-volumes", "tsa.gov/coronavirus/passenger-throughput")
WEEKLY_SERIES = ("KXTSAW", "TSAW")
DAILY_SERIES = "KXTSAD"
FIRST_WEEK = date(2023, 1, 1)          # first week-ending Sunday in the universe
SNAP_FROM = date(2021, 12, 1)
MARGIN = 0.05
TOL_S = math.inf   # Amendment 1: Kalshi omits candles for hours with no change, so the last one stands
SIGMA_WEEKS = 52
SIGMA_DAYS = 60
SIGMA_MIN_N = 20
SIGMA_FLOOR = 0.002
FIRST_PRINT_MAX_DAYS = 14             # a "first print" seen later than this is not trusted
DELAY_CHECK_DAYS = 7
SNAP_WINDOW_DAYS = 35                 # days kept per snapshot (the newest ones)
HORIZONS = ("H1", "H2", "H3", "H4", "H5")
HOUR_ET = 12      # Amendment 1 (before any scoring): Tue-Fri decisions at 12:00 ET, not 10:00
PRIMARY = ("H3", "H4", "H5")
DAILY_HORIZONS = ("noon", "late")


# ------------------------------------------------------------------ calendar (no tzdata needed)
def _nth_weekday(y: int, m: int, wd: int, n: int) -> date:
    d = date(y, m, 1)
    d += timedelta(days=(wd - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def _last_weekday(y: int, m: int, wd: int) -> date:
    d = date(y, m + 1, 1) - timedelta(days=1) if m < 12 else date(y, 12, 31)
    return d - timedelta(days=(d.weekday() - wd) % 7)


def _dst(ts: float) -> bool:
    """US Eastern daylight time: 2nd Sunday of March 07:00Z to 1st Sunday of November 06:00Z."""
    y = datetime.fromtimestamp(ts, timezone.utc).year
    start = datetime.combine(_nth_weekday(y, 3, 6, 2), datetime.min.time(), timezone.utc) + timedelta(hours=7)
    end = datetime.combine(_nth_weekday(y, 11, 6, 1), datetime.min.time(), timezone.utc) + timedelta(hours=6)
    return start.timestamp() <= ts < end.timestamp()


def et_ts(d: date, hour: int, minute: int = 0) -> float:
    """Unix time of a US Eastern wall-clock time."""
    naive = datetime(d.year, d.month, d.day, hour, minute, tzinfo=timezone.utc).timestamp()
    est = naive + 5 * 3600
    return est - 3600 if _dst(est - 3600) else est


def et_date(ts: float) -> date:
    off = 4 if _dst(ts) else 5
    return datetime.fromtimestamp(ts - off * 3600, timezone.utc).date()


@lru_cache(maxsize=None)
def federal_holidays(y: int) -> frozenset:
    fixed = [date(y, 1, 1), date(y, 7, 4), date(y, 11, 11), date(y, 12, 25)]
    if y >= 2021:
        fixed.append(date(y, 6, 19))
    out = set()
    for d in fixed:
        out.add(d - timedelta(days=1) if d.weekday() == 5 else d + timedelta(days=1) if d.weekday() == 6 else d)
    out |= {_nth_weekday(y, 1, 0, 3), _nth_weekday(y, 2, 0, 3), _last_weekday(y, 5, 0), _nth_weekday(y, 9, 0, 1),
            _nth_weekday(y, 10, 0, 2), _nth_weekday(y, 11, 3, 4)}
    if date(y + 1, 1, 1).weekday() == 5:          # next New Year's Day observed on this Dec 31
        out.add(date(y, 12, 31))
    return frozenset(out)


def rule_time(d: date) -> float:
    """TSA: "updated Monday through Friday by 9 a.m." -> 09:00 ET on the first
    weekday after d that is not a federal holiday."""
    n = d + timedelta(days=1)
    while n.weekday() >= 5 or n in federal_holidays(n.year):
        n += timedelta(days=1)
    return et_ts(n, 9)


# ------------------------------------------------------------------ TSA pages
_TR = re.compile(r"<tr.*?</tr>", re.S)
_TD = re.compile(r"<td([^>]*)>(.*?)</td>", re.S)
_DATE = re.compile(r"^\s*(\d{1,2}/\d{1,2}/\d{4})\s*$")


def _digits(s: str) -> Optional[int]:
    x = re.sub(r"[^0-9]", "", s)
    return int(x) if x else None


def parse_page(html: str) -> dict[date, int]:
    """{day: count} from any vintage of the page: the 2020-23 layout (a date
    column plus one column per year; the day's own year is its count) or the
    2024- layout (Date, Numbers)."""
    out = {}
    for tr in _TR.findall(html):
        cells = [(a, re.sub(r"<[^>]+>", "", b).strip()) for a, b in _TD.findall(tr)]
        di = next((i for i, (_, t) in enumerate(cells) if _DATE.match(t)), None)
        if di is None:
            continue
        d = datetime.strptime(cells[di][1].strip(), "%m/%d/%Y").date()
        val = None
        if any("throughput" in a for a, _ in cells):
            val = next((_digits(t) for a, t in cells if f"field-{d.year}-throughput" in a and _digits(t)), None)
        elif di + 1 < len(cells):
            val = _digits(cells[di + 1][1])
        if val:
            out[d] = val
    return out


def snapshot_record(ts: float, html: str, window: int = SNAP_WINDOW_DAYS) -> Optional[dict]:
    vals = parse_page(html)
    if not vals:
        return None
    top = max(vals)
    lo = top - timedelta(days=window)
    return {"ts": ts, "lo": lo.isoformat(), "vals": {d.isoformat(): v for d, v in vals.items() if d >= lo}}


class TSAData:
    """First prints, revised values and posting times, built only from what
    the archive shows (snapshots may delay a day's posting, never advance it)."""

    def __init__(self, final: dict[date, int], snaps: list[dict], determined: Optional[dict[date, float]] = None):
        self.final = final
        snaps = sorted(snaps, key=lambda s: s["ts"])
        self.snaps = [(s["ts"], date.fromisoformat(s["lo"]), {date.fromisoformat(k): v for k, v in s["vals"].items()})
                      for s in snaps]
        first, seen = {}, {}
        for ts, _, vals in self.snaps:
            for d, v in vals.items():
                if d not in first:
                    first[d], seen[d] = v, ts
        self.first_seen = seen
        self.v1: dict[date, int] = {}
        self.flagged: set[date] = set()
        for d in set(final) | set(first):
            if d in first and seen[d] - et_ts(d + timedelta(days=1), 0) <= FIRST_PRINT_MAX_DAYS * 86400:
                self.v1[d] = first[d]
            elif d in final:
                self.v1[d] = final[d]
                self.flagged.add(d)
        self.avail: dict[date, float] = {}
        self.delayed = 0
        self.early = 0
        self.late_by_kalshi = 0
        stamps = [s[0] for s in self.snaps]
        for d in self.v1:
            a = rule_time(d)
            i = bisect_right(stamps, a - 1e-9)
            last_missing = None
            j = i
            while j < len(self.snaps) and self.snaps[j][0] <= a + DELAY_CHECK_DAYS * 86400:
                ts, lo, vals = self.snaps[j]
                if lo <= d and d not in vals:
                    last_missing = j
                j += 1
            if last_missing is not None:
                self.delayed += 1
                later = [s[0] for s in self.snaps[last_missing + 1:] if d in s[2]]
                a = later[0] if later else math.inf
            if d in seen and seen[d] < rule_time(d):
                self.early += 1
            det = (determined or {}).get(d)
            if det is not None and det > a:         # Kalshi had the number only by then: an upper bound
                self.late_by_kalshi += 1
                a = det
            self.avail[d] = a

    def posted(self, d: date, t: float) -> bool:
        return self.avail.get(d, math.inf) <= t and d in self.v1

    def yoy(self, t: float, n: int = 7) -> Optional[float]:
        """Sum of the n latest posted first prints over the same weekdays 52 weeks earlier."""
        got, d = [], et_date(t)
        for _ in range(60):
            if self.posted(d, t) and (d - timedelta(days=364)) in self.final:
                got.append(d)
                if len(got) == n:
                    break
            d -= timedelta(days=1)
        if len(got) < n:
            return None
        return sum(self.v1[x] for x in got) / sum(self.final[x - timedelta(days=364)] for x in got)


# ------------------------------------------------------------------ models
def week_days(sunday: date) -> list[date]:
    return [sunday - timedelta(days=6 - i) for i in range(7)]


def horizon_time(sunday: date, h: str, hour: int = HOUR_ET) -> float:
    if h == "H5":
        return et_ts(sunday, 21, 59)               # close (23:59 ET) - 2 h
    return et_ts(sunday - timedelta(days=6) + timedelta(days=HORIZONS.index(h) + 1), hour)


def weekly_forecast(tsa: TSAData, sunday: date, t: float) -> Optional[tuple[float, int]]:
    """(mu, days posted) for the week ending `sunday`, using only what was posted by t."""
    r = tsa.yoy(t)
    if r is None:
        return None
    xs, k = [], 0
    for d in week_days(sunday):
        if tsa.posted(d, t):
            xs.append(tsa.v1[d])
            k += 1
        elif (d - timedelta(days=364)) in tsa.final:
            xs.append(r * tsa.final[d - timedelta(days=364)])
        else:
            return None
    return statistics.mean(xs), k


def week_actual(tsa: TSAData, sunday: date) -> Optional[float]:
    days = week_days(sunday)
    if not all(d in tsa.v1 for d in days):
        return None
    return statistics.mean(tsa.v1[d] for d in days)


class WeeklyModel:
    def __init__(self, tsa: TSAData, hour: int = HOUR_ET):
        self.tsa = tsa
        self.hour = hour
        self._resid: dict[tuple, Optional[float]] = {}
        self._fc: dict[tuple, Optional[tuple]] = {}

    def forecast(self, sunday: date, t: float) -> Optional[tuple[float, int]]:
        if (sunday, t) not in self._fc:
            self._fc[(sunday, t)] = weekly_forecast(self.tsa, sunday, t)
        return self._fc[(sunday, t)]

    def resid(self, sunday: date, h: str) -> Optional[float]:
        key = (sunday, h)
        if key not in self._resid:
            f = self.forecast(sunday, horizon_time(sunday, h, self.hour))
            a = week_actual(self.tsa, sunday)
            self._resid[key] = None if f is None or a is None else a / f[0] - 1.0
        return self._resid[key]

    def sigma(self, sunday: date, h: str) -> Optional[float]:
        """RMS relative error over the latest SIGMA_WEEKS weeks that ended before this week began."""
        out, s = [], sunday - timedelta(days=7)
        for _ in range(SIGMA_WEEKS):
            r = self.resid(s, h)
            if r is not None:
                out.append(r)
            s -= timedelta(days=7)
        if len(out) < SIGMA_MIN_N:
            return None
        return max(math.sqrt(sum(x * x for x in out) / len(out)), SIGMA_FLOOR)

    def prob(self, sunday: date, h: str, t: float, strike: float) -> Optional[tuple[float, int]]:
        f = self.forecast(sunday, t)
        sig = self.sigma(sunday, h)
        if f is None or sig is None:
            return None
        return 1.0 - phi((strike / f[0] - 1.0) / sig), f[1]


def daily_horizon_time(d: date, h: str) -> float:
    return et_ts(d, 12) if h == "noon" else et_ts(d + timedelta(days=1), 4, 59)   # close 06:59 ET - 2 h


class DailyModel:
    def __init__(self, tsa: TSAData):
        self.tsa = tsa
        self._resid: dict[tuple, Optional[float]] = {}

    def forecast(self, d: date, t: float) -> Optional[float]:
        if self.tsa.posted(d, t):
            raise AssertionError("a daily market never trades after its day is posted")
        r = self.tsa.yoy(t)
        base = self.tsa.final.get(d - timedelta(days=364))
        return None if r is None or base is None else r * base

    def resid(self, d: date, h: str) -> Optional[float]:
        if (d, h) not in self._resid:
            f = self.forecast(d, daily_horizon_time(d, h))
            a = self.tsa.v1.get(d)
            self._resid[(d, h)] = None if f is None or a is None else a / f - 1.0
        return self._resid[(d, h)]

    def sigma(self, d: date, h: str, t: float) -> Optional[float]:
        out, x = [], d - timedelta(days=1)
        for _ in range(SIGMA_DAYS * 2):
            if len(out) == SIGMA_DAYS:
                break
            if self.tsa.posted(x, t):                 # the error is only known once the day is posted
                r = self.resid(x, h)
                if r is not None:
                    out.append(r)
            x -= timedelta(days=1)
        if len(out) < SIGMA_MIN_N:
            return None
        return max(math.sqrt(sum(v * v for v in out) / len(out)), SIGMA_FLOOR)

    def prob(self, d: date, h: str, t: float, strike: float) -> Optional[float]:
        f, sig = self.forecast(d, t), self.sigma(d, h, t)
        if f is None or sig is None:
            return None
        return 1.0 - phi((strike / f - 1.0) / sig)


# ------------------------------------------------------------------ book + fee
def quote(candles: list[dict], ts: float, tol: float = TOL_S) -> tuple[Optional[float], Optional[float]]:
    """(bid, ask) from the latest hourly candle that ENDED at or before ts, within tol.
    Kalshi returns no candle for an hour in which neither quote nor price moved
    (every one of 22,047 gaps checked opens at the previous close), so the
    latest candle is the standing quote however old it is."""
    best = None
    for c in candles:
        end = c.get("end_period_ts")
        if end is None or end > ts or ts - end > tol:
            continue
        if best is None or end > best["end_period_ts"]:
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


def order_fee(price: float, contracts: int = 1, rate: float = 0.07) -> float:
    """Kalshi taker fee as charged: ceil-to-cent once per order (cf. sportsbot
    exchanges/kalshi.py kalshi_taker_fee)."""
    return math.ceil(round(rate * contracts * price * (1.0 - price) * 100.0, 6)) / 100.0


def marginal_fee(price: float, rate: float = 0.07) -> float:
    return rate * price * (1.0 - price)


# ------------------------------------------------------------------ strikes
def strike_of(m: dict) -> Optional[float]:
    if m.get("floor_strike") not in (None, ""):
        return float(m["floor_strike"])
    hit = re.search(r"above ([\d.,]+)( million)?", m.get("rules_primary") or "")
    if not hit:
        return None
    x = float(hit.group(1).replace(",", "").rstrip("."))
    return x * 1e6 if hit.group(2) else x


def event_date(event_ticker: str) -> Optional[date]:
    try:
        return datetime.strptime(event_ticker.split("-")[1][:7], "%y%b%d").date()
    except (IndexError, ValueError):
        return None


# ------------------------------------------------------------------ fetch
def _slim_candle(c: dict) -> dict:
    n = normalise_candle(c)
    return {"end_period_ts": n.get("end_period_ts"),
            "yes_bid": {"close_dollars": (n.get("yes_bid") or {}).get("close_dollars")},
            "yes_ask": {"close_dollars": (n.get("yes_ask") or {}).get("close_dollars")}}


def fetch_kalshi(series: tuple, out_name: str, first: date, fetcher=None, cache_dir: str = CACHE) -> str:
    """Every settled event of `series` dated >= first, with hourly candles of
    every strike over its whole life. Resumable."""
    f = fetcher or Fetcher(pause=0.6)
    os.makedirs(cache_dir, exist_ok=True)
    path = os.path.join(cache_dir, out_name)
    done = set()
    if os.path.exists(path):
        with open(path) as fh:
            done = {json.loads(x)["event"] for x in fh if x.strip()}
    by: dict[str, dict] = {}
    for s in series:
        for url, extra, hist in ((f"{KALSHI}/markets", {"status": "settled"}, False),
                                 (f"{KALSHI}/historical/markets", {}, True)):
            cursor = None
            while True:
                params = {"series_ticker": s, "limit": 1000, **extra}
                if cursor:
                    params["cursor"] = cursor
                data = f._get(url, params) or {}
                for m in data.get("markets") or []:
                    if m.get("result") not in ("yes", "no"):
                        continue
                    by.setdefault(m["ticker"], dict(m, _hist=hist))
                cursor = data.get("cursor")
                if not cursor or not data.get("markets"):
                    break
    events: dict[str, list] = defaultdict(list)
    for m in by.values():
        d = event_date(m["event_ticker"])
        if d and d >= first:
            events[m["event_ticker"]].append(m)
    with open(path, "a") as out:
        for ev in sorted(events, reverse=True):
            if ev in done:
                continue
            rows = []
            for m in events[ev]:
                span = {"start_ts": int(_ts(m["open_time"]) - 3600), "end_ts": int(_ts(m["close_time"])),
                        "period_interval": 60}
                series_t = m["event_ticker"].split("-")[0]
                url = (f"{KALSHI}/historical/markets/{m['ticker']}/candlesticks" if m["_hist"]
                       else f"{KALSHI}/series/{series_t}/markets/{m['ticker']}/candlesticks")
                try:
                    data = f._get(url, span) or {}
                except Exception as exc:  # noqa: BLE001 — a strike with no candles is a strike with no rows
                    log.debug("no candles %s: %s", m["ticker"], exc)
                    data = {}
                rows.append({"ticker": m["ticker"], "strike": strike_of(m), "type": m.get("strike_type"),
                             "result": m["result"], "open": _ts(m["open_time"]), "close": _ts(m["close_time"]),
                             "settled": _ts(m.get("settlement_ts")), "timer": m.get("settlement_timer_seconds"),
                             "candles": [_slim_candle(c) for c in data.get("candlesticks") or []]})
            out.write(json.dumps({"event": ev, "date": event_date(ev).isoformat(),
                                  "close": max(r["close"] for r in rows), "markets": rows}) + "\n")
            out.flush()
            log.info("fetched %s (%d strikes)", ev, len(rows))
    return path


def _wayback_get(session, url: str, params=None, tries=(5, 15, 30, 60, None)):
    for w in tries:
        try:
            r = session.get(url, params=params, timeout=60)
            if r.status_code == 200:
                return r
            if r.status_code == 404:
                return None
        except Exception:  # noqa: BLE001 — the archive is slow and flaky; retry reads
            pass
        if w is None:
            return None
        time.sleep(w)


def _html(content: bytes) -> str:
    if content[:2] == b"\x1f\x8b":
        content = gzip.decompress(content)
    return content.decode("utf-8", errors="replace")


def fetch_tsa(cache_dir: str = CACHE, raw_dir: Optional[str] = None, session=None,
              today: Optional[date] = None) -> str:
    """TSA per-year pages and the first archived snapshot of each UTC day,
    from the Wayback Machine. Raw HTML is kept under raw_dir as <ts>.html."""
    import requests
    s = session or requests.Session()
    s.headers.setdefault("User-Agent", "Mozilla/5.0 (research; read-only)")
    today = today or datetime.now(timezone.utc).date()
    raw_dir = raw_dir or os.path.join(cache_dir, "snaps")
    os.makedirs(raw_dir, exist_ok=True)

    def cdx(url, **kw):
        r = _wayback_get(s, f"{WAYBACK}/cdx/search/cdx",
                         {"url": url, "output": "json", "filter": "statuscode:200", **kw})
        try:
            return (r.json() if r is not None and r.text.strip() else [[]])[1:]
        except ValueError:
            return []

    def page(ts, orig, name=None):
        f = os.path.join(raw_dir, name or f"{ts}.html")
        if os.path.exists(f):
            with open(f, encoding="utf-8", errors="replace") as fh:
                return fh.read()
        r = _wayback_get(s, f"{WAYBACK}/web/{ts}id_/{orig}")
        if r is None:
            return None
        html = _html(r.content)
        with open(f, "w") as fh:
            fh.write(html)
        return html

    final: dict[date, int] = {}
    for y in range(SNAP_FROM.year, today.year + 1):
        rows = cdx(f"{TSA_PAGES[0]}/{y}") if y < today.year else cdx(TSA_PAGES[0], **{"from": y, "to": y})
        if rows:
            html = page(rows[-1][1], rows[-1][2], f"year{y}_{rows[-1][1]}.html")
            final.update({d: v for d, v in parse_page(html or "").items() if d.year == y})
    first_of_day: dict[str, tuple] = {}
    for y in range(SNAP_FROM.year, today.year + 1):
        for url in TSA_PAGES:
            for r in cdx(url, **{"from": y, "to": y}):
                if len(r) > 2 and r[1][:8] >= SNAP_FROM.strftime("%Y%m%d"):
                    first_of_day.setdefault(r[1][:8], (r[1], r[2]))
    snaps = []
    for day, (ts, orig) in sorted(first_of_day.items()):
        html = page(ts, orig)
        rec = snapshot_record(datetime.strptime(ts, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc).timestamp(),
                              html) if html else None
        if rec:
            snaps.append(rec)
    path = os.path.join(cache_dir, "tsa.json")
    with open(path, "w") as fh:
        json.dump({"final": {d.isoformat(): v for d, v in sorted(final.items())}, "snaps": snaps}, fh)
    return path


def determinations(daily: list[dict]) -> dict[date, float]:
    """When Kalshi determined each KXTSAD day (settlement_ts - settlement timer):
    TSA had posted the day by then, so it bounds the posting time from above."""
    out = {}
    for e in daily:
        ts = [m["settled"] - float(m.get("timer") or 0) for m in e["markets"] if m.get("settled")]
        if ts:
            out[date.fromisoformat(e["date"])] = min(ts)
    return out


def load_tsa(cache_dir: str = CACHE, determined: Optional[dict[date, float]] = None) -> TSAData:
    with open(os.path.join(cache_dir, "tsa.json")) as fh:
        raw = json.load(fh)
    return TSAData({date.fromisoformat(k): v for k, v in raw["final"].items()}, raw["snaps"], determined)


def load_events(name: str, cache_dir: str = CACHE) -> list[dict]:
    path = os.path.join(cache_dir, name)
    if not os.path.exists(path):
        return []
    seen, out = set(), []
    with open(path) as fh:
        for line in fh:
            try:
                e = json.loads(line)
            except json.JSONDecodeError:
                continue
            if e["event"] not in seen:
                seen.add(e["event"])
                out.append(e)
    return sorted(out, key=lambda e: e["date"])


# ------------------------------------------------------------------ score
def weekly_rows(events: list[dict], model: WeeklyModel) -> list[tuple]:
    """(event, sunday, horizon, k, y, p, bid, ask) per scorable strike and horizon."""
    out = []
    for e in events:
        sunday = date.fromisoformat(e["date"])
        if sunday < FIRST_WEEK:
            continue
        for h in HORIZONS:
            t = e["close"] - 7200 if h == "H5" else horizon_time(sunday, h, model.hour)
            for m in e["markets"]:
                if m.get("strike") is None or m.get("type") not in (None, "greater"):
                    continue
                bid, ask = quote(m["candles"], t)
                if bid is None or ask is None or not bid < ask or not 0.03 <= ask <= 0.97:
                    continue
                pk = model.prob(sunday, h, t, float(m["strike"]))
                if pk is None:
                    continue
                out.append((e["event"], sunday, h, pk[1], 1.0 if m["result"] == "yes" else 0.0, pk[0], bid, ask))
    return out


def daily_rows(events: list[dict], model: DailyModel) -> list[tuple]:
    out = []
    for e in events:
        d = date.fromisoformat(e["date"])
        for h in DAILY_HORIZONS:
            t = e["close"] - 7200 if h == "late" else daily_horizon_time(d, h)
            for m in e["markets"]:
                if m.get("strike") is None:
                    continue
                bid, ask = quote(m["candles"], t)
                if bid is None or ask is None or not bid < ask or not 0.03 <= ask <= 0.97:
                    continue
                p = model.prob(d, h, t, float(m["strike"]))
                if p is None:
                    continue
                out.append((e["event"], d, h, 0, 1.0 if m["result"] == "yes" else 0.0, p, bid, ask))
    return out


def trades(rs: list[tuple], margin: float = MARGIN, fee: Callable[[float], float] = order_fee) -> list[tuple]:
    """(event, date, net) for every taker trade the rule takes."""
    out = []
    for ev, d, _h, _k, y, p, bid, ask in rs:
        if p - ask >= margin:
            out.append((ev, d, y - ask - fee(ask)))
        no = 1.0 - bid
        if (1.0 - p) - no >= margin:
            out.append((ev, d, (1.0 - y) - no - fee(no)))
    return out


def score(rs: list[tuple], margin: float = MARGIN, fee: Callable[[float], float] = order_fee) -> dict:
    g = [r[0] for r in rs]
    diffs = [(r[5] - r[4]) ** 2 - ((r[6] + r[7]) / 2 - r[4]) ** 2 for r in rs]
    bd, bse = _clustered(diffs, g)
    tr = trades(rs, margin, fee)
    tm, tse = _clustered([t[2] for t in tr], [t[0] for t in tr])
    ds = sorted({t[1] for t in tr})
    cut = ds[len(ds) // 2] if ds else None
    halves = []
    for first in (True, False):
        sub = [t for t in tr if cut is not None and ((t[1] < cut) if first else (t[1] >= cut))]
        m, se = _clustered([t[2] for t in sub], [t[0] for t in sub])
        halves.append((len(sub), m, se))
    return {"rows": len(rs), "events": len(set(g)),
            "brier_model": statistics.mean((r[5] - r[4]) ** 2 for r in rs) if rs else None,
            "brier_book": statistics.mean(((r[6] + r[7]) / 2 - r[4]) ** 2 for r in rs) if rs else None,
            "brier_diff": bd, "brier_diff_se": bse,
            "trades": len(tr), "trade_events": len({t[0] for t in tr}), "mean": tm, "se": tse,
            "halves": halves, "cut": cut}


def verdict(s: dict) -> str:
    if s["trades"] < 100 or s["trade_events"] < 30:
        return "INCONCLUSIVE (< 100 trades or < 30 events)"
    t = s["mean"] / s["se"] if s["se"] else 0.0
    ok = (s["mean"] > 0 and t >= 2 and all(h[1] is not None and h[1] > 0 for h in s["halves"])
          and s["brier_diff"] is not None and s["brier_diff_se"] is not None
          and s["brier_diff"] + 1.96 * s["brier_diff_se"] <= 0.002)
    return "PASS" if ok else "FAIL"


def _line(name: str, s: dict) -> list[str]:
    if not s["rows"]:
        return [f"  {name}: no scorable rows"]
    t = s["mean"] / s["se"] if s["mean"] is not None and s["se"] else float("nan")
    half = ", ".join(f"n {n} {m:+.4f}" if m is not None else f"n {n} n/a" for n, m, _ in s["halves"])
    return [f"  {name}: {s['rows']} rows in {s['events']} events; Brier model {s['brier_model']:.4f} "
            f"book {s['brier_book']:.4f} diff {s['brier_diff']:+.4f} +- {1.96 * (s['brier_diff_se'] or 0):.4f}",
            f"    taker: {s['trades']} trades in {s['trade_events']} events, mean net "
            f"{s['mean'] if s['mean'] is not None else float('nan'):+.4f} +- {s['se'] or float('nan'):.4f}"
            f"/contract (t {t:.2f}); halves (cut {s['cut']}): {half}"]


def format_analysis(tsa: TSAData, weekly: list[dict], daily: list[dict]) -> str:
    wm = WeeklyModel(tsa)
    rs = weekly_rows(weekly, wm)
    lines = [f"TSA data: {len(tsa.final)} revised days, {len(tsa.snaps)} snapshots, {len(tsa.v1) - len(tsa.flagged)} "
             f"first prints ({len(tsa.flagged)} days fall back to revised); posting rule delayed by snapshots on "
             f"{tsa.delayed} days, beaten (posted before the rule) on {tsa.early}; Kalshi's KXTSAD determination "
             f"later than the rule on {tsa.late_by_kalshi} days",
             f"WEEKLY TSAW/KXTSAW: {len(weekly)} settled events fetched, "
             f"{len({e['event'] for e in weekly if date.fromisoformat(e['date']) >= FIRST_WEEK})} in the universe"]
    prim = [r for r in rs if r[2] in PRIMARY]
    s = score(prim)
    lines += _line("PRIMARY H3+H4+H5", s)
    lines.append(f"    VERDICT (pre-registered): {verdict(s)}")
    for h in HORIZONS:
        sub = [r for r in rs if r[2] == h]
        ks = sorted({r[3] for r in sub})
        lines += _line(f"{h} (days posted {ks})", score(sub))
    lines.append("  reported only (cannot pass):")
    lines += _line("primary, marginal fee", score(prim, fee=marginal_fee))
    for mg in (0.02, 0.10):
        lines += _line(f"primary, margin {mg:.2f}", score(prim, margin=mg))
    for y in sorted({r[1].year for r in prim}):
        lines += _line(f"primary, {y}", score([r for r in prim if r[1].year == y]))
    rs10 = weekly_rows(weekly, WeeklyModel(tsa, hour=10))
    lines += _line("primary at 10:00 ET (as first registered, before Amendment 1)",
                   score([r for r in rs10 if r[2] in PRIMARY]))
    rev = TSAData(tsa.final, [], None)
    rev.avail, rev.v1 = tsa.avail, {d: tsa.final.get(d, v) for d, v in tsa.v1.items()}
    lines += _line("primary, revised values in place of first prints",
                   score([r for r in weekly_rows(weekly, WeeklyModel(rev)) if r[2] in PRIMARY]))
    if daily:
        dm = DailyModel(tsa)
        drs = daily_rows(daily, dm)
        ds = score(drs)
        lines.append(f"DAILY KXTSAD (secondary): {len(daily)} settled events")
        lines += _line("noon + close-2h pooled", ds)
        lines.append(f"    VERDICT (pre-registered): {verdict(ds)}")
        for h in DAILY_HORIZONS:
            lines += _line(h, score([r for r in drs if r[2] == h]))
    return "\n".join(lines)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--analyse", action="store_true", help="score the cached fetch (offline)")
    ap.add_argument("--cache", default=CACHE)
    ap.add_argument("--raw-dir", default=None, help="where archived TSA pages are kept (<ts>.html)")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if not a.analyse:
        fetch_tsa(a.cache, a.raw_dir)
        fetch_kalshi(WEEKLY_SERIES, "weekly.jsonl", FIRST_WEEK - timedelta(days=7), cache_dir=a.cache)
        fetch_kalshi((DAILY_SERIES,), "daily.jsonl", date(2026, 1, 1), cache_dir=a.cache)
    daily = load_events("daily.jsonl", a.cache)
    print(format_analysis(load_tsa(a.cache, determinations(daily)), load_events("weekly.jsonl", a.cache), daily))


if __name__ == "__main__":
    main()
