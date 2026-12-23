"""Intra-event no-arbitrage violations on Kalshi: forward snapshot scanner.
DATA ONLY — public reads, no keys, never places an order.

PRE-REGISTRATION: docs/INTRA_EVENT_ARB_PREREG_2026-12-21.md (repo root).

Within one event the contracts are linked by construction:
  (a-YES) mutually exclusive AND exhaustive buckets: one YES in every bucket
          pays exactly $1, so 1 - sum(YES asks) - fees > 0 is riskless.
  (a-NO)  mutually exclusive buckets (exhaustive or not): NO on a subset S of
          m buckets pays >= m - 1, so sum_{S}(YES bids) - 1 - fees > 0 is
          riskless.
  (b)     monotone ladders ("above X"): P(above X1) >= P(above X2) for
          X1 < X2, so YES@X1 (ask a1) + NO@X2 (ask 1 - b2) pays >= $1 and
          b2 - a1 - fees > 0 is riskless. "below X" ladders mirror it.

Price frame: the order book lists BIDS only. YES ask = 1 - best NO bid (size
at that NO bid); NO ask = 1 - best YES bid (size at that YES bid).
Fees: Kalshi taker ceil_to_cent(0.07 * Q * p * (1 - p)) PER ORDER, one order
per leg (sportsbot/exchanges/kalshi.py::kalshi_taker_fee). Executable size Q =
floor(min displayed size at the best level over the legs), whole contracts.

Run:
  python -m src.intra_event_arb_scan --pass            # one snapshot pass
  python -m src.intra_event_arb_scan --loop 7 --interval 1500
  python -m src.intra_event_arb_scan --analyse
DB default: $INTRA_ARB_DB or data/intra_arb/scan.sqlite.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import os
import random
import re
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Optional

log = logging.getLogger(__name__)

KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
FEE_RATE = 0.07
MIN_NET = 0.50                 # registered bar: net >= $0.50 at executable size
BOOK_CALL_BUDGET = 1500        # order-book requests per pass (batched tickers count once per batch)
MAX_CANDIDATE_EVENTS = 400
RANDOM_SAMPLE = 30
BATCH = 50                     # tickers per /markets/orderbooks call
DEFAULT_DB = os.environ.get("INTRA_ARB_DB") or os.path.join(
    os.path.dirname(__file__), "..", "data", "intra_arb", "scan.sqlite")

GREATER = ("greater", "greater_or_equal")
LESS = ("less", "less_or_equal")
CATCH_ALL = re.compile(r"\b(tie|draw|other|others|none|no one|nobody|field|any other|not listed|"
                       r"someone else|no winner)\b", re.I)


# ------------------------------------------------------------------ math
def ceil_cent(x: float) -> float:
    """Round UP to the cent; round() first so FP noise (1.7500000000000002) does not add a cent."""
    return math.ceil(round(x * 100.0, 6)) / 100.0


def taker_fee(price: float, contracts: float, rate: float = FEE_RATE) -> float:
    """Total fee for ONE order: ceil_to_cent(rate * C * p * (1 - p))."""
    if contracts <= 0:
        return 0.0
    return ceil_cent(rate * contracts * price * (1.0 - price))


def _f(x) -> Optional[float]:
    try:
        return float(x) if x not in (None, "") else None
    except (TypeError, ValueError):
        return None


@dataclass
class Book:
    """Bid ladders for one binary market, best (highest) first, [(price, size)]."""
    yes_bids: list = field(default_factory=list)
    no_bids: list = field(default_factory=list)

    @property
    def yes_bid(self) -> Optional[tuple]:
        return self.yes_bids[0] if self.yes_bids else None

    @property
    def yes_ask(self) -> Optional[tuple]:
        """(1 - best NO bid, size at it)."""
        if not self.no_bids:
            return None
        p, s = self.no_bids[0]
        return (round(1.0 - p, 6), s)

    @property
    def no_ask(self) -> Optional[tuple]:
        if not self.yes_bids:
            return None
        p, s = self.yes_bids[0]
        return (round(1.0 - p, 6), s)

    def asks(self, side: str) -> list:
        """Ask ladder for buying `side` ('yes'|'no'), best (cheapest) first."""
        bids = self.no_bids if side == "yes" else self.yes_bids
        return [(round(1.0 - p, 6), s) for p, s in bids]


def parse_book(payload: dict) -> Book:
    """`/markets/{t}/orderbook` (or one entry of `/markets/orderbooks`):
    {"orderbook_fp": {"yes_dollars": [[p, s], ...], "no_dollars": [...]}}, ascending."""
    ob = payload.get("orderbook_fp") or payload.get("orderbook") or {}

    def side(rows):
        out = []
        for r in rows or []:
            p, s = _f(r[0]), _f(r[1])
            if p is None or s is None or s <= 0 or not 0.0 < p < 1.0:
                continue
            out.append((p, s))
        return sorted(out, key=lambda x: -x[0])

    return Book(yes_bids=side(ob.get("yes_dollars")), no_bids=side(ob.get("no_dollars")))


def book_from_listing(m: dict) -> Book:
    """Top-of-book from the events listing's nested market fields (candidate selection only)."""
    yb, ybs = _f(m.get("yes_bid_dollars")), _f(m.get("yes_bid_size_fp"))
    ya, yas = _f(m.get("yes_ask_dollars")), _f(m.get("yes_ask_size_fp"))
    b = Book()
    if yb is not None and 0 < yb < 1 and (ybs or 0) > 0:
        b.yes_bids = [(yb, ybs)]
    if ya is not None and 0 < ya < 1 and (yas or 0) > 0:
        b.no_bids = [(round(1.0 - ya, 6), yas)]
    return b


