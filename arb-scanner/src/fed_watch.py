"""Fed decision watcher: the one reference-price edge the resolved-market
study found, run as a recorder so it builds its own settled record.

The rule (docs/RESOLVED_MARKET_STUDY_2026-09-23.md): within 7 days of an
FOMC meeting, when the decision bucket trades at >= 0.90 on one venue and the
other venue agrees, buy it and hold to resolution. 18 meetings, Mar 2024 to
Sep 2026, zero losses; +2.1% per $1 a day out, +3.4% a week out, net of a 1c
spread. The mechanism is that fed-funds futures lead the book and nobody arbs
the last few cents.

This module does not trade (arb-scanner never does). Each cycle it reads the
KXFEDDECISION series on Kalshi and the "Fed Decision in <Month>" events on
Polymarket, evaluates the rule, and records the FIRST price at which it fired
for each (meeting, bucket, venue) as the entry the rule would have taken. Once
Kalshi settles the meeting the rows are scored. `python -m src.fed_watch
--report` prints the live state and the settled record; the pre-live-gate
skill requires that record before anything here meets money.

Sizing is written into every row as a fixed cap, not Kelly: the trade is short
volatility (one surprise costs the stake and erases ~40 wins), and Kelly on a
2-3c edge at 0.95 says to bet half the bankroll.
"""
from __future__ import annotations

import argparse
import csv
import logging
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from .feeds import BinaryMarket

log = logging.getLogger(__name__)

KALSHI_SERIES = "KXFEDDECISION"
POLY_TAG = "fed-rates"

SCHEMA = """
CREATE TABLE IF NOT EXISTS fed_signals (
    id INTEGER PRIMARY KEY,
    detected_at TEXT NOT NULL,
    meeting TEXT NOT NULL,          -- YYYY-MM of the FOMC meeting
    bucket TEXT NOT NULL,           -- cut_50plus | cut_25 | hold | hike_25 | hike_50plus
    platform TEXT NOT NULL,         -- venue the rule fired on
    market_id TEXT NOT NULL,        -- ticker (kalshi) or YES token (polymarket)
    kalshi_ticker TEXT,             -- settlement source for both venues
    ask REAL NOT NULL,              -- entry price the rule would have paid
    other_mid REAL,                 -- the other venue's mid for the same bucket
    lead_days REAL NOT NULL,
    net_return REAL NOT NULL,       -- per $1 staked if the bucket pays, after fees
    stake_usd REAL NOT NULL,
    result TEXT,                    -- yes | no once settled
    settled_at TEXT,
    bid REAL,                       -- the firing venue's best bid AT THE FIRE, and
    book_spread REAL,               --   ask - bid; empty on rows before 2026-12-21
    UNIQUE (meeting, bucket, platform)
);
"""
# Book quality at the fire, a column for a later test (it gates nothing). A fire
# already needs both a bid and an ask, so every row is two-sided; "narrow" is a
# spread under NARROW_SPREAD. Written once at the insert, never backfilled:
# a later book is not the book the rule saw.
BOOK_COLUMNS = {"bid": "REAL", "book_spread": "REAL"}
NARROW_SPREAD = 0.05


def add_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> None:
    have = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
    for col, kind in columns.items():
        if col not in have:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")


def book_split(conn: sqlite3.Connection, table: str, where: str = "1=1",
               args: tuple = ()) -> list[str]:
    """Report lines scoring narrow and wide books apart; rows from before the
    column are counted on their own line and never assigned to either."""
    lines = []
    for label, cond in ((f"narrow (< {NARROW_SPREAD * 100:.0f}c)", f"book_spread < {NARROW_SPREAD}"),
                        (f"wide (>= {NARROW_SPREAD * 100:.0f}c)", f"book_spread >= {NARROW_SPREAD}"),
                        ("not recorded", "book_spread IS NULL")):
        fired, settled, paid = conn.execute(
            f"SELECT COUNT(*), COALESCE(SUM(result IS NOT NULL), 0),"
            f" COALESCE(SUM(result = 'yes'), 0) FROM {table} WHERE ({where}) AND {cond}",
            args).fetchone()
        lines.append(f"  book at the fire {label}: fired {fired}, settled {settled}, paid {paid},"
                     f" lost {settled - paid}")
    return lines



