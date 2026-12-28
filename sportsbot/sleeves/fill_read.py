"""
The registered read of a live maker test, computed from the rows the live bot publishes (2026-12-22).

T-967 (the 15-minute streak maker) fixed its statistic before any order existed: the mean 60-second markout per filled
contract, clustered by window close, read ONCE at 150 filled orders. Ledger amendments 3 and 3a say how a file of orders
is read, and this module implements those rows. Where this text and the ledger differ, the ledger wins.

It reads. It never trades, sizes or stops anything, and nothing it prints is an instruction to a live system.

    python -m mandel.live.fill_read rows.jsonl                    # the read, as JSON
    python -m mandel.live.fill_read rows.jsonl --frozen read.json # score a recorded list of 150 ids and report changes

Input: JSON lines, a JSON array or CSV. A row is an order, a later state of an order, or a repeat. COLUMNS below is the
one place that says which source names are read for each field; a dot reaches into a nested object (or a JSON string).

What a row must say (names are the canonical ones; see COLUMNS for the accepted spellings):
    mode, arm        "live" and the registered arm tag. Paper, shadow and other arms are counted apart.
    order_id         the venue's order id. Rows are collapsed by it. A rejected order has none.
    status           resting, filled, done, cancelled, expired or rejected.
    market, side     the venue's ticker, and the side bought ("yes" or "no").
    window_close     the instant the window closes. It is the cluster, the same for every coin of that window.
    order_time, limit_price
    streak           the length of the same-direction run that triggered the order, a whole number of 3 or more.
    fill_size        contracts filled so far (cumulative, never summed across rows), fill_price (0..1, side bought).
    venue_fill_time  the venue's own fill time, or else fill_time (when the bot first saw the fill) together with
                     poll_interval_s and seen_gap_s (seconds since the order was last polled before that sighting).
    fills            optional parts [{t, size, price}]: the first part gives the fill time, the sizes add up.
    fee_usd          the venue's charge for the order, in dollars. It is never assumed to be zero.
    result           1 if the side bought won, 0 if it lost, or market_result ("yes"/"no", the market's own result).
    marks            the book after the fill: [{t_rel, yes_bid, no_bid}], t_rel in seconds after the fill. Or flat
                     columns for 5s, 60s and 300s: yes_bid_60s, no_bid_60s, offset_60s. A file with only a mid gives
                     mid_60s, offset_60s and mid_frame ("side_bought" or "yes").
    exclude, exclude_reason   an order the bot flags as sent outside the rule, with a reason from EXCLUDE_REASONS.

The frame. Venue bids and the market's own result are converted here and claim nothing. A mid, or a 0/1 result with no
market result beside it, is the file's claim, and the read refuses a verdict unless the 300-second marks of winners and
losers can confirm it (see _frame_check). Every unreadable filled order blocks the read, wherever it sorts.

Tolerant of spelling (epoch seconds, milliseconds or ISO times, true/false as text), strict about meaning: a row that
cannot be placed blocks the verdict and is counted with its reason. Nothing is guessed, converted or defaulted.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any, Iterable, Optional

MIN_FILLS = 150            # T-967: read once at 150 filled orders
T_BAR = 2.0                # clustered t on the 60-second markout, compared unrounded, no tolerance
SETTLE_FLOOR_C = -1.0      # both settlement means must be at or above this, in cents
FLOOR_TOL_C = 1e-9         # amendment 3a: floating point allowance on the floor only
REGISTERED_ARM = "T-967"
WINDOW_S = 900             # a 15-minute window closes on a quarter hour
HORIZONS = (5, 60, 300)
MARK_SPAN_S = 5.0          # a mark within this many seconds of the horizon may stand in
MARK_ON_TIME_S = 1.0       # the book is logged each second: nearer than this is the mark itself, not a stand-in
MAX_SPREAD = 0.10          # a wider book has no mid
MAX_SEEN_GAP_S = 5.0       # a fill first seen later than this after the previous poll has no valid marks
MAKER_FEE_RATE = 0.0175    # the venue's maker fee, rounded up to a whole cent per order; the bound adds one cent
FRAME_MIN_N = 10           # winners and losers needed on a side before the frame check speaks
EPOCH_RANGE = (1767225600.0, 1861920000.0)     # 2026-01-01 to 2029-01-01 UTC
EXCLUDE_REASONS = ("restart_duplicate", "outside_rule", "second_position", "manual_order", "test_order")

# canonical field -> the source spellings read for it. The producer's order row calls the limit `price`, the order time
# `ts`, the cumulative fill `filled`, and keeps the close, streak and parts inside `raw`. Its order row also has a
# `fee` column that it never updates, so that name is deliberately absent: the booked charge is in the position.
COLUMNS = {
    "order_id": ("order_id", "venue_order_id"),
    "client_id": ("client_id",),
    "mode": ("mode",),
    "arm": ("arm", "raw.arm"),
    "status": ("status",),
    "market": ("market", "ticker"),
    "side": ("side",),
    "window_close": ("window_close", "raw.window_close"),
    "streak": ("streak", "raw.streak"),
    "order_time": ("order_time", "ts"),
    "limit_price": ("limit_price", "price"),
    "fill_size": ("fill_size", "filled"),
    "fill_price": ("fill_price",),
    "venue_fill_time": ("venue_fill_time",),
    "fill_time": ("fill_time", "position.opened"),
    "poll_interval_s": ("poll_interval_s", "order_poll_s"),
    "seen_gap_s": ("seen_gap_s",),
    "fills": ("fills", "raw.fills"),
    "fee": ("fee_usd", "fee_booked", "position.raw.fee"),
    "result": ("result", "won"),
    "market_result": ("market_result", "position.how"),
    "marks": ("marks",),
    "mid_frame": ("mid_frame",),
    "exclude": ("exclude",),
    "exclude_reason": ("exclude_reason",),
}
for _h in HORIZONS:
    COLUMNS.update({f"yes_bid_{_h}s": (f"yes_bid_{_h}s",), f"no_bid_{_h}s": (f"no_bid_{_h}s",),
                    f"mid_{_h}s": (f"mid_{_h}s",), f"offset_{_h}s": (f"offset_{_h}s",)})
MARK_KEYS = {"offset": ("t_rel", "offset_s"), "yes_bid": ("yes_bid",), "no_bid": ("no_bid",), "mid": ("mid",)}
PART_KEYS = {"t": ("t", "time"), "size": ("size",), "price": ("price",)}

_MISSING = object()


class Bad(Exception):
    """A value that is present and cannot be read as what its column means."""


def _blank(v) -> bool:
    return v is None or (isinstance(v, str) and v.strip() == "")


def _num(v) -> Optional[float]:
    """A finite number, or None when blank. Anything else raises Bad: '52c' and '$0.01' are not numbers."""
    if _blank(v):
        return None
    if isinstance(v, bool):
        raise Bad("a true/false value where a number belongs")
    try:
        x = float(v)
    except (TypeError, ValueError):
        raise Bad(f"not a number: {str(v)[:20]!r}") from None
    if not math.isfinite(x):
        raise Bad("not a finite number")
    return x


def _flag(v) -> Optional[bool]:
    """True/false however it is spelled, None when blank. In CSV the text 'False' must not read as true."""
    if _blank(v):
        return None
    if isinstance(v, bool):
        return v
    s = str(v).strip().lower()
    if s in ("true", "1", "1.0", "yes", "y", "t"):
        return True
    if s in ("false", "0", "0.0", "no", "n", "f"):
        return False
    raise Bad(f"not true or false: {str(v)[:20]!r}")


def _epoch(v) -> Optional[float]:
    """An instant as seconds since 1970: epoch seconds, epoch milliseconds (told by magnitude) or an ISO time (a
    trailing Z, any number of fraction digits, no zone meaning UTC). None when it is not a time inside EPOCH_RANGE, so
    a date written 20261222 or 2026-12-22, or a count of microseconds, is refused, never sorted as if it were a time."""
    from datetime import datetime, timezone
    if _blank(v) or isinstance(v, bool):
        return None
    x = None
    if isinstance(v, (int, float)):
        x = float(v)
    else:
        s = str(v).strip()
        try:
            x = float(s)
        except ValueError:
            if ":" not in s:
                return None                            # a date with no time of day is not an instant
            s = s.replace("Z", "+00:00").replace("z", "+00:00")
            if "." in s:
                head, tail = s.split(".", 1)
                cut = next((i for i, ch in enumerate(tail) if ch in "+-"), len(tail))
                s = f"{head}.{(tail[:cut] + '000000')[:6]}{tail[cut:]}"
            try:
                d = datetime.fromisoformat(s)
            except ValueError:
                return None
            x = (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()
    if not math.isfinite(x):
        return None
    if x > 1e11:
        x /= 1000.0
    return x if EPOCH_RANGE[0] <= x < EPOCH_RANGE[1] else None


def _reach(row: dict, path: str):
    cur: Any = row
    for key in path.split("."):
        if isinstance(cur, str) and cur.lstrip().startswith("{"):
            try:
                cur = json.loads(cur)
            except ValueError:
                return _MISSING
        if not isinstance(cur, dict) or key not in cur:
            return _MISSING
        cur = cur[key]
    return cur


def _get(row: dict, name: str, table: dict = COLUMNS):
    """The value of a canonical field, or None. Two accepted spellings that are both filled and differ raise Bad."""
    found = [v for v in (_reach(row, p) for p in table[name]) if v is not _MISSING and not _blank(v)]
    if not found:
        return None
    if any(not _same(v, found[0]) for v in found[1:]):
        raise Bad(f"{name} is given twice with different values")
    return found[0]


def _same(a, b) -> bool:
    """Two spellings of one value. Numbers are compared as numbers, so 0 and "0.0" agree; anything else as text."""
    if all(isinstance(v, (int, float, str)) and not isinstance(v, bool) for v in (a, b)):
        try:
            return float(a) == float(b)
        except ValueError:
            pass
    return json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)


def load(path: str) -> list[dict]:
    """Rows from JSON lines, a JSON array or CSV. A line that cannot be read becomes a marker row, which read() counts
    and which blocks the verdict: a cut-off line may have been a filled order."""
    p = Path(path)
    text = p.read_text(encoding="utf-8-sig")
    if p.suffix.lower() == ".csv":
        return [dict(r) for r in csv.DictReader(text.splitlines())]
    if text.lstrip().startswith("["):
        try:
            whole = json.loads(text)
        except ValueError:
            return [{"__unreadable_line__": 1}]
        return [r if isinstance(r, dict) else {"__unreadable_line__": i + 1} for i, r in enumerate(whole)]
    rows = []
    for i, line in enumerate(text.splitlines(), 1):
        line = line.strip()
        if not line:
            continue
        try:
            r = json.loads(line)
        except ValueError:
            r = None
        rows.append(r if isinstance(r, dict) else {"__unreadable_line__": i})
    return rows


def clustered_mean(obs: Iterable[tuple]) -> dict:
    """Weighted mean of `value` over (cluster, weight, value) with a cluster-robust standard error.

    The mean is a ratio, sum(w*v) / sum(w); its variance is the linearised one, G/(G-1) * sum_g (S_g - mean*W_g)^2 /
    W^2, where S_g and W_g are a cluster's weighted sum and weight. With fewer than two clusters there is no standard
    error and t is None."""
    S, W = {}, {}
    for c, w, v in obs:
        if w is None or v is None or w <= 0:
            continue
        S[c] = S.get(c, 0.0) + w * v
        W[c] = W.get(c, 0.0) + w
    G, wt = len(W), sum(W.values())
    if not G or wt <= 0:
        return dict(mean=None, se=None, t=None, clusters=0, weight=0.0)
    m = sum(S.values()) / wt
    if G < 2:
        return dict(mean=m, se=None, t=None, clusters=G, weight=wt)
    var = G / (G - 1) * sum((S[c] - m * W[c]) ** 2 for c in W) / wt ** 2
    se = math.sqrt(var)
    return dict(mean=m, se=se, t=(m / se if se > 0 else None), clusters=G, weight=wt)


# ---------------------------------------------------------------------------------------------------- one row

def _price(v, what: str, lo_open: bool = True) -> Optional[float]:
    x = _num(v)
    if x is None:
        return None
    if not (0.0 < x < 1.0 if lo_open else 0.0 <= x <= 1.0):
        raise Bad(f"{what} outside 0..1 (a price is in dollars, never cents)")
    return x


def _side_mid(side: str, mark: dict, frame: Optional[str]) -> Optional[float]:
    """The mid of the side bought at one mark, or None when the mark has no mid (one side unquoted, or a spread wider
    than MAX_SPREAD). The venue quotes a YES bid and a NO bid; the ask of a side is one minus the other side's bid."""
    yb, nb = _price(mark.get("yes_bid"), "yes_bid", False), _price(mark.get("no_bid"), "no_bid", False)
    if yb is not None or nb is not None:
        if yb is None or nb is None or yb <= 0 or nb <= 0:
            return None
        spread = 1.0 - yb - nb
        if spread < -1e-9:
            raise Bad("yes_bid and no_bid cross")
        if spread > MAX_SPREAD + 1e-9:
            return None
        mid_yes = (yb + 1.0 - nb) / 2.0
        return mid_yes if side == "yes" else 1.0 - mid_yes
    mid = _price(mark.get("mid"), "mid", False)
    if mid is None:
        return None
    if frame == "side_bought":
        return mid
    if frame == "yes":
        return mid if side == "yes" else 1.0 - mid
    raise Bad("a mid without mid_frame (side_bought or yes)")