@dataclass
class Opp:
    kind: str                 # 'a_yes' | 'a_no' | 'b'
    legs: list                # [(ticker, side, price)]
    q: int                    # executable whole contracts at the best level
    gross_per_set: float      # payoff floor - sum(prices), before fees
    fees: float
    net: float                # q * gross_per_set - fees
    min_size: float = 0.0     # min displayed size (fractional) across legs
    walk_q: int = 0
    walk_net: float = 0.0

    def key(self) -> str:
        if self.kind == "b":
            return "b:" + "|".join(f"{t}:{s}" for t, s, _ in self.legs)
        return self.kind


def _basket(kind: str, legs: list, payoff: float, rate: float) -> Optional[Opp]:
    """legs: [(ticker, side, price, size)]; one order per leg at its best level."""
    if not legs:
        return None
    min_size = min(s for _, _, _, s in legs)
    q = int(math.floor(min_size + 1e-9))
    gross = payoff - sum(p for _, _, p, _ in legs)
    fees = sum(taker_fee(p, q, rate) for _, _, p, _ in legs)
    return Opp(kind=kind, legs=[(t, s, p) for t, s, p, _ in legs], q=q,
               gross_per_set=round(gross, 6), fees=round(fees, 2),
               net=round(q * gross - fees, 4), min_size=min_size)


def walk(ladders: list, payoff_per_set: float, rate: float = FEE_RATE) -> tuple[int, float]:
    """Secondary: deepest whole-contract Q maximising net when every leg walks its own
    ask ladder (one order per leg, fee ceiled once per leg on that leg's fills).
    ladders: per leg [(price, size)] best first. Returns (Q, net)."""
    if not ladders or any(not lad for lad in ladders):
        return 0, 0.0
    # breakpoints: cumulative sizes on every leg
    cuts = set()
    for lad in ladders:
        c = 0.0
        for _, s in lad:
            c += s
            cuts.add(int(math.floor(c + 1e-9)))
    best = (0, 0.0)
    for q in sorted(x for x in cuts if x > 0):
        total, ok = 0.0, True
        for lad in ladders:
            need, cost, fee_raw = float(q), 0.0, 0.0
            for p, s in lad:
                take = min(need, s)
                cost += take * p
                fee_raw += rate * take * p * (1.0 - p)
                need -= take
                if need <= 1e-9:
                    break
            if need > 1e-9:
                ok = False
                break
            total += cost + ceil_cent(fee_raw)
        if not ok:
            break
        net = round(q * payoff_per_set - total, 4)
        if net > best[1]:
            best = (q, net)
    return best


def basket_yes(markets: list, books: dict, rate: float = FEE_RATE) -> Optional[Opp]:
    """(a-YES): YES at the ask in EVERY bucket; payoff exactly $1 per set.
    Only meaningful for an exhaustive, mutually exclusive event (caller's job)."""
    legs = []
    for m in markets:
        b = books.get(m["ticker"])
        a = b.yes_ask if b else None
        if a is None:
            return None                 # a bucket with no ask: the set cannot be bought
        legs.append((m["ticker"], "yes", a[0], a[1]))
    opp = _basket("a_yes", legs, 1.0, rate)
    if opp:
        opp.walk_q, opp.walk_net = walk([books[m["ticker"]].asks("yes") for m in markets], 1.0, rate)
    return opp


