"""What every sleeve shares: its own sqlite book and its guards.

Guards, all fail closed:

* live gate: `bot/livegate.live_armed` (mode: live in the config, and
  SPORTSBOT_LIVE=1, and the commit pin only `deploy/golive_sleeve.sh` sets).
  Not armed means paper: every decision is recorded, no order is sent.
* halt file: `KILL_SWITCH` beside the sleeve's database (data/KILL_SWITCH,
  the same file that halts the main loop). Not latched.
* permanent stop: realised loss on the live book at or past `stop_usd`
  latches `stopped` in the book. Nothing in the code clears it; only the
  operator's dated `count_from` in the tracked config starts a new count.
* budget: realised loss + money in open orders and positions + the next
  order's cost may not exceed `stop_usd`, so the stop cannot be overshot.
* venue mismatch: a position the venue shows that the book does not (or the
  reverse) blocks new entries until they agree.

A sleeve never raises its size: the stake is a config constant, validated
into the registered range at start.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import time
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Optional

import yaml

log = logging.getLogger(__name__)

HALT_FILE_NAME = "KILL_SWITCH"
STOP_KEY = "stopped"

SCHEMA = """
CREATE TABLE IF NOT EXISTS orders (
    client_id TEXT PRIMARY KEY,
    ts REAL NOT NULL,
    mode TEXT NOT NULL,
    market TEXT NOT NULL,
    grp TEXT,
    side TEXT NOT NULL,
    purpose TEXT NOT NULL,
    price REAL NOT NULL,
    size REAL NOT NULL,
    filled REAL NOT NULL DEFAULT 0,
    fill_price REAL,
    fee REAL NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    order_id TEXT,
    raw TEXT
);
CREATE TABLE IF NOT EXISTS positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mode TEXT NOT NULL,
    market TEXT NOT NULL,
    grp TEXT,
    side TEXT NOT NULL,
    size REAL NOT NULL,
    price REAL NOT NULL,
    cost REAL NOT NULL,
    opened REAL NOT NULL,
    closed REAL,
    proceeds REAL,
    pnl REAL,
    how TEXT,
    raw TEXT
);
CREATE TABLE IF NOT EXISTS log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    kind TEXT NOT NULL,
    market TEXT,
    data TEXT
);
CREATE INDEX IF NOT EXISTS log_kind ON log (kind, ts);
CREATE INDEX IF NOT EXISTS log_market ON log (market, kind);
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
"""


def load_sleeve_config(path: str) -> dict:
    with open(path) as fh:
        cfg = yaml.safe_load(fh) or {}
    if not isinstance(cfg, dict):
        raise ValueError(f"{path}: not a mapping")
    return cfg


def iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class SleeveStore:
    def __init__(self, path: str) -> None:
        self.path = path
        self.count_from: Optional[float] = None      # see `fresh_start`
        if path != ":memory:":
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        self.conn = sqlite3.connect(path, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self._commit()

    # ---------------------------------------------------------------- kv
    _held = 0

    def _commit(self) -> None:
        if not self._held:
            self.conn.commit()

    @contextmanager
    def atomic(self):
        """Everything written inside is kept together or not at all: a crash
        between an order row and its position must not lose the position."""
        self._held += 1
        try:
            yield
        except BaseException:
            self._held -= 1
            if not self._held:
                self.conn.rollback()
            raise
        self._held -= 1
        self._commit()

    def get_kv(self, key: str, default: Any = None) -> Any:
        row = self.conn.execute("SELECT v FROM kv WHERE k = ?", (key,)).fetchone()
        return default if row is None else json.loads(row["v"])

    def set_kv(self, key: str, value: Any) -> None:
        self.conn.execute("INSERT INTO kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v",
                          (key, json.dumps(value)))
        self._commit()

    # --------------------------------------------------------------- log
    def log(self, kind: str, market: Optional[str] = None, ts: Optional[float] = None, **data: Any) -> None:
        self.conn.execute("INSERT INTO log (ts, kind, market, data) VALUES (?, ?, ?, ?)",
                          (time.time() if ts is None else ts, kind, market, json.dumps(data, default=str)))
        self._commit()

    def logs(self, kind: str, market: Optional[str] = None) -> list[dict]:
        sql, args = "SELECT * FROM log WHERE kind = ?", [kind]
        if market is not None:
            sql += " AND market = ?"
            args.append(market)
        out = []
        for r in self.conn.execute(sql + " ORDER BY id", args):
            d = dict(r)
            d["data"] = json.loads(d["data"] or "{}")
            out.append(d)
        return out

    def traded(self, mode: str) -> set[str]:
        """Every market this book has ever sent an order in. The row is
        written before the order goes out, so a venue position anywhere else
        cannot be this book's: it is the operator's own bet."""
        return {r["market"] for r in self.conn.execute("SELECT DISTINCT market FROM orders WHERE mode = ?", (mode,))}

    # ------------------------------------------------------------ orders
    def put_order(self, **o: Any) -> None:
        o = dict(o)
        o["raw"] = json.dumps(o.get("raw") or {}, default=str)
        cols = ("client_id", "ts", "mode", "market", "grp", "side", "purpose", "price", "size",
                "filled", "fill_price", "fee", "status", "order_id", "raw")
        o.setdefault("grp", None)
        o.setdefault("filled", 0.0)
        o.setdefault("fill_price", None)
        o.setdefault("fee", 0.0)
        o.setdefault("order_id", None)
        self.conn.execute(
            f"INSERT INTO orders ({','.join(cols)}) VALUES ({','.join('?' * len(cols))}) "
            "ON CONFLICT(client_id) DO UPDATE SET filled=excluded.filled, fill_price=excluded.fill_price, "
            "fee=excluded.fee, status=excluded.status, order_id=excluded.order_id, raw=excluded.raw",
            tuple(o[c] for c in cols))
        self._commit()

    def orders(self, mode: Optional[str] = None, status: Optional[str] = None) -> list[dict]:
        sql, args = "SELECT * FROM orders WHERE 1=1", []
        if mode:
            sql += " AND mode = ?"
            args.append(mode)
        if status:
            sql += " AND status = ?"
            args.append(status)
        out = []
        for r in self.conn.execute(sql + " ORDER BY ts, client_id", args):
            d = dict(r)
            d["raw"] = json.loads(d["raw"] or "{}")
            out.append(d)
        return out

    # --------------------------------------------------------- positions
    def open_position(self, mode: str, market: str, side: str, size: float, price: float, cost: float,
                      opened: float, grp: Optional[str] = None, raw: Optional[dict] = None) -> int:
        cur = self.conn.execute(
            "INSERT INTO positions (mode, market, grp, side, size, price, cost, opened, raw) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (mode, market, grp, side, size, price, cost, opened, json.dumps(raw or {}, default=str)))
        self._commit()
        return int(cur.lastrowid)

    def update_position(self, pos_id: int, **fields: Any) -> None:
        if "raw" in fields:
            fields["raw"] = json.dumps(fields["raw"] or {}, default=str)
        sets = ", ".join(f"{k} = ?" for k in fields)
        self.conn.execute(f"UPDATE positions SET {sets} WHERE id = ?", (*fields.values(), pos_id))
        self._commit()

    def positions(self, mode: Optional[str] = None, open_only: bool = False) -> list[dict]:
        sql, args = "SELECT * FROM positions WHERE 1=1", []
        if mode:
            sql += " AND mode = ?"
            args.append(mode)
        if open_only:
            sql += " AND closed IS NULL"
        out = []
        for r in self.conn.execute(sql + " ORDER BY id", args):
            d = dict(r)
            d["raw"] = json.loads(d["raw"] or "{}")
            out.append(d)
        return out

    def fresh_start(self, cfg: dict) -> "SleeveStore":
        """`count_from` in the sleeve's config (bot/fresh.py): the operator's
        restart. The loss limits read only positions opened since; every row
        stays, and the evidence keeps reading all of it."""
        from sportsbot.bot.fresh import count_from
        d = count_from(cfg.get("count_from"))
        self.count_from = d.timestamp() if d else None
        return self

    def counts(self, pos: dict) -> bool:
        """Does this position's result count against the loss limits?"""
        return self.count_from is None or float(pos["opened"]) >= self.count_from

    def realised_pnl(self, mode: str, ever: bool = False) -> float:
        """What the loss limits read: since the fresh start, or `ever`."""
        row = self.conn.execute(
            "SELECT COALESCE(SUM(pnl), 0) AS p FROM positions WHERE mode = ? AND closed IS NOT NULL AND opened >= ?",
            (mode, 0.0 if ever or self.count_from is None else self.count_from)).fetchone()
        return float(row["p"])

    def open_cost(self, mode: str) -> float:
        row = self.conn.execute(
            "SELECT COALESCE(SUM(cost), 0) AS c FROM positions WHERE mode = ? AND closed IS NULL",
            (mode,)).fetchone()
        return float(row["c"])

    def resting_cost(self, mode: str) -> float:
        row = self.conn.execute(
            "SELECT COALESCE(SUM((size - filled) * price), 0) AS c FROM orders "
            "WHERE mode = ? AND status IN ('resting', 'unknown') AND purpose IN ('entry', 'explore', 'switch')",
            (mode,)).fetchone()
        return float(row["c"])


