"""Kalshi's weekly gas markets against AAA's daily print: does a daily
national average, public before the weekly book closes, lead that book?
DATA ONLY — public reads, no orders.

PRE-REGISTRATION: docs/GAS_WEEKLY_PREREG_2026-12-21.md (repo root), written
before any candle was fetched. Three arms:

  W  (primary) KXAAAGASW, the AAA Monday value, ladder events from 2026.
     AAA daily history = KXAAAGASD settlements (as gas_daily_study).
     Decisions at close - 2 h / - 74 h / - 122 h (Sun / Thu / Tue ~22:00 ET),
     last known AAA day L, horizon h = 1 / 4 / 6 days:
       P(V_T > K) = 1 - Phi((K - V_L - h mu_L) / sigma_h)
       mu_L    = mean of the 5 latest daily changes ending at L
       sigma_h = sd of h-day residuals V_s - V_{s-h} - h mu_{s-h}, s <= L,
                 60 latest, >= 20, floor $0.002
  E  KXGAS (EIA "All Grades - Conventional Areas") vs AAA: no AAA history
     before 2023-09-18 and KXGAS ended 2023-09-18 -> INCONCLUSIVE, no data.
  E' (secondary, cannot pass) KXGAS vs EIA's own last print (FRED
     GASALLCOVW) + 4-week drift, sigma over 26 prior weeks (>= 12).

Taker: YES at the ask when p - ask >= 0.05, NO at 1 - bid likewise; one
contract per order, fee ceil-to-cent per order (marginal fee reported as a
sensitivity). PASS (W, pooled horizons): >= 100 trades in >= 20 events,
mean > 0 with event-clustered t >= 2, both chronological halves > 0, model
Brier - book Brier CI upper <= +0.002.

Run: `python -m src.gas_weekly_study [--cache DIR]` (fetch) then `--analyse`.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import logging
import math
import os
import re
import statistics
import urllib.parse
from datetime import date, datetime, timedelta, timezone
from typing import Optional

from .crypto_hourly_study import KALSHI, Fetcher, _clustered, _ts, phi
from .index_hourly_study import normalise_candle

log = logging.getLogger(__name__)

SERIES_W = "KXAAAGASW"
SERIES_D = "KXAAAGASD"
SERIES_E = "KXGAS"
W_EVENT_PREFIX = "KXAAAGASW-26"          # the 2026 ladders; earlier events are single strikes
FRED_EIA = "https://fred.stlouisfed.org/graph/fredgraph.csv?id=GASALLCOVW"
CACHE = os.path.join(os.path.dirname(__file__), "..", "data", "gas_weekly")

HORIZONS = {"H1": (2 * 3600, 1), "H4": (74 * 3600, 4), "H6": (122 * 3600, 6)}
EIA_LEAD_S = 2 * 3600
TOL_S = 3600
CARRY_S = 24 * 3600          # exploratory only (prereg data note): quiet-hour carry-forward
MARGIN = 0.05
DRIFT_N = 5
SIGMA_N = 60
SIGMA_MIN_N = 20
SIGMA_FLOOR = 0.002
EIA_DRIFT_N = 4
EIA_SIGMA_N = 26
EIA_SIGMA_MIN_N = 12
FEE_RATE = 0.07
MIN_TRADES = 100
MIN_TRADE_EVENTS = 20


# ------------------------------------------------------------------ dates / fees
def target_date(event_ticker: str) -> Optional[date]:
    """KXAAAGASW-26DEC14, KXAAAGASW-26MAR16TH, GAS-22JUN13, AAAGASD-23SEP18-US."""
    try:
        return datetime.strptime(event_ticker.split("-")[1][:7], "%y%b%d").date()
    except (IndexError, ValueError):
        return None


def known_through(ts: float) -> date:
    """Latest AAA day whose figure is public at `ts`: day d counts once it is
    12:00 on d in US Eastern STANDARD time (UTC-5), conservative under DST."""
    est = datetime.fromtimestamp(ts, tz=timezone.utc) - timedelta(hours=5)
    return est.date() if est.hour >= 12 else est.date() - timedelta(days=1)


def fee_order(p: float, contracts: int = 1) -> float:
    """Kalshi taker fee for ONE order, rounded up to the cent (per order)."""
    raw = FEE_RATE * contracts * p * (1.0 - p)
    return math.ceil(round(raw * 100.0, 6)) / 100.0


def fee_marginal(p: float) -> float:
    return FEE_RATE * p * (1.0 - p)


# ------------------------------------------------------------------ AAA model (arm W)
def _deltas(values: dict[date, float]) -> dict[date, float]:
    return {d: values[d] - values[d - timedelta(days=1)]
            for d in values if d - timedelta(days=1) in values}


def _drift(delta: dict[date, float], at: date) -> Optional[float]:
    known = sorted(d for d in delta if d <= at)[-DRIFT_N:]
    if len(known) < DRIFT_N:
        return None
    return statistics.mean(delta[d] for d in known)


def aaa_model(values: dict[date, float], last: date, h: int,
              drift: bool = True) -> Optional[tuple[float, float, float]]:
    """(V_L, h*mu_L, sigma_h) using only values dated <= `last`."""
    vals = {d: v for d, v in values.items() if d <= last}
    if last not in vals:
        return None
    delta = _deltas(vals)
    mu = _drift(delta, last)
    if mu is None:
        return None
    resid = []
    for s in sorted(vals):
        base = s - timedelta(days=h)
        if base not in vals:
            continue
        m = _drift(delta, base)
        if m is None:
            continue
        resid.append(vals[s] - vals[base] - (h * m if drift else 0.0))
    resid = resid[-SIGMA_N:]
    if len(resid) < SIGMA_MIN_N:
        return None
    return vals[last], (h * mu if drift else 0.0), max(statistics.pstdev(resid), SIGMA_FLOOR)


def prob_above(strike: float, centre: float, sigma: float) -> float:
    return 1.0 - phi((strike - centre) / sigma)


# ------------------------------------------------------------------ EIA model (arm E')
def eia_model(series: dict[date, float], survey: date,
              drift: bool = True) -> Optional[tuple[float, float, float]]:
    """(EIA_prev, mu, sigma) from weeks surveyed before `survey` (all released
    by then); the previous survey must be exactly 7 days earlier."""
    prior = sorted(d for d in series if d < survey)
    if not prior or prior[-1] != survey - timedelta(days=7):
        return None
    chg = [(b, series[b] - series[a]) for a, b in zip(prior, prior[1:]) if (b - a).days == 7]
    if len(chg) < EIA_DRIFT_N:
        return None
    mus = {}
    for i in range(EIA_DRIFT_N - 1, len(chg)):
        mus[chg[i][0]] = statistics.mean(c for _, c in chg[i - EIA_DRIFT_N + 1:i + 1])
    resid = []
    for i in range(EIA_DRIFT_N, len(chg)):
        prev_d = chg[i - 1][0]
        if prev_d in mus:
            resid.append(chg[i][1] - (mus[prev_d] if drift else 0.0))
    resid = resid[-EIA_SIGMA_N:]
    if len(resid) < EIA_SIGMA_MIN_N:
        return None
    mu = mus[chg[-1][0]] if drift else 0.0
    return series[prior[-1]], mu, max(statistics.pstdev(resid), SIGMA_FLOOR)


# ------------------------------------------------------------------ quotes
def quote_at(candles: list[dict], ts: float, tol: float = TOL_S) -> tuple[Optional[float], Optional[float]]:
    """Bid/ask of the latest hourly candle ENDING at or before ts, within `tol`."""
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
            return float(best[side]["close_dollars"])
        except (KeyError, TypeError, ValueError):
            return None
    return px("yes_bid"), px("yes_ask")


def _usable(bid, ask) -> bool:
    return bid is not None and ask is not None and bid < ask and 0.03 <= ask <= 0.97


# ------------------------------------------------------------------ rows
def rows_weekly(events: list[dict], values: dict[date, float], drift: bool = True,
                tol: float = TOL_S) -> list[tuple]:
    """(event, target date, horizon, y, p, bid, ask) per scorable strike x horizon."""
    out = []
    for e in events:
        T = target_date(e["event_ticker"])
        if T is None or e.get("close") is None:
            continue
        for hz, (lead, h) in HORIZONS.items():
            tau = e["close"] - lead
            last = known_through(tau)
            if (T - last).days != h:
                continue
            mdl = aaa_model(values, last, h, drift)
            if mdl is None:
                continue
            prev, mu, sigma = mdl
            for m in e["markets"]:
                if m.get("type") != "greater" or m.get("strike") is None:
                    continue
                bid, ask = quote_at(m["candles"], tau, tol)
                if not _usable(bid, ask):
                    continue
                p = prob_above(float(m["strike"]), prev + mu, sigma)
                out.append((e["event_ticker"], T, hz, 1.0 if m["result"] == "yes" else 0.0, p, bid, ask))
    return out


def rows_eia(events: list[dict], eia: dict[date, float], drift: bool = True) -> list[tuple]:
    out = []
    for e in events:
        D = target_date(e["event_ticker"])
        if D is None or e.get("close") is None:
            continue
        mdl = eia_model(eia, D, drift)
        if mdl is None:
            continue
        prev, mu, sigma = mdl
        for m in e["markets"]:
            if m.get("strike") is None:
                continue
            bid, ask = quote_at(m["candles"], e["close"] - EIA_LEAD_S)
            if not _usable(bid, ask):
                continue
            p = prob_above(float(m["strike"]), prev + mu, sigma)
            out.append((e["event_ticker"], D, "close-2h", 1.0 if m["result"] == "yes" else 0.0, p, bid, ask))
    return out


# ------------------------------------------------------------------ score
def trades(rs: list[tuple], margin: float = MARGIN, fee=fee_order) -> list[tuple]:
    """(event, date, horizon, net) for every taker trade the rule takes."""
    out = []
    for ev, d, hz, y, p, bid, ask in rs:
        if p - ask >= margin:
            out.append((ev, d, hz, y - ask - fee(ask)))
        no = 1.0 - bid
        if (1.0 - p) - no >= margin:
            out.append((ev, d, hz, (1.0 - y) - no - fee(no)))
    return out


def score(rs: list[tuple], fee=fee_order) -> dict:
    g = [r[0] for r in rs]
    mid = [(r[5] + r[6]) / 2 for r in rs]
    diffs = [(r[4] - r[3]) ** 2 - (q - r[3]) ** 2 for r, q in zip(rs, mid)]
    bd, bse = _clustered(diffs, g)
    tr = trades(rs, fee=fee)
    tm, tse = _clustered([t[3] for t in tr], [t[0] for t in tr])
    dates = sorted(t[1] for t in tr)
    cut = dates[len(dates) // 2] if dates else None
    halves = []
    for keep in (lambda d: d < cut, lambda d: d >= cut):
        sub = [t for t in tr if cut is not None and keep(t[1])]
        halves.append(_clustered([t[3] for t in sub], [t[0] for t in sub])[0])
    return {"rows": len(rs), "events": len(set(g)),
            "brier_model": statistics.mean((r[4] - r[3]) ** 2 for r in rs) if rs else None,
            "brier_book": statistics.mean((q - r[3]) ** 2 for r, q in zip(rs, mid)) if rs else None,
            "brier_diff": bd, "brier_diff_se": bse,
            "trades": len(tr), "trade_events": len({t[0] for t in tr}), "mean": tm, "se": tse,
            "halves": halves, "cut": cut}


def verdict(s: dict) -> str:
    if s["trades"] < MIN_TRADES or s["trade_events"] < MIN_TRADE_EVENTS:
        return f"INCONCLUSIVE ({s['trades']} trades in {s['trade_events']} events; " \
               f"needs >= {MIN_TRADES} in >= {MIN_TRADE_EVENTS})"
    t = s["mean"] / s["se"] if s["se"] else 0.0
    ok = (s["mean"] > 0 and t >= 2 and all(h is not None and h > 0 for h in s["halves"])
          and s["brier_diff"] is not None and s["brier_diff_se"] is not None
          and s["brier_diff"] + 1.96 * s["brier_diff_se"] <= 0.002)
    return "PASS" if ok else "FAIL"


def _line(name: str, s: dict) -> list[str]:
    if not s["rows"]:
        return [f"  {name}: no scorable rows"]
    t = s["mean"] / s["se"] if s["mean"] is not None and s["se"] else float("nan")
    se = s["se"] if s["se"] else float("nan")
    return [f"  {name}: {s['rows']} rows in {s['events']} events",
            f"    Brier model {s['brier_model']:.4f}  book {s['brier_book']:.4f}  "
            f"diff {s['brier_diff']:+.4f} +- {1.96 * (s['brier_diff_se'] or 0):.4f}",
            f"    taker (edge >= {MARGIN:.2f}): {s['trades']} trades in {s['trade_events']} events, "
            f"mean net {s['mean'] if s['mean'] is not None else float('nan'):+.4f} "
            f"+- {se:.4f}/contract (t {t:.2f}); halves (cut {s['cut']}) "
            f"{', '.join('n/a' if h is None else f'{h:+.4f}' for h in s['halves'])}"]


def format_analysis(data: dict) -> str:
    values = {date.fromisoformat(k): v for k, v in data["aaa"].items()}
    eia = {date.fromisoformat(k): v for k, v in data["eia"].items()}
    wk, gas = data["weekly"], data["kxgas"]
    lines = [f"Arm W: KXAAAGASW vs AAA daily prints ({len(wk)} ladder events fetched, "
             f"AAA days {min(values) if values else '-'} .. {max(values) if values else '-'})"]
    for name, drift in (("primary (5-day drift)", True), ("secondary (zero drift)", False)):
        rs = rows_weekly(wk, values, drift)
        s = score(rs)
        lines += _line(f"{name}, pooled H1+H4+H6", s)
        if drift:
            lines.append(f"    VERDICT (pre-registered): {verdict(s)}")
            sm = score(rs, fee=fee_marginal)
            if sm["trades"]:
                tm = sm["mean"] / sm["se"] if sm["se"] else float("nan")
                lines.append(f"    sensitivity, marginal fee: mean {sm['mean']:+.4f} (t {tm:.2f})")
            for hz in HORIZONS:
                lines += _line(f"  {hz}", score([r for r in rs if r[2] == hz]))
    lines += _line("EXPLORATORY (data note, not the verdict): quote carried forward <= 24 h, pooled",
                   score(rows_weekly(wk, values, True, CARRY_S)))
    lines.append("Arm E: KXGAS vs AAA -> INCONCLUSIVE (no AAA daily history before 2023-09-18)")
    lines.append(f"Arm E' (secondary, cannot pass): KXGAS vs EIA last print + 4-wk drift "
                 f"({len(gas)} events fetched)")
    lines += _line("close - 2 h", score(rows_eia(gas, eia)))
    return "\n".join(lines)


# ------------------------------------------------------------------ fetch
class CachedFetcher(Fetcher):
    """Fetcher whose raw JSON responses are cached on disk (public reads only)."""

    def __init__(self, cache_dir: str, pause: float = 0.6, **kw):
        super().__init__(pause=pause, **kw)
        self.raw = os.path.join(cache_dir, "raw")
        os.makedirs(self.raw, exist_ok=True)

    def _get(self, url, params=None):
        key = url + "?" + urllib.parse.urlencode(sorted((params or {}).items()))
        path = os.path.join(self.raw, hashlib.sha1(key.encode()).hexdigest() + ".json")
        if os.path.exists(path):
            with open(path) as fh:
                return json.load(fh)
        for attempt in range(6):            # public reads only: waiting out a 429 is safe
            try:
                data = super()._get(url, params)
                break
            except Exception as exc:  # noqa: BLE001
                resp = getattr(exc, "response", None)
                if resp is None or resp.status_code != 429 or attempt == 5:
                    raise
                self.sleep(60.0)
        with open(path, "w") as fh:
            json.dump(data, fh)
        return data


def list_markets(f: Fetcher, series: str) -> list[dict]:
    out: dict[str, dict] = {}
    for url, extra, hist in ((f"{KALSHI}/markets", {"status": "settled"}, False),
                             (f"{KALSHI}/historical/markets", {}, True)):
        cursor = None
        while True:
            params = {"series_ticker": series, "limit": 1000, **extra}
            if cursor:
                params["cursor"] = cursor
            data = f._get(url, params) or {}
            for m in data.get("markets") or []:
                if m.get("result") in ("yes", "no"):
                    out.setdefault(m["ticker"], {**m, "_historical": hist})
            cursor = data.get("cursor")
            if not cursor or not data.get("markets"):
                break
    return list(out.values())


_STRIKE = re.compile(r"strictly greater than \$([0-9]+(?:\.[0-9]+)?)")


_TICKER_STRIKE = re.compile(r"^[AT]([0-9]+(?:\.[0-9]+)?)$")


def _strike(m: dict) -> Optional[float]:
    """floor_strike when typed; else the untyped 2021-22 KXGAS markets' ticker
    suffix (`-A<K>`) and rules text must agree, or the market is dropped:
    GAS-21AUG30's rules say $3.15 on three strikes whose results follow the
    ticker, GAS-21OCT04-A3.168's result follows its rules' $3.155."""
    if m.get("floor_strike") is not None and m.get("strike_type") == "greater":
        return float(m["floor_strike"])
    t = _TICKER_STRIKE.match(str(m.get("ticker", "")).rsplit("-", 1)[-1])
    g = _STRIKE.search(m.get("rules_primary") or "")
    if t and g:
        return float(g.group(1)) if abs(float(t.group(1)) - float(g.group(1))) < 1e-9 else None
    if t or g:
        return float((t or g).group(1))
    return None


def _candles(f: Fetcher, ms: list[dict], span: dict) -> dict[str, list]:
    out: dict[str, list] = {}
    live = [m for m in ms if not m["_historical"]]
    if live:
        data = f._get(f"{KALSHI}/markets/candlesticks",
                      {"market_tickers": ",".join(m["ticker"] for m in live), **span}) or {}
        out = {x.get("market_ticker"): x.get("candlesticks") or [] for x in data.get("markets") or []}
    for m in ms:
        if out.get(m["ticker"]):
            continue
        try:
            data = f._get(f"{KALSHI}/historical/markets/{m['ticker']}/candlesticks", span) or {}
        except Exception as exc:  # noqa: BLE001 — a strike that never traded has no candles
            log.debug("no candles for %s: %s", m["ticker"], exc)
            data = {}
        out[m["ticker"]] = data.get("candlesticks") or []
    return out


def _events(f: Fetcher, ms: list[dict], prefix: str, back_s: int) -> list[dict]:
    by: dict[str, list] = {}
    for m in ms:
        if m.get("event_ticker", "").startswith(prefix):
            by.setdefault(m["event_ticker"], []).append(m)
    out = []
    for ev, group in sorted(by.items()):
        close = _ts(group[0].get("close_time"))
        if close is None:
            continue
        span = {"start_ts": int(close - back_s), "end_ts": int(close), "period_interval": 60}
        cs = _candles(f, group, span)
        out.append({"event_ticker": ev, "close": close,
                    "markets": [{"ticker": m["ticker"], "strike": _strike(m),
                                 "type": "greater" if _strike(m) is not None else m.get("strike_type"),
                                 "result": m["result"], "value": m.get("expiration_value"),
                                 "candles": [normalise_candle(c) for c in cs.get(m["ticker"], [])]}
                                for m in group]})
        log.info("fetched %s (%d strikes)", ev, len(group))
    return out


def parse_fred(text: str) -> dict[date, float]:
    out = {}
    for row in csv.reader(io.StringIO(text)):
        if len(row) != 2 or row[0].startswith("observation"):
            continue
        try:
            out[date.fromisoformat(row[0])] = float(row[1])
        except ValueError:
            continue
    return out


def fetch(cache_dir: str = CACHE, fetcher: Optional[Fetcher] = None) -> dict:
    f = fetcher or CachedFetcher(cache_dir)
    aaa = {}
    for m in list_markets(f, SERIES_D):
        d = target_date(m.get("event_ticker", ""))
        v = m.get("expiration_value")
        if d and v not in (None, ""):
            aaa[d.isoformat()] = float(v)
    weekly = _events(f, list_markets(f, SERIES_W), W_EVENT_PREFIX, 126 * 3600)
    kxgas = _events(f, list_markets(f, SERIES_E), "GAS-", 4 * 3600)
    fred_path = os.path.join(cache_dir, "GASALLCOVW.csv")
    if not os.path.exists(fred_path):
        r = f.s.get(FRED_EIA, timeout=90)
        r.raise_for_status()
        with open(fred_path, "w") as fh:
            fh.write(r.text)
    with open(fred_path) as fh:
        eia = {d.isoformat(): v for d, v in parse_fred(fh.read()).items()}
    data = {"aaa": aaa, "eia": eia, "weekly": weekly, "kxgas": kxgas}
    with open(os.path.join(cache_dir, "dataset.json"), "w") as fh:
        json.dump(data, fh)
    return data


def load(cache_dir: str = CACHE) -> dict:
    with open(os.path.join(cache_dir, "dataset.json")) as fh:
        return json.load(fh)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--analyse", action="store_true", help="score the cached fetch (offline)")
    ap.add_argument("--cache", default=CACHE, help="cache directory (raw responses + dataset.json)")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    os.makedirs(a.cache, exist_ok=True)
    data = load(a.cache) if a.analyse else fetch(a.cache)
    print(format_analysis(data))


if __name__ == "__main__":
    main()
