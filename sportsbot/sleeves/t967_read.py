"""The one registered read of T-967, the live Bitcoin/Ethereum/Solana streak test.

`fill_read.py` is an exact copy of Mandel's scorer (its hash is pinned by a
test) and gives the verdict, under the ledger's amendments 3 and 3a. This file
builds its input from the sleeve's own database and Kalshi's own record of the
fills (the time, the size and the fee charged are the venue's, never ours), and
adds amendment 4: a pass also needs the markout with every fill counted once
to be above zero at t >= 2, and fills of a multiplied size are shown apart.

It is read ONCE. The first verdict is written to a file with the 150 orders it
used, and every later run scores those same orders.

Reads only: no order, nothing written to the live test's database. The printed
answer holds totals only, no order ids: the server's reports are public.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from typing import Any, Callable, Optional

from sportsbot.sleeves import fill_read as fr

ARM = "t967"
DEFAULT_OUT = "data/t967_read.json"
PRIVATE = ("order_ids", "row_hashes", "changed_rows", "missing_ids", "now_excluded", "late_rows")


def _ts(text: Any) -> Optional[float]:
    return fr._epoch(text)


def venue_fills(signed: Callable[..., dict], min_ts: float, sleep: Callable[[float], None] = time.sleep,
                pages: int = 80) -> dict[str, dict]:
    """{order id: {"t", "size", "fee"}} from Kalshi's own fills since `min_ts`.
    A row that cannot be read raises: a guess here would be a guessed verdict."""
    out: dict[str, dict] = {}
    params: dict[str, Any] = {"min_ts": int(min_ts), "limit": 1000}
    seen: set[str] = set()
    for _ in range(pages):
        d = signed("GET", "/portfolio/fills", params)
        for r in d.get("fills") or []:
            fid = str(r.get("fill_id") or r.get("trade_id") or "")
            if not fid or not r.get("order_id"):
                raise RuntimeError("a fill without an id")
            if fid in seen:
                continue
            seen.add(fid)
            t, size, fee = _ts(r.get("created_time")), float(r["count_fp"]), float(r["fee_cost"])
            if t is None:
                raise RuntimeError("a fill without a time")
            o = out.setdefault(str(r["order_id"]), {"t": t, "size": 0.0, "fee": 0.0})
            o.update(t=min(t, o["t"]), size=round(o["size"] + size, 6), fee=round(o["fee"] + fee, 6))
        if not d.get("cursor"):
            return out
        params["cursor"] = d["cursor"]
        sleep(0.4)                                         # the live test shares this read budget
    raise RuntimeError("fills: too many pages")


def _db(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def orders(conn: sqlite3.Connection) -> list[dict]:
    rows = [{**dict(r), "raw": json.loads(r["raw"] or "{}")} for r in conn.execute(
        "SELECT * FROM orders WHERE mode = 'live' AND purpose = 'entry' ORDER BY ts, client_id")]
    from sportsbot.sleeves.crypto15 import _arm
    return [r for r in rows if _arm(r) == ARM]


def _final(raw: dict, how: Any) -> Optional[str]:
    if raw.get("final") in ("yes", "no"):
        return raw["final"]
    return how.split()[-1] if isinstance(how, str) and how in ("settled yes", "settled no") else None


def scorer_rows(conn: sqlite3.Connection, mine: list[dict], fills: dict[str, dict]) -> list[dict]:
    """The scorer's input, one row an order, prices as the venue quotes them."""
    result = {}
    for p in conn.execute("SELECT market, how, raw FROM positions WHERE mode = 'live'"):
        r = _final(json.loads(p["raw"] or "{}"), p["how"])
        if r:
            result[p["market"]] = r
    out = []
    for o in mine:
        raw = o["raw"]
        row = {"order_id": o["order_id"], "client_id": o["client_id"], "mode": "live", "arm": fr.REGISTERED_ARM,
               "status": o["status"], "market": o["market"], "side": o["side"], "window_close": raw.get("window_close"),
               "order_time": o["ts"], "limit_price": o["price"], "streak": raw.get("streak"),
               "market_result": result.get(o["market"])}
        if float(o["filled"] or 0) > 0:
            v = fills.get(str(o["order_id"]))
            row.update(fill_size=o["filled"], fill_price=o["fill_price"])
            if v is not None:                              # without it the scorer blocks: no fill time, no fee
                if abs(v["size"] - float(o["filled"])) > 1e-6:
                    row["fill_size"] = "the venue's size differs"      # unreadable on purpose: it blocks the verdict
                row.update(venue_fill_time=v["t"], fee_usd=v["fee"])
                marks = []
                for b in conn.execute("SELECT ts, data FROM log WHERE kind = 'book' AND market = ? AND ts BETWEEN ? AND ? "
                                      "ORDER BY ts", (o["market"], v["t"], v["t"] + 310)):
                    rel, d = b["ts"] - v["t"], json.loads(b["data"] or "{}")
                    if any(abs(rel - h) <= fr.MARK_SPAN_S for h in fr.HORIZONS):
                        marks.append({"t_rel": round(rel, 3), "yes_bid": d.get("yes_bid"), "no_bid": d.get("no_bid")})
                row["marks"] = marks
        out.append(row)
    return out