def timing_lines(conn: sqlite3.Connection, table: str, where: str = "1=1",
                 args: tuple = ()) -> list[str]:
    """When the fires were really detected. `detected_at` is the clock of the
    run that first saw the bucket over the bar, not the schedule's hour:
    GitHub started the 12:51Z runs of 2026-12-16 .. 21 between 17:21Z and
    21:26Z. Hours are counted per fire (one meeting bucket, both venues),
    with the shortest lead any fire was recorded at."""
    rows = conn.execute(
        f"SELECT detected_at, MIN(lead_days) FROM {table} WHERE ({where})"
        f" GROUP BY detected_at ORDER BY detected_at", args).fetchall()
    if not rows:
        return []
    hours: dict[str, int] = {}
    for detected_at, _ in rows:
        hours[detected_at[11:13]] = hours.get(detected_at[11:13], 0) + 1
    spread = ", ".join(f"{h}Z x{n}" for h, n in sorted(hours.items()))
    return [f"  detected at (UTC hour of the run, per fire): {spread};"
            f" shortest lead {min(lead for _, lead in rows):.2f} d"]


_MONTHS = {m: i + 1 for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"])}
_MONTH_NAMES = {m: i + 1 for i, m in enumerate(
    ["january", "february", "march", "april", "may", "june", "july", "august",
     "september", "october", "november", "december"])}

# KXFEDDECISION-26OCT-H25 -> meeting 2026-10, bucket suffix H25
_KALSHI_RE = re.compile(rf"^{KALSHI_SERIES}-(\d{{2}})([A-Z]{{3}})-([A-Z]\d+)$")
_KALSHI_BUCKETS = {"C26": "cut_50plus", "C25": "cut_25", "H0": "hold",
                   "H25": "hike_25", "H26": "hike_50plus"}

# "Will the Fed decrease interest rates by 25 bps after the October 2026 meeting?"
# "Will there be no change in Fed interest rates after the October 2026 meeting?"
_POLY_RE = re.compile(
    r"(?i)(?:\b(decrease|increase)\s+interest\s+rates\s+by\s+(\d+)(\+?)\s*bps"
    r"|\b(no\s+change)\s+in\s+fed\s+interest\s+rates)\b.*?\bafter\s+the\s+"
    r"([A-Za-z]+)\s+(\d{4})\s+meeting")


def parse_kalshi(ticker: str) -> tuple[str, str] | None:
    """(meeting 'YYYY-MM', bucket) from a KXFEDDECISION market ticker."""
    m = _KALSHI_RE.match(ticker or "")
    if not m:
        return None
    yy, mon, suffix = m.groups()
    bucket = _KALSHI_BUCKETS.get(suffix)
    month = _MONTHS.get(mon)
    if bucket is None or month is None:
        return None
    return f"20{yy}-{month:02d}", bucket


def parse_polymarket(question: str) -> tuple[str, str] | None:
    """(meeting 'YYYY-MM', bucket) from a Polymarket Fed decision question."""
    if "fed" not in (question or "").lower():
        return None
    m = _POLY_RE.search(question)
    if not m:
        return None
    direction, bps, plus, no_change, month_name, year = m.groups()
    month = _MONTH_NAMES.get(month_name.lower())
    if month is None:
        return None
    if no_change:
        bucket = "hold"
    else:
        size = "50plus" if (plus or int(bps) >= 50) else bps
        bucket = f"{'cut' if direction.lower() == 'decrease' else 'hike'}_{size}"
    return f"{year}-{month:02d}", bucket


def parse(market: BinaryMarket) -> tuple[str, str] | None:
    if market.platform == "kalshi":
        return parse_kalshi(market.market_id)
    return parse_polymarket(market.question)


def kalshi_fee(price: float, fee_rate: float) -> float:
    return fee_rate * price * (1 - price)


@dataclass
class FedSignal:
    meeting: str
    bucket: str
    platform: str
    market_id: str
    kalshi_ticker: str | None
    ask: float
    other_mid: float | None
    lead_days: float
    net_return: float
    stake_usd: float
    detected_at: str = ""
    bid: float | None = None        # the firing venue's best bid at the fire

    @property
    def book_spread(self) -> float | None:
        return None if self.bid is None else round(self.ask - self.bid, 4)

    def __post_init__(self):
        if not self.detected_at:
            self.detected_at = datetime.now(timezone.utc).isoformat()


@dataclass
class BucketState:
    """One (meeting, bucket) across both venues, for the report."""
    meeting: str
    bucket: str
    decision_time: datetime | None
    kalshi: BinaryMarket | None = None
    polymarket: BinaryMarket | None = None


def _mid(m: BinaryMarket | None) -> float | None:
    if m is None:
        return None
    if m.yes_bid is not None and m.yes_ask is not None:
        return (m.yes_bid + m.yes_ask) / 2
    return m.yes_bid if m.yes_bid is not None else m.yes_ask


def group_buckets(markets: list[BinaryMarket],
                  parse_fn=None) -> dict[tuple[str, str], BucketState]:
    """Pair the two venues' markets by (meeting, bucket). The decision time is
    the earliest close across venues: Kalshi closes at the decision (2pm ET),
    Polymarket's endDate runs to the following morning. `parse_fn` lets the
    other-central-bank recorder (cb_watch) reuse this with its own parser."""
    out: dict[tuple[str, str], BucketState] = {}
    for m in markets:
        key = (parse_fn or parse)(m)
        if key is None:
            continue
        st = out.setdefault(key, BucketState(meeting=key[0], bucket=key[1], decision_time=None))
        if m.platform == "kalshi":
            st.kalshi = m
        elif m.platform == "polymarket":
            st.polymarket = m
        else:
            continue
        if m.close_time and (st.decision_time is None or m.close_time < st.decision_time):
            st.decision_time = m.close_time
    return out


class FedWatcher:
    def __init__(self, cfg: dict):
        self.min_price = float(cfg.get("min_price", 0.90))
        self.max_lead_days = float(cfg.get("max_lead_days", 7))
        # the other venue must carry the same bucket at least this high: a
        # bucket only one venue prices near certainty is a venue quirk, not
        # the reference agreeing
        self.agree_min = float(cfg.get("agree_min", 0.85))
        self.kalshi_fee_rate = float(cfg.get("kalshi_fee_rate", 0.07))
        # Polymarket's Fed markets charge takers too (feeSchedule rate 0.05 in
        # Oct 2026); this default applies only when Gamma omits the schedule
        self.poly_fee_rate = float(cfg.get("poly_fee_rate", 0.05))
        self.stake_usd = float(cfg.get("stake_usd", 25))
        # single-venue fires (cb_watch only, where Kalshi lists no market for
        # the bank): Polymarket's endDate can fall up to ~1 day AFTER the
        # announcement (ECB, RBA), so without a Kalshi close the lead must
        # clear this margin or the "fire" could be a known outcome
        self.single_venue_min_lead_days = float(cfg.get("single_venue_min_lead_days", 1.5))

    def net_return(self, platform: str, ask: float, fee_rate: float | None = None) -> float:
        if fee_rate is None:
            fee_rate = self.kalshi_fee_rate if platform == "kalshi" else self.poly_fee_rate
        return (1 - ask - kalshi_fee(ask, fee_rate)) / ask

    def evaluate(self, markets: list[BinaryMarket], now: datetime | None = None,
                 parse_fn=None, allow_single_venue: bool = False) -> list[FedSignal]:
        """Every (meeting, bucket, venue) the rule fires on right now.

        `allow_single_venue` (off for the Fed) records a Polymarket fire when
        no Kalshi market exists for the bucket at all, with `other_mid` None
        and the stricter lead floor above. A Kalshi market that exists but
        disagrees, or has no quote, still blocks the fire."""
        now = now or datetime.now(timezone.utc)
        signals: list[FedSignal] = []
        for st in group_buckets(markets, parse_fn).values():
            if st.decision_time is None:
                continue
            lead = (st.decision_time - now).total_seconds() / 86400
            if lead <= 0 or lead > self.max_lead_days:
                continue
            for venue, other in ((st.kalshi, st.polymarket), (st.polymarket, st.kalshi)):
                if venue is None or venue.yes_ask is None or venue.yes_bid is None:
                    continue  # one-sided book: no entry price to record
                if venue.yes_ask < self.min_price:
                    continue
                other_mid = _mid(other)
                if (other is None and allow_single_venue and venue.platform == "polymarket"):
                    if lead < self.single_venue_min_lead_days:
                        continue
                elif other_mid is None or other_mid < self.agree_min:
                    log.info("fed: %s %s at %.2f on %s but the other venue reads %s — "
                             "not fired", st.meeting, st.bucket, venue.yes_ask,
                             venue.platform,
                             "absent" if other_mid is None else f"{other_mid:.2f}")
                    continue
                signals.append(FedSignal(
                    meeting=st.meeting, bucket=st.bucket, platform=venue.platform,
                    market_id=venue.market_id,
                    kalshi_ticker=st.kalshi.market_id if st.kalshi else None,
                    ask=venue.yes_ask, other_mid=other_mid, lead_days=round(lead, 2),
                    net_return=round(self.net_return(venue.platform, venue.yes_ask, venue.fee_rate), 4),
                    stake_usd=self.stake_usd, detected_at=now.isoformat(),
                    bid=venue.yes_bid,
                ))
        return signals


def ensure_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    add_columns(conn, "fed_signals", BOOK_COLUMNS)
    conn.commit()


def record(conn: sqlite3.Connection, signals: list[FedSignal]) -> int:
    """Persist first fires only: the rule buys once and holds, so the entry is
    the first price it saw, not the last."""
    ensure_schema(conn)
    n = 0
    for s in signals:
        cur = conn.execute(
            "INSERT OR IGNORE INTO fed_signals (detected_at, meeting, bucket, platform,"
            " market_id, kalshi_ticker, ask, other_mid, lead_days, net_return, stake_usd,"
            " bid, book_spread) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (s.detected_at, s.meeting, s.bucket, s.platform, s.market_id, s.kalshi_ticker,
             s.ask, s.other_mid, s.lead_days, s.net_return, s.stake_usd, s.bid, s.book_spread))
        if cur.rowcount:
            n += 1
            log.info("FED rule fired: %s %s YES@%.3f on %s (other venue %.2f, %.1fd out, "
                     "+%.2f%% if it pays, stake $%.0f)", s.meeting, s.bucket, s.ask,
                     s.platform, s.other_mid or 0, s.lead_days, s.net_return * 100,
                     s.stake_usd)
    conn.commit()
    return n