def _marks(row: dict, side: str) -> dict:
    """{horizon: (side mid, offset, stood_in)} for the horizons that have a valid mark within MARK_SPAN_S."""
    frame = _get(row, "mid_frame")
    frame = str(frame).strip().lower() if frame is not None else None
    cands: dict = {h: [] for h in HORIZONS}          # horizon -> [(offset, mid or None)]
    listed = _get(row, "marks")
    if isinstance(listed, str):
        try:
            listed = json.loads(listed)
        except ValueError:
            raise Bad("marks is not a list") from None
    if listed is not None:
        if not isinstance(listed, list) or not all(isinstance(m, dict) for m in listed):
            raise Bad("marks is not a list of objects")
        for m in listed:
            off = _num(_get(m, "offset", MARK_KEYS))
            if off is None:
                raise Bad("a mark without its seconds after the fill")
            mk = {k: _get(m, k, MARK_KEYS) for k in ("yes_bid", "no_bid", "mid")}
            for h in HORIZONS:
                if abs(off - h) <= MARK_SPAN_S:
                    cands[h].append((off, _side_mid(side, mk, frame)))
    for h in HORIZONS:
        mk = {"yes_bid": _get(row, f"yes_bid_{h}s"), "no_bid": _get(row, f"no_bid_{h}s"), "mid": _get(row, f"mid_{h}s")}
        if all(v is None for v in mk.values()):
            continue
        off = _num(_get(row, f"offset_{h}s"))
        if off is None:
            raise Bad("a mark without its seconds after the fill")
        if abs(off - h) <= MARK_SPAN_S:
            cands[h].append((off, _side_mid(side, mk, frame)))
        else:
            _side_mid(side, mk, frame)               # still checked for range and frame
    out = {}
    for h, c in cands.items():
        valid = sorted((abs(off - h), off, mid) for off, mid in c if mid is not None)
        if valid:
            d, off, mid = valid[0]
            nearer_invalid = any(m is None and abs(o - h) < d for o, m in c)
            out[h] = (mid, off, d > MARK_ON_TIME_S or nearer_invalid)
    return out