def basket_no(markets: list, books: dict, rate: float = FEE_RATE) -> Optional[Opp]:
    """(a-NO): NO on the best prefix S of the markets ranked by YES bid. Payoff
    >= |S| - 1 (at most one bucket can be YES). Needs mutual exclusivity only."""
    cands = []
    for m in markets:
        b = books.get(m["ticker"])
        na = b.no_ask if b else None
        if na is not None:
            cands.append((m["ticker"], "no", na[0], na[1]))
    cands.sort(key=lambda x: x[2])      # cheapest NO first == highest YES bid first
    best = None
    for k in range(2, len(cands) + 1):
        opp = _basket("a_no", cands[:k], float(k - 1), rate)
        if best is None or (opp.net, opp.gross_per_set) > (best.net, best.gross_per_set):
            best = opp
    if best:
        tick = {t for t, _, _ in best.legs}
        best.walk_q, best.walk_net = walk([books[t].asks("no") for t in tick],
                                          float(len(tick) - 1), rate)
    return best


def strike_of(m: dict) -> Optional[tuple]:
    """('gt', X) for an 'above X' market, ('lt', X) for 'below X', else None."""
    st = m.get("strike_type")
    lo, hi = _f(m.get("floor_strike")), _f(m.get("cap_strike"))
    if lo is not None and hi is not None:
        return None                     # a point / between bucket, whatever its strike_type says
    if st in GREATER and lo is not None:
        return ("gt", lo)
    if st in LESS and hi is not None:
        return ("lt", hi)
    return None


_NUM = re.compile(r"[-+]?\$?\d[\d,]*(?:\.\d+)?")


def underlying_key(m: dict) -> str:
    """The market's question with its OWN strike blanked: strikes of one
    underlying share it ("If X wins by more than # points"), while two teams'
    spreads, two players' props, two cities, or two target dates in one event
    ("<= 4909.9 by 2025" vs "<= 3317.5 by 2030") do not."""
    text = str(m.get("rules_primary") or m.get("title") or "")
    strikes = [x for x in (_f(m.get("floor_strike")), _f(m.get("cap_strike"))) if x is not None]

    def blank(mt):
        v = _f(mt.group(0).replace("$", "").replace(",", ""))
        return "#" if v is not None and any(abs(v - k) < 1e-9 for k in strikes) else mt.group(0)

    return re.sub(r"\s+", " ", _NUM.sub(blank, text)).strip().lower()


def ladder_pairs(markets: list, books: dict, rate: float = FEE_RATE,
                 tickers_only: bool = False):
    """(b): every ordered pair in a same-direction ladder. For 'gt': X_i < X_j,
    buy YES@X_i and NO@X_j (payoff >= 1). For 'lt': X_i < X_j, buy YES@X_j and
    NO@X_i. Returns the best Opp (by net, then gross), or with tickers_only the
    set of tickers in any pair with gross > 0."""
    groups: dict[str, list] = {}
    for m in markets:
        s = strike_of(m)
        if s is not None:
            groups.setdefault((s[0], underlying_key(m)), []).append((s[1], m["ticker"]))
    best, touched = None, set()
    for (d, _u), rows in groups.items():
        rows.sort()
        for i in range(len(rows)):
            for j in range(i + 1, len(rows)):
                xi, ti = rows[i]
                xj, tj = rows[j]
                if xi == xj:
                    continue
                y_t, n_t = (ti, tj) if d == "gt" else (tj, ti)
                by, bn = books.get(y_t), books.get(n_t)
                ya = by.yes_ask if by else None
                na = bn.no_ask if bn else None
                if ya is None or na is None:
                    continue
                opp = _basket("b", [(y_t, "yes", ya[0], ya[1]), (n_t, "no", na[0], na[1])], 1.0, rate)
                if opp.gross_per_set > 0:
                    touched.update((y_t, n_t))
                if best is None or (opp.net, opp.gross_per_set) > (best.net, best.gross_per_set):
                    best = opp
    if tickers_only:
        return touched
    if best:
        y_t, n_t = best.legs[0][0], best.legs[1][0]
        best.walk_q, best.walk_net = walk([books[y_t].asks("yes"), books[n_t].asks("no")], 1.0, rate)
    return best


