"""What the Kalshi 15-minute test learns from finished windows: is our side
worth more sold now than held to the end?

One number answers three questions. On a binary contract, selling our side at
its bid and buying the other side at one minus that bid are the same trade:
both gain `bid - won` a contract over holding, before the fee. So the table
below holds the mean of `bid - won` for windows that looked like this one
(kind of market, minute, price of our side), and:

* hold     unless the table says selling is better after the fee, AND calls
           like that have paid lately (below);
* exit     when both hold;
* switch   (also buy the other side) only when that record is proven to a
           stricter standard, because it puts money back at risk.

A pattern in the table is not enough. On 29,487 windows (2026-12-01 to 22),
walked forward, acting on the table alone lost 0.8c to 1.8c a contract
against holding, and a model with price moves and the other coins in it lost
too (docs/KALSHI_EXITS_2026-12-22.md). So before a finished window is
learned from, the learner says what it would have done in it (`POLICIES`, a
loose and a strict reading of the table) and is graded on the result. It may
sell only while the last `KEEP_DAYS` days of those calls gain with
confidence, and stops by itself when they no longer do.

It learns all day from every finished window Kalshi publishes, traded or not
(`feed`), counts one window as one observation however many markets closed in
it, and forgets after `KEEP_DAYS`. Our side is always the reversal of the
last window's result, which is the side this test bids on.

Never a price target, never a bigger bet, never an average down.
"""
from __future__ import annotations

from typing import Any, Iterator, Optional

WINDOW_S = 900
KEEP_DAYS = 30
MINUTE_EDGES = (4, 7, 10, 12)                          # minutes 2-3, 4-6, 7-9, 10-11, 12-13
PRICE_EDGES = (0.10, 0.20, 0.35, 0.50, 0.65, 0.80, 0.90)
MINUTES = (2, 13)
MAX_SPREAD = 0.10                                      # a wider book has no price to learn from or to sell into
MIN_WINDOWS = 60                                       # distinct windows behind a cell before it may act
POLICIES = {"loose": 1.0, "strict": 2.0}                # standard errors a cell's gain must clear to make a call
EXIT_Z, SWITCH_Z = 2.0, 3.0                            # the same, for a policy's own graded calls, to sell / to switch
MIN_CALLS, MIN_CALL_WINDOWS = 50, 30                   # graded calls behind a policy before it may act
TAKER = 0.07                                           # Kalshi: 0.07 x p x (1 - p) a contract, to 0.01c on a direct account
RECORD_MIN = 20                                        # own finished calls before the record can switch it off
RECORD_KEPT = 60


def taker_fee(price: float) -> float:
    return TAKER * price * (1.0 - price)


def kind_of(series: str) -> str:
    if series.endswith("RATE15M") or any(c in series for c in ("USD", "EUR")):
        return "fx"
    if series in ("KXINX15M", "KXNDQ15M", "KXDJIA15M") or any(
            c in series for c in ("GOLD", "SILVER", "WTI", "BRENT", "NATGAS", "PLAT", "COPPER", "PALLAD", "COFFEE")):
        return "other"
    return "coin"


def cell_of(series: str, minute: int, mid: float) -> str:
    m = sum(minute >= e for e in MINUTE_EDGES)
    p = sum(mid >= e for e in PRICE_EDGES)
    return f"{kind_of(series)}|{m}|{p}"