def _parse(row: dict, arm: str) -> dict:
    """One row as (kind, fields). kind: 'unplaced' (with a reason), 'paper', 'other_arm', or 'order'."""
    if "__unreadable_line__" in row:
        return dict(kind="unplaced", reason="line_not_readable")
    try:
        mode, tag = _get(row, "mode"), _get(row, "arm")
        mode = str(mode).strip().lower() if mode is not None else None
        if mode not in ("live", "paper", "shadow"):
            return dict(kind="unplaced", reason="mode_unreadable")
        if tag is None:
            return dict(kind="unplaced", reason="arm_unreadable")
        if mode != "live":
            return dict(kind="paper")
        if str(tag).strip().lower() != arm.lower():
            return dict(kind="other_arm", arm=str(tag).strip())
        o = dict(kind="order", bad=[])
        oid, cid = _get(row, "order_id"), _get(row, "client_id")
        o["id"] = str(oid).strip() if oid is not None else None
        o["client_id"] = str(cid).strip() if cid is not None else None
        st = _get(row, "status")
        o["status"] = {"canceled": "cancelled", "executed": "filled"}.get(str(st).strip().lower(), str(st).strip().lower()) if st is not None else None
        ex = _flag(_get(row, "exclude"))
        reason = _get(row, "exclude_reason")
        o["exclude"] = bool(ex)
        o["exclude_reason"] = str(reason).strip().lower() if reason is not None else None
        if ex and o["exclude_reason"] not in EXCLUDE_REASONS:
            return dict(kind="unplaced", reason="exclude_reason_unreadable")
        if not ex and reason is not None:
            return dict(kind="unplaced", reason="exclude_reason_without_flag")
        market, side = _get(row, "market"), _get(row, "side")
        o["market"] = str(market).strip() if market is not None else None
        o["side"] = str(side).strip().lower() if side is not None else None
    except Bad as e:
        return dict(kind="unplaced", reason="identity_unreadable", detail=str(e))

    def field(name, fn, reason):
        try:
            return fn()
        except Bad:
            o["bad"].append(reason)
            return None

    # The frame of a row is the file's own claim when it carries a mid, or a 0/1 result with no market result beside it.
    # Venue bids and the market's own result are converted here, so they claim nothing.
    o["frame_claim"] = _claims_mid(row)
    o["order_t"] = _epoch(_get_soft(row, "order_time"))
    o["limit"] = field("limit_price", lambda: _price(_get(row, "limit_price"), "limit_price"), "limit_unreadable")
    o["n"] = field("fill_size", lambda: _num(_get(row, "fill_size")), "fill_size_unreadable")
    o["px"] = field("fill_price", lambda: _price(_get(row, "fill_price"), "fill_price"), "fill_price_unreadable")
    raw_close = _get_soft(row, "window_close")
    o["close"] = _epoch(raw_close)
    if o["close"] is not None and o["close"] % WINDOW_S != 0:
        o["close"] = None                              # a fill time or order time put in the column is not a close
    o["close_given"] = raw_close is not None
    o["streak"] = field("streak", lambda: _num(_get(row, "streak")), "streak_unreadable")
    o["fee"] = field("fee", lambda: _num(_get(row, "fee")), "fee_unreadable")

    def result():
        r, mr = _get(row, "result"), _get(row, "market_result")
        won = None
        if r is not None:
            text = str(r).strip().lower()
            if isinstance(r, bool) or text in ("true", "false"):
                won = text == "true"
            else:
                try:
                    x = _num(r)
                except Bad:
                    x = None                                # 'yes'/'no' is the market's result: give market_result
                if x not in (0.0, 1.0):
                    raise Bad("result is not 0 or 1")
                won = bool(x)
            o["frame_claim"] = o["frame_claim"] or mr is None   # a 0/1 with no market result: its frame is the file's word
        if mr is not None:
            s = str(mr).strip().lower()
            s = s[len("settled "):] if s.startswith("settled ") else s
            if s not in ("yes", "no") or o["side"] not in ("yes", "no"):
                raise Bad("market_result is not yes or no")
            if won is not None and won != (s == o["side"]):
                raise Bad("result and market_result disagree")
            won = s == o["side"]
        return None if won is None else (1.0 if won else 0.0)

    o["result"] = field("result", result, "result_unreadable")

    def times():
        parts = _get(row, "fills")
        if isinstance(parts, str):
            try:
                parts = json.loads(parts)
            except ValueError:
                raise Bad("fills is not a list") from None
        first_part = None
        if parts is not None:
            if not isinstance(parts, list) or not parts or not all(isinstance(p, dict) for p in parts):
                raise Bad("fills is not a list of parts")
            ts = [_epoch(_get(p, "t", PART_KEYS)) for p in parts]
            sizes = [_num(_get(p, "size", PART_KEYS)) for p in parts]
            if any(t is None for t in ts) or any(s is None or s <= 0 for s in sizes):
                raise Bad("a part without a time or a size")
            if o["n"] is not None and abs(sum(sizes) - o["n"]) > 1e-6:
                raise Bad("the parts do not add up to the cumulative fill")
            prices = [_price(_get(p, "price", PART_KEYS), "part price") for p in parts]
            if any(x is not None for x in prices):
                if any(x is None for x in prices):
                    raise Bad("some parts have a price and some do not")
                w = sum(s * x for s, x in zip(sizes, prices)) / sum(sizes)
                if o["px"] is not None and abs(w - o["px"]) > 1e-6:
                    raise Bad("fill_price is not the size-weighted price of the parts")
            first_part = min(ts)
        vt_raw, bt_raw = _get(row, "venue_fill_time"), _get(row, "fill_time")
        vt, bt = _epoch(vt_raw), _epoch(bt_raw)
        if (vt_raw is not None and vt is None) or (bt_raw is not None and bt is None):
            raise Bad("a fill time that is not a time")
        if vt is not None:
            return vt, True, True
        seen = bt if bt is not None else first_part
        if bt is not None and first_part is not None and abs(bt - first_part) > 1e-3:
            raise Bad("fill_time is not the time of the first part")
        if seen is None:
            return None, False, False
        poll, gap = _num(_get(row, "poll_interval_s")), _num(_get(row, "seen_gap_s"))
        if poll is None or poll <= 0 or gap is None or gap < 0:
            raise Bad("a fill time seen by the bot needs poll_interval_s and seen_gap_s")
        return seen, False, (gap <= MAX_SEEN_GAP_S and poll <= MAX_SEEN_GAP_S)

    got = field("fill_time", times, "fill_time_unreadable")
    o["fill_t"], o["venue_time"], o["marks_valid"] = got if got else (None, False, False)
    o["fill_claim"] = any(not _blank(_get_soft(row, k)) for k in ("fill_time", "venue_fill_time", "fills", "fill_price")) \
        or bool(o["n"]) or "fill_size_unreadable" in o["bad"]
    o["marks"] = {}
    if o["side"] in ("yes", "no"):
        o["marks"] = field("marks", lambda: _marks(row, o["side"]), "mark_unreadable") or {}
    return o