# ------------------------------------------------------------ classification
def _interval(m: dict) -> Optional[tuple]:
    st = m.get("strike_type")
    lo, hi = _f(m.get("floor_strike")), _f(m.get("cap_strike"))
    if lo is not None and hi is not None:
        return (lo, hi)                 # "between" or a mislabelled "exactly N" bucket
    if st in LESS and hi is not None:
        return (-math.inf, hi)
    if st in GREATER and lo is not None:
        return (lo, math.inf)
    return None


def classify(event: dict, markets: list) -> dict:
    """Automatic FILTER for (a-YES) exhaustiveness. Not a verdict: every
    counted event is checked by hand against its rules text.
    exhaustive: True (ladder covers the line), 'likely' (named outcomes with a
    catch-all, or a two-outcome game), False / None (not counted for a-YES)."""
    me = bool(event.get("mutually_exclusive"))
    types = {m.get("strike_type") for m in markets}
    out = {"mutually_exclusive": me, "kind": "other", "exhaustive": None, "reason": ""}
    if types <= set(GREATER) | set(LESS) and len(types & set(GREATER + LESS)) and not me:
        out.update(kind="ladder", exhaustive=False, reason="nested strikes, not buckets")
        return out
    if not me:
        out.update(kind="independent", exhaustive=False, reason="not mutually exclusive")
        return out
    ivs = [_interval(m) for m in markets]
    if types & {"between"} or (types <= set(GREATER) | set(LESS) and all(ivs)):
        if not all(ivs):
            out.update(kind="ranged", exhaustive=False, reason="bucket without readable bounds")
            return out
        ivs.sort()
        if ivs[0][0] != -math.inf or ivs[-1][1] != math.inf:
            out.update(kind="ranged", exhaustive=False, reason="missing a tail bucket")
            return out
        finite = [v for iv in ivs for v in iv if math.isfinite(v)]
        tol = 1.0 if all(float(v).is_integer() for v in finite) else 0.01
        for (lo1, hi1), (lo2, hi2) in zip(ivs, ivs[1:]):
            gap = lo2 - hi1
            if gap < -1e-9:
                out.update(kind="ranged", exhaustive=False, reason=f"overlap at {lo2}")
                return out
            if gap > tol + 1e-9:
                out.update(kind="ranged", exhaustive=False, reason=f"gap {hi1}..{lo2}")
                return out
        out.update(kind="ranged", exhaustive=True, reason=f"tails + contiguous (tol {tol})")
        return out
    subs = " ".join(str(m.get("yes_sub_title") or "") for m in markets)
    if CATCH_ALL.search(subs):
        out.update(kind="named", exhaustive="likely", reason="catch-all bucket listed")
    elif len(markets) == 2:
        out.update(kind="named", exhaustive="likely", reason="two outcomes (check rules)")
    else:
        out.update(kind="named", exhaustive=None, reason="named list, no catch-all")
    return out


def scan_event(event: dict, markets: list, books: dict, rate: float = FEE_RATE) -> list:
    """All three checks on one event. a_yes only when the classifier does not
    rule exhaustiveness out (True or 'likely'); a_no only when mutually exclusive."""
    cls = classify(event, markets)
    out = []
    if cls["mutually_exclusive"]:
        if cls["exhaustive"] in (True, "likely"):
            o = basket_yes(markets, books, rate)
            if o:
                out.append(o)
        o = basket_no(markets, books, rate)
        if o:
            out.append(o)
    o = ladder_pairs(markets, books, rate)
    if o:
        out.append(o)
    return out


def candidate_tickers(event: dict, markets: list, books: dict) -> set:
    """Tickers whose books are needed to confirm any gross > 0 listing violation."""
    cls = classify(event, markets)
    need = set()
    if cls["mutually_exclusive"]:
        if cls["exhaustive"] in (True, "likely"):
            o = basket_yes(markets, books)
            if o and o.gross_per_set > 0:
                need.update(m["ticker"] for m in markets)
        o = basket_no(markets, books)
        if o and o.gross_per_set > 0:
            need.update(t for t, _, _ in o.legs)
    need |= ladder_pairs(markets, books, tickers_only=True)
    return need