def settle(conn: sqlite3.Connection, results: dict[str, str],
           now: datetime | None = None) -> int:
    """Score open rows from Kalshi settlements (ticker -> 'yes'|'no'). Both
    venues resolve on the same FOMC outcome, so a Polymarket row settles on
    its Kalshi counterpart."""
    ensure_schema(conn)
    ts = (now or datetime.now(timezone.utc)).isoformat()
    n = 0
    for row_id, ticker in conn.execute(
            "SELECT id, kalshi_ticker FROM fed_signals WHERE result IS NULL").fetchall():
        res = results.get(ticker or "")
        if res in ("yes", "no"):
            conn.execute("UPDATE fed_signals SET result=?, settled_at=? WHERE id=?",
                         (res, ts, row_id))
            n += 1
    conn.commit()
    return n


@dataclass
class Record:
    n_fired: int
    n_settled: int
    n_paid: int
    mean_net_return: float      # per $1, over settled rows, losses counted as -1
    breakeven_surprise: float   # loss rate at which the mean settled win nets zero
    surprise_upper95: float | None  # rule of three on zero losses, else observed rate


def scorecard(conn: sqlite3.Connection) -> Record:
    ensure_schema(conn)
    n_fired = conn.execute("SELECT COUNT(*) FROM fed_signals").fetchone()[0]
    rows = conn.execute(
        "SELECT net_return, result FROM fed_signals WHERE result IS NOT NULL").fetchall()
    n = len(rows)
    paid = [r for r, res in rows if res == "yes"]
    realized = [r if res == "yes" else -1.0 for r, res in rows]
    mean_ret = sum(realized) / n if n else 0.0
    win = sum(paid) / len(paid) if paid else 0.0
    breakeven = win / (1 + win) if win > 0 else 0.0
    if n == 0:
        upper = None
    elif len(paid) == n:
        upper = min(1.0, 3 / n)        # a rate cannot exceed 100% (n < 3)
    else:
        upper = (n - len(paid)) / n
    return Record(n_fired=n_fired, n_settled=n, n_paid=len(paid),
                  mean_net_return=round(mean_ret, 4), breakeven_surprise=round(breakeven, 4),
                  surprise_upper95=None if upper is None else round(upper, 4))