def base_sizes(conn: sqlite3.Connection) -> list[tuple[float, float]]:
    """[(from when, the base stake)] of every live start: a bet that cost more than its base was multiplied."""
    out = []
    for r in conn.execute("SELECT ts, data FROM log WHERE kind = 'start' ORDER BY id"):
        d = json.loads(r["data"] or "{}")
        if d.get("mode") == "live" and d.get("stake"):
            out.append((float(r["ts"]), float(d["stake"])))
    return out


def amendment_4(rows: list[dict], ids: list[str], stakes: list[tuple[float, float]]) -> dict:
    """Every fill counted once, over the same 150 orders, and the multiplied ones apart."""
    by_id = {o["id"]: o for o in (fr._parse(r, fr.REGISTERED_ARM) for r in rows) if o.get("id")}
    fills = [by_id[i] for i in ids if i in by_id]
    known = [m for o in fills if (m := fr._mark(o, 60)) is not None]
    stats, ok = {}, bool(known) and len(fills) == len(ids)
    fill_ins = {"marks_as_given": None} if len(known) == len(fills) else {"unmarked_at_zero": 0.0, "unmarked_at_worst": min(known, default=None)}
    for name, x in fill_ins.items():                       # a missing mark is treated as amendment 3 treats it
        s = fr.clustered_mean((o["close"], 1.0, m if (m := fr._mark(o, 60)) is not None else x) for o in fills)
        stats[name] = fr._stat(s)
        ok = ok and s["mean"] is not None and s["mean"] > 0 and s["t"] is not None and s["t"] >= fr.T_BAR

    def multiplied(o: dict) -> bool:
        base = next((b for t, b in reversed(stakes) if t <= o["order_t"]), None)
        size = next(float(r.get("order_size") or 0) for r in rows if str(r["order_id"]) == o["id"])
        return base is not None and size * o["limit"] > base * 1.05
    groups = {}
    for name, sub in (("normal_size", [o for o in fills if not multiplied(o)]), ("multiplied_size", [o for o in fills if multiplied(o)])):
        s = fr.clustered_mean((o["close"], 1.0, m) for o in sub if (m := fr._mark(o, 60)) is not None)
        groups[name] = {"fills": len(sub), "markout_60s_per_fill_c": fr._stat(s)}
    return {"markout_60s_per_fill_c": stats, "passes": bool(ok), **groups}


def _public(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: (len(x) if k in PRIVATE and isinstance(x, list) else _public(x)) for k, x in v.items()}
    return [_public(x) for x in v] if isinstance(v, list) else v


def take(db: str, signed: Optional[Callable[..., dict]], out: str = DEFAULT_OUT, sleep: Callable[[float], None] = time.sleep,
         now: Callable[[], float] = time.time) -> dict:
    """The read, or why there is none yet. Before 150 filled orders: the count
    and nothing else. After the first verdict: the recorded one."""
    if os.path.exists(out):
        with open(out) as fh:
            return {**json.load(fh)["public"], "recorded": "read once; this is the recorded answer"}
    conn = _db(db)
    try:
        mine = orders(conn)
        n = sum(1 for o in mine if float(o["filled"] or 0) > 0)
        if n < fr.MIN_FILLS:
            return {"verdict": None, "filled_orders": n, "needed": fr.MIN_FILLS}
        if signed is None:
            return {"verdict": None, "filled_orders": n, "why": "no Kalshi key here: the venue's fill times and fees are needed"}
        fills = venue_fills(signed, float(mine[0]["ts"]) - 60, sleep)
        rows = scorer_rows(conn, mine, fills)
        got = fr.read(rows)
        if got.get("verdict") not in ("PASS", "FAIL"):
            return _public(got)
        ids = got["frozen"]["order_ids"]
        for r, o in zip(rows, mine):
            r["order_size"] = o["size"]
        a4 = amendment_4(rows, ids, base_sizes(conn))
    finally:
        conn.close()
    final = "PASS" if got["verdict"] == "PASS" and a4["passes"] else "FAIL"
    public = {"verdict": final, "read_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now())),
              "scorer_verdict": got["verdict"], "amendment_4": a4, **{k: v for k, v in _public(got).items() if k != "verdict"}}
    tmp = f"{out}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)     # holds order ids: for the server's own user only
    with os.fdopen(fd, "w") as fh:
        json.dump({"public": public, "frozen": got["frozen"], "rows": rows}, fh)
    os.replace(tmp, out)
    return public