def listing_score(event: dict, markets: list, books: dict) -> float:
    return max([max(o.gross_per_set, 0) * max(o.min_size, 1) for o in scan_event(event, markets, books)]
               or [0.0])


# ------------------------------------------------------------------ I/O
class Client:
    def __init__(self, pause: float = 0.4, sleep=time.sleep, session=None):
        if session is None:
            import requests
            session = requests.Session()
            session.headers["User-Agent"] = "kalshi-engine-study/1.0"
        self.s, self.pause, self.sleep = session, pause, sleep
        self.calls = 0

    def get(self, path: str, params=None):
        wait = 2.0
        for _ in range(9):              # public reads only: waiting out a 429 is safe
            self.sleep(self.pause)
            try:
                r = self.s.get(f"{KALSHI}{path}", params=params, timeout=30)
            except Exception as e:      # noqa: BLE001 - network blip, retry the read
                log.warning("GET %s failed: %s", path, e)
                self.sleep(wait)
                wait = min(wait * 2, 120)
                continue
            self.calls += 1
            if r.status_code == 429 or r.status_code >= 500:
                log.info("GET %s -> %s, waiting %.0fs", path, r.status_code, wait)
                self.sleep(wait)
                wait = min(wait * 2, 120)
                continue
            r.raise_for_status()
            return r.json()
        raise RuntimeError(f"GET {path}: gave up after retries")

    def open_events(self) -> list:
        out, cursor, limit = [], None, 200
        while True:
            params = {"status": "open", "with_nested_markets": "true", "limit": limit}
            if cursor:
                params["cursor"] = cursor
            try:
                d = self.get("/events", params)
            except RuntimeError:
                if limit <= 25:
                    raise
                limit //= 2             # a page that keeps failing: same cursor, smaller page
                log.info("events page failing, retrying with limit %d", limit)
                continue
            out.extend(d.get("events") or [])
            cursor = d.get("cursor")
            if not cursor or not d.get("events"):
                return out

    def orderbooks(self, tickers: list) -> dict:
        out = {}
        for i in range(0, len(tickers), BATCH):
            chunk = tickers[i:i + BATCH]
            d = self.get("/markets/orderbooks", [("tickers", t) for t in chunk])
            for row in d.get("orderbooks") or []:
                out[row.get("ticker")] = parse_book(row)
        return out


SCHEMA = """
CREATE TABLE IF NOT EXISTS passes(id INTEGER PRIMARY KEY, started REAL, finished REAL,
  n_events INTEGER, n_eligible INTEGER, n_markets INTEGER, n_listing_cands INTEGER,
  n_book_events INTEGER, n_book_tickers INTEGER, calls INTEGER, complete INTEGER, note TEXT);
CREATE TABLE IF NOT EXISTS events(pass_id INTEGER, event_ticker TEXT, series TEXT, title TEXT,
  mutually_exclusive INTEGER, n_markets INTEGER, kind TEXT, exhaustive TEXT, reason TEXT,
  why_pulled TEXT, PRIMARY KEY(pass_id, event_ticker));
CREATE TABLE IF NOT EXISTS opps(pass_id INTEGER, event_ticker TEXT, source TEXT, kind TEXT,
  okey TEXT, legs TEXT, q INTEGER, min_size REAL, gross REAL, fees REAL, net REAL,
  walk_q INTEGER, walk_net REAL, ts REAL);
CREATE TABLE IF NOT EXISTS books(pass_id INTEGER, ticker TEXT, ts REAL, yes TEXT, no TEXT);
CREATE TABLE IF NOT EXISTS rules(event_ticker TEXT PRIMARY KEY, payload TEXT);
CREATE TABLE IF NOT EXISTS markets(pass_id INTEGER, event_ticker TEXT, ticker TEXT, strike_type TEXT,
  floor_strike REAL, cap_strike REAL, yes_sub_title TEXT, ukey TEXT, close_time TEXT,
  rules_primary TEXT, rules_secondary TEXT);
"""