def state_lines(markets: list[BinaryMarket], now: datetime | None = None,
                parse_fn=None) -> list[str]:
    """Human-readable live state of every open meeting across both venues."""
    now = now or datetime.now(timezone.utc)
    by_meeting: dict[str, list[BucketState]] = {}
    for st in group_buckets(markets, parse_fn).values():
        by_meeting.setdefault(st.meeting, []).append(st)
    lines = []
    for meeting in sorted(by_meeting):
        sts = sorted(by_meeting[meeting], key=lambda s: s.bucket)
        dt = next((s.decision_time for s in sts if s.decision_time), None)
        lead = f"{(dt - now).total_seconds() / 86400:.1f}d out" if dt else "no close time"
        lines.append(f"{meeting}  ({lead})")
        for st in sts:
            k, p = _mid(st.kalshi), _mid(st.polymarket)
            lines.append(f"  {st.bucket:<12} kalshi {'-' if k is None else f'{k:.2f}':>5}"
                         f"   polymarket {'-' if p is None else f'{p:.2f}':>5}")
    return lines


EXPORT_FIELDS = ["detected_at", "meeting", "bucket", "platform", "market_id", "kalshi_ticker",
                 "ask", "other_mid", "lead_days", "net_return", "stake_usd", "result",
                 "settled_at", *BOOK_COLUMNS]