def _get_soft(row: dict, name: str, table: dict = COLUMNS):
    try:
        return _get(row, name, table)
    except Bad:
        return None


def _claims_mid(row: dict) -> bool:
    if any(not _blank(_get_soft(row, f"mid_{h}s")) for h in HORIZONS):
        return True
    listed = _get_soft(row, "marks")
    if isinstance(listed, str):
        try:
            listed = json.loads(listed)
        except ValueError:
            return True
    if listed is None:
        return False
    if not isinstance(listed, list):
        return True
    return any(not isinstance(m, dict) or not _blank(_get_soft(m, "mid", MARK_KEYS)) for m in listed)


# ------------------------------------------------------------------------------------------------- one order

_STATUS_RANK = {None: 0, "resting": 1, "done": 2, "cancelled": 2, "expired": 2, "filled": 3, "rejected": 2}
_FIXED = ("market", "side", "close", "limit", "px", "fill_t", "streak", "order_t", "result", "fee")


def _merge(rows: list[dict]) -> dict:
    """The rows of one order id as one order. A later state fills what an earlier one left empty; the cumulative fill
    is the largest value seen, never the sum; a field that two rows state differently is a conflict."""
    o = dict(rows[0], bad=list(rows[0]["bad"]))
    for r in rows[1:]:
        o["bad"] += [b for b in r["bad"] if b not in o["bad"]]
        for k in _FIXED:
            if o[k] is None:
                o[k] = r[k]
            elif r[k] is not None and (abs(o[k] - r[k]) > 1e-9 if isinstance(o[k], float) else o[k] != r[k]):
                if "rows_conflict" not in o["bad"]:
                    o["bad"].append("rows_conflict")
        if r["n"] is not None and (o["n"] is None or r["n"] > o["n"]):
            o["n"] = r["n"]
        if _STATUS_RANK.get(r["status"], 0) > _STATUS_RANK.get(o["status"], 0):
            o["status"] = r["status"]
        if (o["exclude"], o["exclude_reason"]) != (r["exclude"], r["exclude_reason"]) and "rows_conflict" not in o["bad"]:
            o["bad"].append("rows_conflict")
        for h, m in r["marks"].items():
            if h not in o["marks"]:
                o["marks"] = {**o["marks"], h: m}
            elif abs(o["marks"][h][0] - m[0]) > 1e-9 and "rows_conflict" not in o["bad"]:
                o["bad"].append("rows_conflict")
        o["venue_time"] = o["venue_time"] or r["venue_time"]
        o["close_given"] = o["close_given"] or r["close_given"]
        o["frame_claim"] = o["frame_claim"] or r["frame_claim"]
        o["fill_claim"] = o["fill_claim"] or r["fill_claim"]
    stated = [r["marks_valid"] for r in rows if r["fill_t"] is not None]
    o["marks_valid"] = bool(stated) and all(stated)
    return o