def connect(path: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    db = sqlite3.connect(path)
    db.executescript(SCHEMA)
    return db


def eligible(ev: dict) -> list:
    if str(ev.get("event_ticker", "")).startswith("KXMVE") or str(ev.get("series_ticker", "")).startswith("KXMVE"):
        return []
    ms = [m for m in ev.get("markets") or [] if m.get("status") in ("active", "open", None)]
    return ms if len(ms) >= 2 else []


def run_pass(client: Client, db: sqlite3.Connection, rng: random.Random) -> int:
    t0 = time.time()
    cur = db.execute("INSERT INTO passes(started, complete) VALUES (?, 0)", (t0,))
    pid = cur.lastrowid
    db.commit()
    events = client.open_events()
    t_list = time.time()
    elig = {}
    for ev in events:
        ms = eligible(ev)
        if ms:
            elig[ev["event_ticker"]] = (ev, ms)
    n_markets = sum(len(ms) for _, ms in elig.values())
    # listing-quote candidates
    cands = []
    for et, (ev, ms) in elig.items():
        lb = {m["ticker"]: book_from_listing(m) for m in ms}
        need = candidate_tickers(ev, ms, lb)
        if need:
            cands.append((listing_score(ev, ms, lb), et, need))
        for o in scan_event(ev, ms, lb):
            if o.gross_per_set > 0:
                db.execute("INSERT INTO opps VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                           (pid, et, "listing", o.kind, o.key(), json.dumps(o.legs), o.q, o.min_size,
                            o.gross_per_set, o.fees, o.net, o.walk_q, o.walk_net, t_list))
    cands.sort(key=lambda x: -x[0])
    # carry-over: events with a book-confirmed positive net last pass
    prev = db.execute("SELECT MAX(id) FROM passes WHERE id < ? AND complete = 1", (pid,)).fetchone()[0]
    carry = set()
    if prev is not None:
        carry = {r[0] for r in db.execute(
            "SELECT DISTINCT event_ticker FROM opps WHERE pass_id=? AND source='book' AND net > 0", (prev,))}
    pull: dict[str, str] = {}
    for et in carry:
        if et in elig:
            pull[et] = "carry"
    for _, et, _need in cands[:MAX_CANDIDATE_EVENTS]:
        pull.setdefault(et, "listing")
    others = [et for et in elig if et not in pull and len(elig[et][1]) <= 25]
    for et in rng.sample(others, min(RANDOM_SAMPLE, len(others))):
        pull[et] = "random"
    # tickers: full event for carry/random/a_yes-candidates (cheap with batching)
    tickers, budget_hit = [], False
    order = sorted(pull, key=lambda e: {"carry": 0, "listing": 1, "random": 2}[pull[e]])
    chosen = []
    for et in order:
        ms = elig[et][1]
        if len(tickers) + len(ms) > BOOK_CALL_BUDGET * BATCH:
            budget_hit = True
            break
        tickers.extend(m["ticker"] for m in ms)
        chosen.append(et)
    books = client.orderbooks(tickers)
    t_book = time.time()
    for ti, b in books.items():
        db.execute("INSERT INTO books VALUES (?,?,?,?,?)",
                   (pid, ti, t_book, json.dumps(b.yes_bids), json.dumps(b.no_bids)))
    for et in chosen:
        ev, ms = elig[et]
        cls = classify(ev, ms)
        db.execute("INSERT OR REPLACE INTO events VALUES (?,?,?,?,?,?,?,?,?,?)",
                   (pid, et, ev.get("series_ticker"), ev.get("title"), int(cls["mutually_exclusive"]),
                    len(ms), cls["kind"], str(cls["exhaustive"]), cls["reason"], pull[et]))
        db.executemany("INSERT INTO markets VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                       [(pid, et, m["ticker"], m.get("strike_type"), _f(m.get("floor_strike")),
                         _f(m.get("cap_strike")), m.get("yes_sub_title"), underlying_key(m),
                         m.get("close_time"), m.get("rules_primary"), m.get("rules_secondary"))
                        for m in ms])
        bk = {m["ticker"]: books.get(m["ticker"], Book()) for m in ms}
        for o in scan_event(ev, ms, bk):
            db.execute("INSERT INTO opps VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (pid, et, "book", o.kind, o.key(), json.dumps(o.legs), o.q, o.min_size,
                        o.gross_per_set, o.fees, o.net, o.walk_q, o.walk_net, t_book))
            if o.net > 0:
                db.execute("INSERT OR IGNORE INTO rules VALUES (?,?)", (et, json.dumps({
                    "title": ev.get("title"), "sub_title": ev.get("sub_title"),
                    "mutually_exclusive": ev.get("mutually_exclusive"),
                    "markets": [{k: m.get(k) for k in ("ticker", "yes_sub_title", "strike_type",
                                                       "floor_strike", "cap_strike", "rules_primary",
                                                       "rules_secondary", "close_time")} for m in ms]})))
    db.execute("UPDATE passes SET finished=?, n_events=?, n_eligible=?, n_markets=?, n_listing_cands=?,"
               " n_book_events=?, n_book_tickers=?, calls=?, complete=1, note=? WHERE id=?",
               (time.time(), len(events), len(elig), n_markets, len(cands), len(chosen), len(books),
                client.calls, "budget hit" if budget_hit else "", pid))
    db.commit()
    log.info("pass %d: %d events, %d eligible, %d listing cands, %d events / %d books pulled, %.0fs",
             pid, len(events), len(elig), len(cands), len(chosen), len(books), time.time() - t0)
    return pid