def export_csv(conn: sqlite3.Connection, path: Path) -> int:
    """Write the whole signal table to a CSV so the record outlives the SQLite
    file (the sandbox that runs this is ephemeral; the repo is not)."""
    ensure_schema(conn)
    rows = conn.execute(
        f"SELECT {', '.join(EXPORT_FIELDS)} FROM fed_signals ORDER BY meeting, bucket, platform"
    ).fetchall()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.writer(f)
        w.writerow(EXPORT_FIELDS)
        w.writerows(rows)
    return len(rows)


def restore_csv(conn: sqlite3.Connection, path: Path, table: str, fields: list[str]) -> int:
    """Seed an EMPTY signal table from its committed CSV copy. The sandbox that
    runs the recorder is ephemeral: a fresh one starts with no SQLite file, and
    without this it would export zero rows over the committed record and
    re-record "first" fires at that day's prices instead of the original
    entries. A table that already has rows is never touched."""
    if not path.exists() or conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]:
        return 0
    with path.open(newline="") as f:
        rows = [r for r in csv.DictReader(f) if r.get("detected_at")]
    for r in rows:
        conn.execute(f"INSERT OR IGNORE INTO {table} ({', '.join(fields)}) "
                     f"VALUES ({', '.join('?' * len(fields))})",
                     [r.get(k) if r.get(k) not in ("", None) else None for k in fields])
    conn.commit()
    return len(rows)


def run_cycle(conn: sqlite3.Connection, watcher: FedWatcher,
              markets: list[BinaryMarket], settled: dict[str, str]) -> tuple[int, int]:
    """Evaluate, record first fires, settle. Returns (new rows, settled rows)."""
    return record(conn, watcher.evaluate(markets)), settle(conn, settled)


def main() -> None:
    import yaml

    from .feeds import KalshiFeed, PolymarketFeed
    from .main import ROOT, open_db

    parser = argparse.ArgumentParser(description="Fed decision rule watcher (records, never trades)")
    parser.add_argument("--report", action="store_true",
                        help="print the settled record and current state without recording")
    parser.add_argument("--export", default="docs/fed_signals.csv",
                        help="CSV copy of the signal table, written after every recording run")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    with open(ROOT / "config.yaml") as f:
        cfg = yaml.safe_load(f) or {}
    conn = open_db(ROOT / cfg.get("storage", {}).get("db_path", "data/arb.db"))
    watcher = FedWatcher(cfg.get("fed_watch", {}))
    kalshi, poly = KalshiFeed(), PolymarketFeed()
    markets = kalshi.series_markets(KALSHI_SERIES) + poly.tagged_markets(POLY_TAG)
    settled = kalshi.series_results(KALSHI_SERIES)
    ensure_schema(conn)
    restored = restore_csv(conn, ROOT / args.export, "fed_signals", EXPORT_FIELDS)
    if restored:
        print(f"restored {restored} row(s) from {args.export} into an empty signal table")
    if not args.report:
        new, done = run_cycle(conn, watcher, markets, settled)
        n = export_csv(conn, ROOT / args.export)
        print(f"recorded {new} new fire(s), settled {done} row(s); {n} row(s) exported to {args.export}")
    print("\n".join(state_lines(markets)) or "no open Fed decision markets on either venue")
    rec = scorecard(conn)
    print(f"\nrecord: fired {rec.n_fired}, settled {rec.n_settled}, paid {rec.n_paid}, "
          f"mean net return {rec.mean_net_return:+.2%}, breakeven surprise rate "
          f"{rec.breakeven_surprise:.2%}, surprise-rate upper bound "
          f"{'n/a' if rec.surprise_upper95 is None else f'{rec.surprise_upper95:.1%}'}")
    print("\n".join(book_split(conn, "fed_signals") + timing_lines(conn, "fed_signals")))
    for row in conn.execute(
            "SELECT detected_at, meeting, bucket, platform, ask, other_mid, lead_days,"
            " net_return, result FROM fed_signals ORDER BY meeting, bucket, platform"):
        print("  " + " | ".join(str(x) for x in row))


if __name__ == "__main__":
    main()