def _max_fee(n: float, px: float) -> float:
    return math.ceil(round(MAKER_FEE_RATE * n * px * (1 - px) * 100, 6)) / 100 + 0.01


def _check_fill(o: dict) -> list[str]:
    """Why a filled order cannot be scored as it stands. Empty when it can (it may still be unsettled or unmarked)."""
    bad = list(o["bad"])
    add = lambda r: bad.append(r) if r not in bad else None  # noqa: E731
    if o["id"] is None:
        add("no_order_id")
    if o["side"] not in ("yes", "no"):
        add("side_unreadable")
    if not o["market"]:
        add("market_unreadable")
    if o["n"] is None or o["n"] <= 0:
        add("fill_size_unreadable")
    if o["px"] is None:
        add("fill_price_unreadable")
    if o["limit"] is None:
        add("limit_unreadable")
    elif o["px"] is not None and o["px"] > o["limit"] + 1e-9:
        add("fill_above_limit")
    if o["fill_t"] is None:
        add("fill_time_unreadable")
    if o["close"] is None:
        add("window_close_unreadable")
    elif o["fill_t"] is not None and not (o["close"] - WINDOW_S <= o["fill_t"] <= o["close"]):
        add("fill_outside_its_window")
    if o["order_t"] is None:
        add("order_time_unreadable")
    elif o["fill_t"] is not None and o["venue_time"] is False and o["fill_t"] < o["order_t"] - 1e-6:
        add("fill_before_order")
    if o["result"] is not None:
        if o["fee"] is None:
            add("fee_unreadable")
    if o["fee"] is not None and o["n"] and o["px"] is not None and not (0.0 <= o["fee"] <= _max_fee(o["n"], o["px"]) + 1e-9):
        add("fee_out_of_range")
    if not o["exclude"]:
        s = o["streak"]
        if s is None:
            add("streak_missing")
        elif s != int(s) or s < 0:
            add("streak_unreadable")
        elif s < 3:
            add("streak_under_3")
    return bad


def _sort_key(o: dict) -> tuple:
    return (o["fill_t"], o["close"], o["market"], o["id"])


def _scored_fields(o: dict) -> dict:
    r9 = lambda x: None if x is None else round(float(x), 9)  # noqa: E731
    marks = {str(h): ([r9(o["marks"][h][0]), r9(o["marks"][h][1])] if o["marks_valid"] and h in o["marks"] else None) for h in HORIZONS}
    return dict(id=o["id"], fill_t=r9(o["fill_t"]), close=r9(o["close"]), market=o["market"], side=o["side"], n=r9(o["n"]),
                px=r9(o["px"]), limit=r9(o["limit"]), fee=r9(o["fee"]), result=r9(o["result"]), streak=r9(o["streak"]), marks=marks,
                exclude=bool(o["exclude"]), exclude_reason=o["exclude_reason"])


def _row_hash(o: dict) -> str:
    return hashlib.sha256(json.dumps(_scored_fields(o), sort_keys=True).encode()).hexdigest()[:16]


def _mark(o: dict, h: int) -> Optional[float]:
    """The markout at a horizon in dollars per contract, or None when the fill has no valid mark there."""
    if not o["marks_valid"] or h not in o["marks"]:
        return None
    return o["marks"][h][0] - o["px"]


def _c(x: Optional[float], nd: int = 3) -> Optional[float]:
    return None if x is None else round(x * 100, nd)


def _realised(fills: list[dict]) -> float:
    return round(sum(f["n"] * (f["result"] - f["px"]) - f["fee"] for f in fills if f["result"] is not None and f["fee"] is not None), 2)


def _counts_block(fills: list[dict]) -> dict:
    """What may be shown before the read: counts, contracts, clusters, means and dollars. No standard error, no t."""
    out = dict(filled_orders=len(fills), contracts=round(sum(f["n"] for f in fills), 6),
               clusters=len({f["close"] for f in fills}))
    for h in HORIZONS:
        cm = clustered_mean((f["close"], f["n"], _mark(f, h)) for f in fills)
        out[f"markout_{h}s_c"] = dict(mean=_c(cm["mean"]), marked_orders=sum(_mark(f, h) is not None for f in fills), clusters=cm["clusters"])
    out["settled_orders"] = sum(f["result"] is not None for f in fills)
    out["realised_usd"] = _realised(fills)
    return out


def _settle(fills: list[dict]) -> tuple[dict, dict]:
    per = [(f["close"], f["n"], f["result"] - f["px"] - f["fee"] / f["n"]) for f in fills if f["result"] is not None and f["fee"] is not None]
    return clustered_mean(per), clustered_mean((c, 1.0, v) for c, _, v in per)