def rescan(db: sqlite3.Connection) -> int:
    """Rebuild the book-confirmed opps from the stored books + market metadata
    (so a later frame fix re-scores every pass without new reads)."""
    db.execute("DELETE FROM opps WHERE source='book'")
    n = 0
    for pid, et, me, ts in db.execute("SELECT e.pass_id, e.event_ticker, e.mutually_exclusive,"
                                      " (SELECT MAX(ts) FROM books b WHERE b.pass_id=e.pass_id)"
                                      " FROM events e").fetchall():
        ms = [dict(zip(("ticker", "strike_type", "floor_strike", "cap_strike", "yes_sub_title",
                        "close_time", "rules_primary", "rules_secondary"), r))
              for r in db.execute("SELECT ticker, strike_type, floor_strike, cap_strike, yes_sub_title,"
                                  " close_time, rules_primary, rules_secondary FROM markets"
                                  " WHERE pass_id=? AND event_ticker=?", (pid, et))]
        bk = {}
        for t, y, no in db.execute("SELECT ticker, yes, no FROM books WHERE pass_id=? AND ticker IN (%s)"
                                   % ",".join("?" * len(ms)), (pid, *[m["ticker"] for m in ms])):
            bk[t] = Book([tuple(x) for x in json.loads(y)], [tuple(x) for x in json.loads(no)])
        bk = {m["ticker"]: bk.get(m["ticker"], Book()) for m in ms}
        for o in scan_event({"mutually_exclusive": bool(me)}, ms, bk):
            db.execute("INSERT INTO opps VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                       (pid, et, "book", o.kind, o.key(), json.dumps(o.legs), o.q, o.min_size,
                        o.gross_per_set, o.fees, o.net, o.walk_q, o.walk_net, ts))
            n += 1
    db.commit()
    return n


# ------------------------------------------------------------------ analysis
def analyse(db: sqlite3.Connection, hand_excluded: Optional[set] = None) -> dict:
    """Bar counting per the pre-registration. `hand_excluded`: event tickers the
    hand check of the rules text rejected (they never count)."""
    hand_excluded = hand_excluded or set()
    passes = [r[0] for r in db.execute("SELECT id FROM passes WHERE complete=1 ORDER BY id")]
    rows = db.execute("SELECT pass_id, event_ticker, kind, okey, net, q, gross FROM opps WHERE source='book'").fetchall()
    qual = {}
    for pid, et, kind, okey, net, q, gross in rows:
        if net >= MIN_NET:
            qual.setdefault((et, okey), {})[pid] = net
    persist = {}
    for (et, okey), byp in qual.items():
        for a, b in zip(passes, passes[1:]):
            if a in byp and b in byp:
                persist.setdefault(et, 0.0)
                persist[et] = max(persist[et], byp[a], byp[b])
    counted = {et: v for et, v in persist.items() if et not in hand_excluded}
    series = {}
    for et in counted:
        r = db.execute("SELECT series FROM events WHERE event_ticker=? LIMIT 1", (et,)).fetchone()
        series[et] = r[0] if r else et.split("-")[0]
    total = sum(counted.values())
    top_share = (max(counted.values()) / total) if total > 0 else 0.0
    n = len(counted)
    if len(passes) < 5:
        verdict = "INCONCLUSIVE"
    elif n >= 10 and len(set(series.values())) >= 3 and top_share <= 0.5:
        verdict = "PASS"
    elif n >= 3:
        verdict = "INCONCLUSIVE"
    else:
        verdict = "FAIL"
    return {"passes": len(passes), "qualifying_keys": len(qual), "persistent_events": persist,
            "counted": counted, "series": series, "top_share": top_share, "verdict": verdict}