def _alert(kind: str, text: str) -> None:
    """Discord line through the main bot's webhook, when one is set."""
    try:
        from sportsbot.bot import alerts
        alerts.notify(kind, text, dedupe_seconds=6 * 3600)
    except Exception:                                  # noqa: BLE001 — an alert never stops a sleeve
        log.exception("alert failed")


KEY_PAUSE_S = 900


@dataclass
class Guard:
    """The sleeve's gates. `mode` is what the process may do right now:
    "live" only when all three live gates hold, otherwise "paper"."""
    name: str
    store: SleeveStore
    config_mode: str
    stop_usd: float

    def __post_init__(self) -> None:
        from sportsbot.bot.livegate import live_armed
        self.armed, self.armed_reason = live_armed(self.config_mode)
        self.mode = "live" if self.armed else "paper"
        self.key_refused_at = 0.0
        self.mismatch: Optional[str] = self.store.get_kv("mismatch")    # a restart does not clear it

    def halt_file(self) -> str:
        base = os.path.dirname(self.store.path) if self.store.path != ":memory:" else "data"
        return os.path.join(base or "data", HALT_FILE_NAME)

    def stopped(self) -> Optional[dict]:
        """The latched stop, unless it latched before the fresh start."""
        s = self.store.get_kv(STOP_KEY)
        if s and self.store.count_from is not None:
            from sportsbot.bot.fresh import before, parse_time
            if before(s.get("at") if isinstance(s, dict) else None, parse_time(iso(self.store.count_from))):
                return None
        return s

    def check_stop(self) -> Optional[dict]:
        """Latch the permanent stop once the live book has lost `stop_usd`.
        Only ever sets it; a restart is the operator's dated `count_from`."""
        s = self.stopped()
        if s:
            return s
        loss = -self.store.realised_pnl("live")
        if loss >= self.stop_usd - 1e-9:
            s = {"at": iso(time.time()), "realised_loss": round(loss, 4), "stop_usd": self.stop_usd}
            self.store.set_kv(STOP_KEY, s)
            self.store.log("stop", **s)
            log.critical("%s: PERMANENT STOP: realised loss $%.2f >= $%.2f", self.name, loss, self.stop_usd)
            _alert("halt", f"sleeve {self.name}: PERMANENT STOP, realised loss ${loss:.2f}")
            return s
        return None

    def peek(self) -> Optional[str]:
        """`blocked` for a reader (the status page): writes nothing."""
        if os.path.exists(self.halt_file()):
            return f"manual halt: {self.halt_file()} exists"
        if self.stopped():
            return f"permanent stop: {self.stopped()}"
        return f"venue mismatch: {self.mismatch}" if self.mismatch else None

    def blocked(self) -> Optional[str]:
        """Why no NEW risk may be taken right now, or None. Exits, cancels
        and settlement bookkeeping are never blocked."""
        try:
            if os.path.exists(self.halt_file()):
                return f"manual halt: {self.halt_file()} exists"
            if self.check_stop():
                return f"permanent stop: {self.stopped()}"
            if time.time() - self.key_refused_at < KEY_PAUSE_S:
                return "the venue refused the key (401/403) within the last 15 min"
            if self.mismatch:
                return f"venue mismatch: {self.mismatch}"
        except Exception as exc:                       # noqa: BLE001 — fail closed
            return f"guard error: {exc!r}"
        return None

    def note_answer(self, raw: Optional[dict]) -> None:
        """After an order: a 401/403 means the venue refuses this key (or
        this account), and every further order would be refused too. New
        entries pause `KEY_PAUSE_S`, and the operator is told."""
        code = (raw or {}).get("http_status")
        if code not in (401, 403):
            return
        self.key_refused_at = time.time()
        text = f"sleeve {self.name}: the venue refused an order with HTTP {code}; new orders pause {KEY_PAUSE_S // 60} min"
        self.store.log("key_refused", detail=text)
        log.error(text)
        _alert("halt", text)

    def set_mismatch(self, found: Optional[str]) -> None:
        if found and not self.mismatch:
            log.error("%s: VENUE MISMATCH, new entries blocked: %s", self.name, found)
            self.store.log("mismatch", detail=found)
            _alert("halt", f"sleeve {self.name}: venue and book disagree, entries blocked: {found}"[:400])
        elif not found and self.mismatch:
            self.store.log("mismatch_cleared")
        if found != self.mismatch:
            self.store.set_kv("mismatch", found)
        self.mismatch = found

    def warn_left_live(self) -> None:
        """At a start that is not armed: say so when the live book still has
        open positions or orders, which this process will only settle."""
        n = len(self.store.positions("live", open_only=True))
        m = len(self.store.orders("live", status="resting")) + len(self.store.orders("live", status="unknown"))
        if self.mode == "live" or not (n or m):
            return
        text = (f"sleeve {self.name} started NOT LIVE ({self.armed_reason}) with {n} open live position(s) and {m} "
                f"live order(s): no new orders; run deploy/golive_sleeve.sh {self.name} to arm it")
        self.store.log("left_live", detail=text)
        log.error(text)
        _alert("halt", text)

    def room(self, cost: float) -> bool:
        """May this book commit `cost` more dollars without being able to
        lose more than `stop_usd` in total?"""
        m = self.mode
        used = -min(0.0, self.store.realised_pnl(m)) + self.store.open_cost(m) + self.store.resting_cost(m)
        return used + cost <= self.stop_usd + 1e-9


def clustered_mean(values: list[tuple]) -> Optional[dict]:
    """Mean of (cluster, value[, weight]) rows with a standard error clustered
    on the first element (e.g. the window's close time): fills in one window
    are one observation. The weight (contracts) defaults to 1."""
    rows = [(v[0], float(v[1]), float(v[2]) if len(v) > 2 else 1.0) for v in values]
    wsum = sum(w for _, _, w in rows)
    if not rows or wsum <= 0:
        return None
    mean = sum(v * w for _, v, w in rows) / wsum
    sums: dict[Any, float] = {}
    for k, v, w in rows:
        sums[k] = sums.get(k, 0.0) + w * (v - mean)
    g = len(sums)
    se = None
    if g > 1:
        se = (g / (g - 1) * sum(x * x for x in sums.values())) ** 0.5 / wsum
    return {"n": len(rows), "weight": wsum, "clusters": g, "mean": mean, "se": se,
            "t": (mean / se) if se else None}