def _decide(fills: list[dict], t_bar: float, floor_c: float) -> dict:
    """The registered decision on one set of filled orders, all settled. A fill with no 60-second mark is scored twice,
    at zero and at the worst markout among the marked fills, and the verdict is PASS only if both scorings pass."""
    marked = [_mark(f, 60) for f in fills if _mark(f, 60) is not None]
    unmarked = len(fills) - len(marked)
    by_contract, by_order = _settle(fills)
    floor_ok = all(s["mean"] is not None and s["mean"] * 100 >= floor_c - FLOOR_TOL_C for s in (by_contract, by_order))
    scorings = {}
    fills_in = {"marks_as_given": None} if not unmarked else {"unmarked_at_zero": 0.0, "unmarked_at_worst": (min(marked) if marked else None)}
    for name, fill_in in fills_in.items():
        if unmarked and fill_in is None:
            scorings[name] = dict(stat=clustered_mean([]), passes=False)
            continue
        cm = clustered_mean((f["close"], f["n"], _mark(f, 60) if _mark(f, 60) is not None else fill_in) for f in fills)
        ok = cm["mean"] is not None and cm["mean"] > 0 and cm["t"] is not None and cm["t"] >= t_bar
        scorings[name] = dict(stat=cm, passes=bool(ok))
    verdict = "PASS" if floor_ok and all(s["passes"] for s in scorings.values()) else "FAIL"
    return dict(verdict=verdict, scorings=scorings, unmarked=unmarked, by_contract=by_contract, by_order=by_order, floor_ok=floor_ok)


def _stat(cm: dict) -> dict:
    return dict(mean=_c(cm["mean"]), se=_c(cm["se"]), t=(None if cm["t"] is None else round(cm["t"], 2)), clusters=cm["clusters"])


def _frame_check(fills: list[dict]) -> tuple[list[str], list[str]]:
    """(suspect, silent). In the frame of the side bought a winner's mid rises and a loser's falls; in the other side's
    frame it is the reverse. `suspect` names the sides whose 300-second mids of eventual winners are not above those of
    eventual losers. `silent` names the groups where the check had too few marked winners or losers to speak although
    the frame there is the file's own claim: all fills together, and each side that holds 2 * FRAME_MIN_N fills or more.
    A frame that cannot be checked gives no verdict."""
    suspect, silent = [], []
    for side in ("yes", "no", "both"):
        group = [f for f in fills if side == "both" or f["side"] == side]
        sub = [f for f in group if f["marks_valid"] and 300 in f["marks"] and f["result"] is not None]
        win = [f["marks"][300][0] for f in sub if f["result"] == 1.0]
        lose = [f["marks"][300][0] for f in sub if f["result"] == 0.0]
        if len(win) >= FRAME_MIN_N and len(lose) >= FRAME_MIN_N:
            if sum(win) / len(win) <= sum(lose) / len(lose):
                suspect.append(side)
        elif any(f["frame_claim"] for f in group) and (side == "both" or len(group) >= 2 * FRAME_MIN_N):
            silent.append(side)
    return suspect, silent


def _first_block(fills: list[dict], d: dict, ended: list[dict]) -> dict:
    b = _counts_block(fills)
    b["markout_60s_c"] = dict(b["markout_60s_c"], **{k: dict(_stat(s["stat"]), passes=s["passes"]) for k, s in d["scorings"].items()})
    if "marks_as_given" in d["scorings"]:
        b["markout_60s_c"].update(_stat(d["scorings"]["marks_as_given"]["stat"]))
    b["unmarked_60s"] = d["unmarked"]
    b["marks_stood_in_60s"] = sum(1 for f in fills if _mark(f, 60) is not None and f["marks"][60][2])
    b["fill_times_from_the_venue"] = sum(1 for f in fills if f["venue_time"])
    b["settle_profit_c"] = dict(per_contract=_stat(d["by_contract"]), per_order=_stat(d["by_order"]), floor_ok=d["floor_ok"])
    b["by_streak"] = {}
    for name, pick in (("3", lambda s: s == 3), ("4", lambda s: s == 4), ("5+", lambda s: s >= 5)):
        sub = [f for f in fills if f["streak"] is not None and pick(f["streak"])]
        if sub:
            sc, so = _settle(sub)
            b["by_streak"][name] = dict(_counts_block(sub), settle_profit_c=dict(per_contract=_c(sc["mean"]), per_order=_c(so["mean"])))
    # Fill share: the scored fills over themselves plus the accepted orders that ended unfilled and were placed at or
    # before the last scored fill's time. An order placed before that instant and filled after it is in neither count,
    # so a row that arrives later cannot move the share. The win rates are of the same two groups.
    cut = max(f["fill_t"] for f in fills)
    missed = [o for o in ended if not o["fill_claim"] and o["order_t"] is not None and o["order_t"] <= cut]
    den = len(fills) + len(missed)
    b["fill_share"] = dict(filled=len(fills), ended_orders=den, share=round(len(fills) / den, 4))
    wf = [o["result"] for o in fills if o["result"] is not None]
    wu = [o["result"] for o in missed if o["result"] is not None]
    b["win_rate"] = dict(filled=(round(sum(wf) / len(wf), 4) if wf else None), filled_n=len(wf),
                         unfilled=(round(sum(wu) / len(wu), 4) if wu else None), unfilled_n=len(wu),
                         note="descriptive: no price adjustment and no error; not part of the verdict")
    return b


# ---------------------------------------------------------------------------------------------------- the read

def _tally(d: dict, key: str, n: int = 1) -> None:
    d[key] = d.get(key, 0) + n