def report(db: sqlite3.Connection, hand_excluded: Optional[set] = None) -> str:
    L = []
    for r in db.execute("SELECT id, started, finished, n_events, n_eligible, n_markets, n_listing_cands,"
                        " n_book_events, n_book_tickers, calls, complete, note FROM passes ORDER BY id"):
        L.append("pass %s %s ev=%s elig=%s mkts=%s listcands=%s bookev=%s books=%s calls=%s complete=%s %s" % (
            r[0], time.strftime("%H:%M:%SZ", time.gmtime(r[1])), *r[3:]))
    L.append("")
    for src in ("listing", "book"):
        for kind in ("a_yes", "a_no", "b"):
            g = db.execute("SELECT COUNT(*), COUNT(DISTINCT event_ticker) FROM opps WHERE source=? AND kind=?"
                           " AND gross > 0", (src, kind)).fetchone()
            n = db.execute("SELECT COUNT(*), COUNT(DISTINCT event_ticker), MAX(net) FROM opps WHERE source=?"
                           " AND kind=? AND net > 0", (src, kind)).fetchone()
            b = db.execute("SELECT COUNT(*), COUNT(DISTINCT event_ticker) FROM opps WHERE source=? AND kind=?"
                           " AND net >= ?", (src, kind, MIN_NET)).fetchone()
            L.append(f"{src:7s} {kind:5s} gross>0 rows={g[0]} ev={g[1]} | net>0 rows={n[0]} ev={n[1]} max={n[2]}"
                     f" | net>=0.50 rows={b[0]} ev={b[1]}")
    L.append("")
    L.append("top book-confirmed net (per event x key, max over passes):")
    for r in db.execute("SELECT event_ticker, kind, okey, MAX(net), q, gross, fees, COUNT(DISTINCT pass_id),"
                        " MAX(walk_net) FROM opps WHERE source='book' AND net > 0 GROUP BY event_ticker, okey"
                        " ORDER BY MAX(net) DESC LIMIT 25"):
        L.append("  %s %s net=%.2f q=%s gross/set=%.4f fees=%.2f passes=%s walk=%.2f  %s" % (
            r[0], r[1], r[3], r[4], r[5], r[6], r[7], r[8] or 0, r[2] if r[1] == "b" else ""))
    res = analyse(db, hand_excluded)
    L.append("")
    L.append(f"complete passes={res['passes']} qualifying event-keys={res['qualifying_keys']}"
             f" persistent events={len(res['persistent_events'])} counted={len(res['counted'])}"
             f" series={len(set(res['series'].values()))} top_share={res['top_share']:.2f}")
    for et, v in sorted(res["counted"].items(), key=lambda x: -x[1]):
        L.append(f"  {et} max_net={v:.2f}")
    L.append(f"VERDICT (pending hand check of every counted event): {res['verdict']}")
    return "\n".join(L)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--db", default=DEFAULT_DB)
    ap.add_argument("--pass", dest="one", action="store_true", help="one snapshot pass")
    ap.add_argument("--loop", type=int, default=0, help="number of passes")
    ap.add_argument("--interval", type=float, default=1500.0, help="seconds between pass starts")
    ap.add_argument("--analyse", action="store_true")
    ap.add_argument("--rescan", action="store_true", help="re-score stored books before --analyse")
    ap.add_argument("--exclude", default="", help="comma-separated event tickers rejected by hand check")
    ap.add_argument("--seed", type=int, default=20261221)
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s")
    db = connect(a.db)
    if a.rescan:
        print("rescanned rows:", rescan(db))
    if a.analyse:
        print(report(db, {x for x in a.exclude.split(",") if x}))
        return
    client, rng = Client(), random.Random(a.seed)
    n = 1 if a.one else a.loop
    for i in range(n):
        start = time.time()
        try:
            run_pass(client, db, rng)
        except Exception:               # noqa: BLE001 - a failed pass stays incomplete; keep sampling
            log.exception("pass failed")
        if i < n - 1:
            time.sleep(max(0.0, a.interval - (time.time() - start)))


if __name__ == "__main__":
    main()