class ExitTable:
    """Per day and cell, the sums a window-clustered mean and its standard
    error need, so nothing is re-read and old days can be dropped:
    n, sum, windows, and the sums of s*s, s*n and n*n over windows."""

    def __init__(self, days: Optional[dict] = None, upto: int = 0, graded: Optional[dict] = None) -> None:
        self.days: dict[str, dict[str, list[float]]] = days or {}
        self.graded: dict[str, dict[str, list[float]]] = graded or {}     # day -> policy -> the same six sums
        self.upto = int(upto)                          # every window closing at or before this is in the table
        self._sum: Optional[dict[str, list[float]]] = None
        self._proof: dict[str, dict] = {}

    def dump(self) -> dict:
        def tidy(days: dict) -> dict:
            return {d: {c: [round(x, 4) for x in v] for c, v in cells.items()} for d, cells in days.items()}
        return {"upto": self.upto, "days": tidy(self.days), "graded": tidy(self.graded)}

    @classmethod
    def load(cls, d: Optional[dict]) -> "ExitTable":
        return cls((d or {}).get("days"), (d or {}).get("upto") or 0, (d or {}).get("graded"))

    def add_window(self, close_ts: int, rows: list[tuple[str, int, float, float, float]]) -> None:
        """All rows of ONE window: (series, minute, our bid, our ask, 1.0 if our side won).
        The calls it would have made are graded first, then the window is learned."""
        calls: dict[str, dict[str, float]] = {k: {} for k in POLICIES}
        for series, minute, bid, ask, won in sorted(rows, key=lambda r: r[1]):
            seen = self.look(series, minute, bid, ask)
            for k in (seen or {}).get("calls", ()):
                calls[k].setdefault(series, bid - taker_fee(bid) - won)            # one call a bet: the first
        got: dict[str, list[float]] = {}
        for series, minute, bid, ask, won in rows:
            if not MINUTES[0] <= minute <= MINUTES[1] or not 0 < bid < ask < 1 or ask - bid > MAX_SPREAD + 1e-9:
                continue
            s = got.setdefault(cell_of(series, minute, (bid + ask) / 2), [0.0, 0.0])
            s[0] += bid - won
            s[1] += 1
        day = self.days.setdefault(str(int(close_ts) // 86400), {})
        for c, (s, n) in got.items():
            v = day.setdefault(c, [0.0] * 6)
            for i, x in enumerate((n, s, 1, s * s, s * n, n * n)):
                v[i] += x
        for k, by in calls.items():
            if by:
                s, n = sum(by.values()), len(by)
                v = self.graded.setdefault(str(int(close_ts) // 86400), {}).setdefault(k, [0.0] * 6)
                for i, x in enumerate((n, s, 1, s * s, s * n, n * n)):
                    v[i] += x
        self.upto = max(self.upto, int(close_ts))
        for days in (self.days, self.graded):
            for d in [d for d in days if int(d) < self.upto // 86400 - KEEP_DAYS]:
                del days[d]
        self._sum = None

    def look(self, series: str, minute: int, bid: float, ask: float) -> Optional[dict]:
        """What the table says of a bet that looks like this (`net`: selling
        now minus holding, a contract, after the fee), which policies would
        sell it (`calls`), and what may be done (`act`): hold, exit, switch."""
        if not MINUTES[0] <= minute <= MINUTES[1] or not 0 < bid < ask < 1 or ask - bid > MAX_SPREAD + 1e-9:
            return None
        if self._sum is None:
            self._sum = _pool(self.days)
            self._proof = {k: self.record(k) for k in POLICIES}
        cell = cell_of(series, minute, (bid + ask) / 2)
        n, s, w, ss, sn, nn = self._sum.get(cell, [0.0] * 6)
        if w < 2:
            return {"cell": cell, "n": int(n), "windows": int(w), "calls": [], "act": "hold"}
        m, se = _mean([n, s, w, ss, sn, nn])
        net = m - taker_fee(bid)
        calls = [k for k, z in POLICIES.items() if w >= MIN_WINDOWS and se > 0 and net - z * se > 0]
        may = [self._proof[k]["may"] for k in calls]
        act = "switch" if "switch" in may else "exit" if "exit" in may else "hold"
        return {"cell": cell, "n": int(n), "windows": int(w), "net": round(net, 4), "se": round(se, 4),
                "calls": calls, "act": act}

    def record(self, policy: str) -> dict:
        """A policy's graded calls over the days kept, and what they allow."""
        v = _pool(self.graded).get(policy)
        if v is None or v[2] < 2:
            return {"calls": int(v[0]) if v else 0, "may": "hold"}
        m, se = _mean(v)
        may = "hold"
        if v[0] >= MIN_CALLS and v[2] >= MIN_CALL_WINDOWS and m - EXIT_Z * se > 0:
            may = "switch" if m - SWITCH_Z * se > 0 else "exit"
        return {"calls": int(v[0]), "windows": int(v[2]), "gain_cents": round(100 * m, 2), "se_cents": round(100 * se, 2),
                "may": may}


def _pool(days: dict) -> dict[str, list[float]]:
    out: dict[str, list[float]] = {}
    for cells in days.values():
        for c, v in cells.items():
            t = out.setdefault(c, [0.0] * 6)
            for i in range(6):
                t[i] += v[i]
    return out


def _mean(v: list[float]) -> tuple[float, float]:
    """Mean and window-clustered standard error from the six sums."""
    n, s, w, ss, sn, nn = v
    m = s / n
    return m, (w / (w - 1) * max(ss - 2 * m * sn + m * m * nn, 0.0)) ** 0.5 / n


def own_record(calls: list[dict]) -> dict:
    """The second gate: this bot's own finished calls, acted on or only noted. Each is
    {"ts", "gain"}: what selling made over holding, a contract, after the fee.
    Once `RECORD_MIN` of the last `RECORD_KEPT` average below zero it may only
    take notes; the notes keep being graded, so it comes back by itself."""
    last = [c["gain"] for c in sorted(calls, key=lambda c: c["ts"])][-RECORD_KEPT:]
    mean = sum(last) / len(last) if last else None
    return {"calls": len(last), "gain_per_contract": None if mean is None else round(mean, 4),
            "may_act": not (len(last) >= RECORD_MIN and mean < 0)}


def rows_of(market: dict, last_result: str, candles: list[dict]) -> list[tuple[str, int, float, float, float]]:
    """One finished market's minutes, seen from the reversal side."""
    side, out = ("no" if last_result == "yes" else "yes"), []
    for k in candles:
        bid, ask = ((k.get(f) or {}).get("close_dollars") for f in ("yes_bid", "yes_ask"))
        if bid is None or ask is None:
            continue
        b, a = float(bid), float(ask)
        if side == "no":
            b, a = round(1 - a, 4), round(1 - b, 4)
        minute = int((int(k["end_period_ts"]) - market["open_ts"]) // 60)
        out.append((market["series"], minute, b, a, 1.0 if market["result"] == side else 0.0))
    return out


CATCH_UP_S = 3 * 86400
CHUNK = 5                                              # windows a candle request covers (the venue caps the total)


REFUSALS = 40                                          # one read is asked for again this often before a round gives up


def _patient(read: Any) -> Any:
    """`read()`, asked again on the caller's next step while the venue says
    its rate limit is reached (HTTP 429). Anything else raises."""
    for k in range(REFUSALS):
        try:
            return read()
        except Exception as exc:                       # noqa: BLE001
            if getattr(getattr(exc, "response", None), "status_code", None) != 429 or k == REFUSALS - 1:
                raise
        yield "refused"
    return None


def feed(table: ExitTable, venue: Any, series: list[str], now: float) -> Iterator[str]:
    """Bring the table up to `now`, ONE request per step, so the caller can
    spread the reads and never delay an order. A failed read raises, and the
    next feed starts again from the last window that went in whole."""
    start = max(table.upto, int(now) // WINDOW_S * WINDOW_S - CATCH_UP_S)
    end = int(now - 120) // WINDOW_S * WINDOW_S
    if end <= start:
        return
    res: dict[tuple[str, int], dict] = {}
    for s in series:
        found = yield from _patient(lambda: venue.settled_since(s, start - 1))
        for m in found:                                # the window before the first new one gives its reversal side
            if m["result"] in ("yes", "no") and m["close_ts"] is not None:
                res[(s, m["close_ts"])] = {**m, "series": s}
        yield f"results {s}"
    for lo in range(start + WINDOW_S, end + 1, CHUNK * WINDOW_S):
        closes = [c for c in range(lo, lo + CHUNK * WINDOW_S, WINDOW_S) if c <= end]
        ms = [res[(s, c)] for c in closes for s in series
              if (s, c) in res and (s, c - WINDOW_S) in res]
        quotes = {}
        for i in range(0, len(ms), 80):
            quotes.update((yield from _patient(lambda: venue.candles([m["ticker"] for m in ms[i:i + 80]],
                                                                     lo - WINDOW_S, closes[-1]))))
            yield f"quotes {lo}"
        for c in closes:
            rows = [r for m in ms if m["close_ts"] == c for r in
                    rows_of(m, res[(m["series"], c - WINDOW_S)]["result"], quotes.get(m["ticker"]) or [])]
            table.add_window(c, rows)