def read(rows: list[dict], min_fills: int = MIN_FILLS, t_bar: float = T_BAR, settle_floor_c: float = SETTLE_FLOOR_C,
         arm: str = REGISTERED_ARM, frozen: Optional[dict] = None) -> dict:
    unplaced: dict = {}
    other: dict = {}
    paper = 0
    by_id: dict = {}
    loose = []
    for r in rows:
        p = _parse(r, arm)
        if p["kind"] == "unplaced":
            _tally(unplaced, p["reason"])
        elif p["kind"] == "paper":
            paper += 1
        elif p["kind"] == "other_arm":
            _tally(other, p["arm"])
        elif p["id"] is not None:
            by_id.setdefault(p["id"], []).append(p)
        else:
            loose.append(p)
    orders = [_merge(v) for v in by_id.values()]
    # Rows with no venue id are never merged into one order. A rejected order has none; repeats of it collapse on the
    # bot's own id when it has one.
    seen_cid = set()
    rejected = 0
    for p in loose:
        if p["status"] == "rejected" and not p["fill_claim"]:
            if p["client_id"] is None or p["client_id"] not in seen_cid:
                rejected += 1
            seen_cid.add(p["client_id"])
        else:
            _tally(unplaced, "no_order_id")
    rejected += sum(1 for o in orders if o["status"] == "rejected" and not o["fill_claim"])
    orders = [o for o in orders if not (o["status"] == "rejected" and not o["fill_claim"])]

    excluded = [o for o in orders if o["exclude"]]
    kept = [o for o in orders if not o["exclude"]]
    blocks: dict = dict(unplaced)                     # reason -> count; any entry means no verdict
    filled, unfilled, bad_fills = [], [], {}
    for o in kept:
        if not o["fill_claim"]:
            unfilled.append(o)
            continue
        why = _check_fill(o)
        o["why"] = why
        if why:
            for w in why:
                _tally(bad_fills, w)
        filled.append(o)
    orderable = [o for o in filled if not ({"fill_time_unreadable", "window_close_unreadable", "market_unreadable", "no_order_id",
                                            "rows_conflict", "fill_size_unreadable", "fill_price_unreadable"} & set(o["why"]))]
    unorderable = len(filled) - len(orderable)
    orderable.sort(key=_sort_key)
    # the registration allows one open position per market: two unflagged filled orders on one market block the read
    per_market: dict = {}
    for o in orderable:
        _tally(per_market, o["market"])
    second = sum(n - 1 for n in per_market.values() if n > 1)
    resting = [o for o in unfilled if o["status"] == "resting"]
    ended = [o for o in kept if o["status"] in ("filled", "done", "cancelled", "expired") or (o["fill_claim"] and o["status"] != "resting")]
    for o in unfilled:
        if o["status"] not in ("resting", "done", "cancelled", "expired"):
            _tally(blocks, "status_unreadable")
        elif o["order_t"] is None:
            _tally(blocks, "order_time_unreadable")
        elif o["bad"]:
            _tally(blocks, "unfilled_row_unreadable")

    def money(fs):
        return [f for f in fs if f.get("n") and f.get("px") is not None and f["n"] > 0]

    ex_filled = [o for o in excluded if o["fill_claim"]]
    by_reason: dict = {}
    for o in excluded:
        _tally(by_reason, o["exclude_reason"])
    out = dict(
        theory=arm, registered=dict(min_fills=min_fills, t_bar=t_bar, settle_floor_c=settle_floor_c),
        rows=len(rows),
        orders=dict(accepted=len(kept), filled=len(filled), ended=len(ended), resting=len(resting), rejected=rejected),
        not_orders=dict(paper_rows=paper, other_arm_rows=other, unplaced_rows=unplaced),
        excluded=dict(orders=len(excluded), filled_orders=len(ex_filled), by_reason=by_reason,
                      contracts=round(sum(o["n"] for o in money(ex_filled)), 6), realised_usd=_realised(money(ex_filled))),
        unreadable_fills=bad_fills,
        realised_usd=_realised(money(filled)),
        realised_usd_with_excluded=round(_realised(money(filled)) + _realised(money(ex_filled)), 2),
    )
    scorable = [o for o in orderable if o["n"] and o["px"] is not None]

    if frozen is not None:
        return _read_frozen(out, frozen, {o["id"]: o for o in orders if o["id"]}, scorable, ended, min_fills, t_bar, settle_floor_c, arm)

    if len(filled) < min_fills:
        out["all"] = _counts_block(scorable)
        out["by_streak"] = {}
        for name, pick in (("3", lambda s: s == 3), ("4", lambda s: s == 4), ("5+", lambda s: s >= 5)):
            sub = [f for f in scorable if f["streak"] is not None and pick(f["streak"])]
            if sub:
                out["by_streak"][name] = _counts_block(sub)
        out.update(stage="interim", verdict=None, blocks=_blocks(blocks, bad_fills, second),
                   note=f"{len(filled)} of {min_fills} filled orders: counts and means only, no verdict and no test statistic before "
                        f"the registered count. Parking the rule before {min_fills} leaves it without a verdict; changing a parameter "
                        "before the read is a new registered arm.")
        return out

    out["stage"] = "final"
    # A filled order that cannot be read blocks wherever it sorts: its place among the first is not known until it can.
    if unorderable:
        _tally(blocks, "filled_orders_that_cannot_be_ordered", unorderable)
    for o in filled:
        for w in o["why"]:
            _tally(blocks, w)
    first = orderable[:min_fills]
    if second:
        _tally(blocks, "second_position_unflagged", second)
    unsettled = sum(1 for o in first if o["result"] is None)
    if unsettled:
        _tally(blocks, "unsettled", unsettled)
    out["after_the_read"] = dict(filled_orders=len(filled) - len(first), note="descriptive counts only; nothing after the read is scored")
    if blocks or len(first) < min_fills:
        out.update(verdict=None, blocks=blocks,
                   note=f"no verdict: the first {min_fills} filled orders cannot all be placed and scored yet. Each reason under "
                        "`blocks` is a row to correct, to flag with a listed reason, or to wait for.")
        return out
    suspect, silent = _frame_check(first)
    if suspect:
        out.update(verdict=None, blocks={"marks_agree_with_other_frame": len(suspect)}, frame_suspect=suspect,
                   note="no verdict: on these sides the 300-second mids of winners are not above those of losers, which is what "
                        "marks or results in the other side's frame look like.")
        return out
    if silent:
        out.update(verdict=None, blocks={"frame_cannot_be_checked": len(silent)}, frame_unchecked=silent,
                   note=f"no verdict: the frame of the mids or results is the file's own claim and cannot be checked. The check "
                        f"needs {FRAME_MIN_N} winners and {FRAME_MIN_N} losers with a valid 300-second mark, over all fills and on "
                        f"each side with {2 * FRAME_MIN_N} fills or more. Rows that carry yes_bid and no_bid at each mark and the "
                        "market's own result claim no frame.")
        return out
    d = _decide(first, t_bar, settle_floor_c)
    out["first"] = _first_block(first, d, ended)
    out["verdict"] = d["verdict"]
    out["blocks"] = {}
    out["frozen"] = _freeze(first, d["verdict"], arm, min_fills)
    out["note"] = (f"taken on the first {min_fills} filled orders by (fill time, window close, market, order id). This is the read "
                   "only if no list has been recorded for this theory before: record `frozen` on the ledger and pass it with "
                   "--frozen on every later run, which scores those ids only.")
    if d["unmarked"]:
        out["note"] += (f" {d['unmarked']} of them have no 60-second mark and were scored twice, at zero and at the worst marked "
                        "markout; PASS needs both scorings to pass.")
    return out


def _blocks(blocks: dict, bad_fills: dict, second: int) -> dict:
    b = dict(blocks)
    for k, v in bad_fills.items():
        _tally(b, k, v)
    if second:
        _tally(b, "second_position_unflagged", second)
    return b


def _frozen_hash(theory, min_fills, verdict, ids, hashes) -> str:
    """One hash over everything the recorded read says: the theory, the count, the verdict, the ids and each row hash."""
    return hashlib.sha256(json.dumps([theory, min_fills, verdict, ids, hashes]).encode()).hexdigest()


def _freeze(first: list[dict], verdict: str, arm: str, min_fills: int) -> dict:
    ids, hashes = [o["id"] for o in first], [_row_hash(o) for o in first]
    return dict(theory=arm, min_fills=min_fills, verdict=verdict, order_ids=ids, row_hashes=hashes,
                hash=_frozen_hash(arm, min_fills, verdict, ids, hashes))


def _read_frozen(out: dict, frozen, by_id: dict, scorable: list[dict], ended: list[dict], min_fills: int, t_bar: float,
                 floor_c: float, arm: str) -> dict:
    """Score a recorded list of order ids and nothing else. The list is accepted only when its hash covers its own
    theory, count, verdict, ids and row hashes, and at least one of its rows is still as it was hashed. The recorded
    verdict then stands; rows that have changed since, ids that have gone, orders since flagged as excluded and filled
    orders that would now sort ahead of the last recorded one are reported. The ledger row is the record: this check
    catches an edited or hand-made list, not one rebuilt with this module."""
    fz = frozen.get("frozen", frozen) if isinstance(frozen, dict) else None
    fz = fz if isinstance(fz, dict) else {}
    ids, hashes, recorded = fz.get("order_ids"), fz.get("row_hashes"), fz.get("verdict")
    out["stage"] = "final"
    if (not isinstance(ids, list) or not isinstance(hashes, list) or len(ids) != len(hashes) or len(ids) != min_fills
            or not all(isinstance(x, str) for x in ids + hashes) or len(set(ids)) != len(ids)
            or recorded not in ("PASS", "FAIL") or fz.get("theory") != arm or fz.get("min_fills") != min_fills
            or fz.get("hash") != _frozen_hash(arm, min_fills, recorded, ids, hashes)):
        out.update(verdict=None, blocks={"frozen_list_unreadable": 1},
                   note="no verdict: the frozen list is not one this scorer wrote for this theory (theory, count, verdict, ids "
                        "and row hashes under one hash).")
        return out
    missing = [i for i in ids if i not in by_id]
    have = [by_id[i] for i in ids if i in by_id]
    changed = [o["id"] for o, h in zip((by_id.get(i) for i in ids), hashes) if o is not None and _row_hash(o) != h]
    now_excluded = [o["id"] for o in have if o["exclude"]]
    inside = set(ids)
    last = max((_sort_key(o) for o in have if o["fill_t"] is not None and o["close"] is not None and o["market"]), default=None)
    late = [o["id"] for o in scorable if o["id"] not in inside and last is not None and _sort_key(o) < last]
    out.update(verdict=recorded, recorded=dict(verdict=recorded, hash=fz.get("hash")), changed_rows=changed, missing_ids=missing,
               now_excluded=now_excluded, late_rows=late, blocks={})
    if len(changed) + len(missing) >= len(ids):
        out.update(verdict=None, rescored_verdict=None, blocks={"frozen_list_matches_no_row": 1},
                   note="no verdict: not one row of the frozen list is in this file as it was hashed, so the list is not a "
                        "record of a read of these rows.")
        return out
    rescored = None
    usable = [o for o in have if not o["exclude"] and not _check_fill(o) and o["result"] is not None]
    if not missing and len(usable) == len(ids):
        d = _decide(usable, t_bar, floor_c)
        rescored = d["verdict"]
        out["first"] = _first_block(usable, d, ended)
    out["rescored_verdict"] = rescored
    if not changed and not missing and rescored != recorded:
        out.update(verdict=None, blocks={"frozen_list_inconsistent": 1},
                   note="no verdict: the rows are unchanged and do not give the verdict the list records, so the list was altered.")
    elif changed or missing:
        out["note"] = (f"the recorded read stands as {recorded}. Since it was taken {len(changed)} of its rows changed and "
                       f"{len(missing)} are gone; the same ids scored as they are now give {rescored}. A correction does not make "
                       "a second read.")
        if now_excluded:
            out["note"] += f" {len(now_excluded)} of them are now flagged as excluded and are not rescored."
    else:
        out["note"] = f"the recorded read is reproduced from unchanged rows: {recorded}."
    if late:
        out["note"] += f" {len(late)} filled orders would now sort ahead of the last recorded one; they are not scored."
    return out


def main(argv: Optional[list] = None) -> int:
    a = list(sys.argv[1:] if argv is None else argv)
    frozen = None
    if "--frozen" in a:
        i = a.index("--frozen")
        if i + 1 >= len(a):
            print(__doc__)
            return 2
        try:
            frozen = json.loads(Path(a[i + 1]).read_text(encoding="utf-8-sig"))
        except ValueError:
            frozen = {}                                # read() answers frozen_list_unreadable
        del a[i:i + 2]
    if len(a) != 1:
        print(__doc__)
        return 2
    print(json.dumps(read(load(a[0]), frozen=frozen), indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
