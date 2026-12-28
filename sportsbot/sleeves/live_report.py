"""One page on everything that holds real money: the Kalshi coin bot, the Polymarket US coin bot, the sports maker.

`sportsbot live-report` reads the three books and the bet groups' own file (opened read-only, no network). It prints what each has
made, what is left before its stop, how fast its orders go in, and WARNINGS for what needs a person. With `--notify`
public prices sort new finished coin bets into groups first (`bet_groups.py`) and
the warnings go to the Discord webhook when the set of them changes. It changes no size and stops nothing: the bots do
that themselves, at every order. The box runs it every 15 minutes (`deploy/sportsbot-livecheck.timer`) and at every export.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from datetime import datetime, timezone
from typing import Any, Optional

from sportsbot.bot.fresh import before, parse_time
from sportsbot.bot.portfolio import worst_loss
from sportsbot.sleeves import bet_groups
from sportsbot.sleeves.base import HALT_FILE_NAME, SleeveStore, clustered_mean, iso
from sportsbot.sleeves.crypto15 import _arm, markout

COINS = (("Kalshi coins", "crypto15"), ("Polymarket coins", "pmus15"))
ARMS = {"t967": "streaks, BTC/ETH/SOL", "wide15": "streaks, other coins", "breakaway": "no streak", "lean": "no streak, no 20c gap"}
MAKER = "Polymarket sports"
QUIET_S = 45 * 60            # a coin bot judges every coin every 15 minutes; this long without one is a fault
SLOW_MS, SLOW_N = 3000, 5    # half of the newest orders taking this long to be answered
REFUSED_N = 5                # this many refused orders in a row
BLIND_N = 6                  # judged windows in an hour, none of which could be judged
NEAR = 0.8                   # of a loss limit used
DAY = 86400.0


def _ro(path: str) -> sqlite3.Connection:
    c = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=5)
    c.row_factory = sqlite3.Row
    return c


def _book(path: str, cfg: dict) -> SleeveStore:
    s = SleeveStore.__new__(SleeveStore)                   # no schema write: it is a running bot's book
    s.path, s.count_from, s.conn = path, None, _ro(path)
    return s.fresh_start(cfg)


def _kalshi_closed(now: float) -> bool:
    """Kalshi's weekly maintenance, Thursdays 3-5 AM Eastern (either clock), and the time to get going again."""
    d = datetime.fromtimestamp(now, timezone.utc)
    return d.weekday() == 3 and 7 <= d.hour < 11


def coin_book(label: str, name: str, cfg: dict, now: float, seen: Optional[dict] = None) -> tuple[dict, list[str]]:
    s = _book(cfg.get("db") or f"data/sleeve_{name}.sqlite", cfg)
    warn: list[str] = []
    try:
        start = next(iter(reversed(s.logs("start"))), None)
        live = bool(start) and start["data"].get("mode") == "live"
        pos = [p for p in s.positions("live") if s.counts(p)]
        done = [p for p in pos if p["closed"] is not None]
        orders = [o for o in s.orders("live") if o["purpose"] == "entry"]
        sent = [o for o in orders if o["status"] != "rejected"]
        stop, wide = float(cfg.get("stop_usd", 50.0)), float(cfg.get("wide_stop_usd", 0) or 0)
        pnl = sum(float(p["pnl"] or 0) for p in done)
        side = sum(float(p["pnl"] or 0) for p in done if _arm(p) != "t967")
        arms = {}
        for a, text in ARMS.items():
            d = [p for p in done if _arm(p) == a]
            m = clustered_mean([(p["raw"].get("window_close"), x) for p in d if (x := markout(s, p)) is not None])
            n = [o for o in sent if _arm(o) == a and (s.count_from is None or o["ts"] >= s.count_from)]
            arms[text] = {"orders": len(n), "filled": sum(float(o["filled"] or 0) > 0 for o in n),
                          "won": sum(float(p["pnl"] or 0) > 0 for p in d), "finished": len(d),
                          "pnl": round(sum(float(p["pnl"] or 0) for p in d), 2),
                          "paid_cents": round(100 * sum(float(p["price"]) for p in d) / len(d)) if d else None,
                          "after_60s_cents": round(100 * m["mean"], 2) if m else None}
        looked = s.conn.execute("SELECT MAX(ts) AS t FROM log WHERE kind = 'decision'").fetchone()["t"]
        ms = sorted(int(o["raw"]["placed_ms"]) for o in sent[-10:] if o["raw"].get("placed_ms") is not None)
        lost = sum(r["ts"] > now - DAY for r in s.logs("unconfirmed"))
        out = {"live": live, "since": iso(s.count_from) if s.count_from else "the first bet", "pnl": round(pnl, 2),
               "pnl_24h": round(sum(float(p["pnl"] or 0) for p in done if p["closed"] > now - DAY), 2),
               "stop_usd": stop, "left_before_stop": round(stop + min(pnl, 0.0), 2), "window_usd": cfg.get("window_usd"), "arms": arms,
               "orders_24h": sum(o["ts"] > now - DAY for o in sent),
               "filled_24h": sum(o["ts"] > now - DAY and float(o["filled"] or 0) > 0 for o in sent),
               "refused_24h": sum(o["ts"] > now - DAY and o["status"] == "rejected" for o in orders),
               "order_answer_ms": ms[len(ms) // 2] if ms else None, "answers_lost_24h": lost,
               "last_looked": iso(looked) if looked else "never", "own_check": s.get_kv("own_check:live")}
        rows = bet_groups.bets(s)
        out["groups"] = bet_groups.split(rows, seen or {})
        if name == "crypto15":                             # the other venue bets the same windows: one of them is judged
            out["judged"] = {k: bet_groups.judge(rows, seen or {}, k) for k in bet_groups.PAIRS}
        if not live:
            warn.append(f"{label}: NOT live ({(start or {}).get('data', {}).get('reason', 'never started')})")
        stopped = s.get_kv("stopped")
        if stopped and not (s.count_from and (t := parse_time(stopped.get("at"))) and t.timestamp() < s.count_from):
            warn.append(f"{label}: STOPPED for good at ${stopped.get('realised_loss')} lost")
        elif -pnl >= NEAR * stop:
            warn.append(f"{label}: down ${-pnl:.2f} of its ${stop:.0f} limit")
        was = s.get_kv("wide_stopped:live") if wide else None        # the bot's own reading of it (`_wide_room`)
        if was and float(was.get("stop_usd") or 20.0) >= wide and not (s.count_from and float(was.get("ts") or 0) < s.count_from):
            warn.append(f"{label}: everything but the BTC/ETH/SOL streaks is stopped")
        elif wide and -side >= NEAR * wide:
            warn.append(f"{label}: bets outside the BTC/ETH/SOL streaks are down ${-side:.2f} of their ${wide:.0f} limit")
        was = s.get_kv("lean_stopped:live") if cfg.get("lean_series") else None
        if was and float(was["stop_usd"]) >= float(cfg["lean_stop_usd"]) and not (s.count_from and float(was["ts"]) < s.count_from):
            warn.append(f"{label}: the Bitcoin and Solana bets without a 20c gap are stopped at ${was['realised_loss']} lost")
        if s.get_kv("mismatch"):
            warn.append(f"{label}: paused, the venue holds something this book does not know")
        if live and now - max(looked or 0, start["ts"]) > QUIET_S and not (name == "crypto15" and _kalshi_closed(now)):
            warn.append(f"{label}: has not looked at a window since {out['last_looked']}")
        if len(ms) >= SLOW_N and ms[len(ms) // 2] > SLOW_MS:
            warn.append(f"{label}: orders take {ms[len(ms) // 2] / 1000:.1f} s to be answered")
        last = orders[-REFUSED_N:]
        if len(last) == REFUSED_N and all(o["status"] == "rejected" for o in last):
            r = last[-1]["raw"].get("response") or {}
            why = r.get("reject_reason") or r.get("error") or "no reason given"
            warn.append(f"{label}: its last {REFUSED_N} orders were all refused ({str(why)[:90]})")
        if any(str(v).startswith("LOW") for v in (s.get_kv("cash_by_index") or {}).values()):
            warn.append(f"{label}: not enough cash on the account for a full window")
        if any(r["ts"] > now - 1800 for r in s.logs("key_refused")):
            warn.append(f"{label}: the venue refused the key, new orders are paused")
        acts = [json.loads(r["data"] or "{}") for r in
                s.conn.execute("SELECT data FROM log WHERE kind = 'decision' AND ts > ?", (now - 3600,))]
        acts = [str(a.get("action")) for a in acts if a.get("mode") == "live"]
        if len(acts) >= BLIND_N and all(a.endswith("in_time") or a == "blocked" for a in acts):
            warn.append(f"{label}: no coin could be judged for an hour ({', '.join(sorted(set(acts)))})")
        if any(o["raw"].get("unresolved") and o["status"] == "resting" for o in orders):
            warn.append(f"{label}: an order was never confirmed or found, check the app")
        feed = s.get_kv("feed") or {}
        if feed.get("results_wrong"):
            warn.append(f"{label}: {feed['results_wrong']} of {feed.get('results_checked')} published results differ from the index")
        if live and feed and not (feed.get("stream") or {}).get("connected"):
            warn.append(f"{label}: the live price connection is down")
        for a, r in (out["own_check"] or {}).items():
            if r.get("times", 1.0) < 1.0:
                warn.append(f"{label}: {ARMS.get(a, a)} cut to half size on their own results (${r['pnl']}, "
                            f"{r['after_60s_cents']}c after 60 s)")
        return out, warn
    finally:
        s.conn.close()


def maker_book(cfg: dict, now: float, base: str = ".") -> tuple[dict, list[str]]:
    path = (cfg.get("storage") or {}).get("sqlite_path") or cfg.get("sqlite_path") or "data/maker_test.sqlite"
    risk, warn = cfg.get("risk") or {}, []
    since = parse_time(risk.get("count_from")) if risk.get("count_from") else None
    c = _ro(path)
    try:
        rows = [dict(r) for r in c.execute("SELECT id, ts, sport, pnl, arm FROM bets WHERE mode = 'live' ORDER BY id")]
        rows = [r for r in rows if since is None or (t := parse_time(r["ts"])) is None or t >= since]
        done = [r for r in rows if r["pnl"] is not None]
        try:
            marks = {r["bet_id"]: float(r["markout"]) for r in c.execute(
                "SELECT bet_id, markout FROM fill_marks WHERE horizon_s = 60 AND markout IS NOT NULL")}
        except sqlite3.OperationalError:                   # no fill has been marked in this book yet
            marks = {}
        sports: dict[str, Any] = {}
        for sp in sorted({r["sport"] or "?" for r in rows}):
            d = [r for r in rows if (r["sport"] or "?") == sp]
            m = [marks[r["id"]] for r in d if r["id"] in marks]
            sports[sp] = {"filled": len(d), "finished": sum(r["pnl"] is not None for r in d),
                          "won": sum((r["pnl"] or 0) > 0 for r in d), "pnl": round(sum(r["pnl"] or 0 for r in d), 2),
                          "after_60s_cents": round(100 * sum(m) / len(m), 2) if m else None}
        eq = c.execute("SELECT ts, equity FROM equity_snapshots WHERE account = 'real' ORDER BY id DESC LIMIT 1").fetchone()
        last, bank = (eq["ts"], eq["equity"]) if eq else (None, None)
        sent = [str(r["status"]).lower() for r in c.execute("SELECT status FROM orders ORDER BY ts DESC LIMIT ?", (REFUSED_N,))]
        ks = c.execute("SELECT value FROM kv WHERE key = 'kill_switch_tripped'").fetchone()
        ks = json.loads(ks["value"]) if ks else None
        cy = c.execute("SELECT value FROM kv WHERE key = 'last_cycle:live'").fetchone()
        cy = json.loads(cy["value"]) if cy else {}
        last = max(filter(None, (last, cy.get("ts"))), default=None)
    finally:
        c.close()
    if isinstance(ks, dict) and before(ks.get("at"), since):
        ks = None                                          # tripped before the operator's fresh start: the bot runs
    # the bot's own limit (bot/risk.py): the fall from the best point, against the tighter of dollars and account share
    pnl, stop = sum(r["pnl"] for r in done), abs(float(risk.get("max_drawdown", 100.0)))
    if risk.get("max_drawdown_fraction") is not None and bank:
        stop = min(stop, abs(float(risk["max_drawdown_fraction"])) * float(bank))
    cum = peak = fall = 0.0
    for r in done:
        cum += r["pnl"]
        peak = max(peak, cum)
        fall = max(fall, peak - cum)
    out = {"since": iso(since.timestamp()) if since else "the first bet", "pnl": round(pnl, 2), "stop_usd": round(stop, 2),
           "worst_fall": round(fall, 2), "filled": len(rows), "finished": len(done), "sports": sports, "last_cycle": str(last or "never")[:19] + "Z"}
    if cy.get("blocked") and not ks:                       # the daily cap is an ordinary day's end: it lifts at 00:00 UTC
        warn.append(f"{MAKER}: placing no bets now ({cy['blocked']})")
    if ks:
        warn.append(f"{MAKER}: STOPPED by its loss limit ({ks.get('reason') if isinstance(ks, dict) else ks})")
    elif fall >= NEAR * stop:
        warn.append(f"{MAKER}: has fallen ${fall:.2f} from its best point, of the ${stop:.0f} that stops it")
    path = os.path.join(base, (cfg.get("allocation") or {}).get("path") or "")
    arms = (_cfg(path).get("arms") or {}) if os.path.isfile(path) else {}
    for arm, spec in arms.items():
        lim = float((spec or {}).get("loss_limit_usd") or 0)
        low = worst_loss([r for r in done if (r["arm"] or "") == arm])
        if lim and low >= lim - 1e-9:
            warn.append(f"{MAKER}: {arm.split('/maker')[0]} is stopped for good, it was down ${low:.2f} of its ${lim:.0f}")
        elif lim and low >= NEAR * lim:
            warn.append(f"{MAKER}: {arm.split('/maker')[0]} has been down ${low:.2f} of its ${lim:.0f} limit")
    if len(sent) == REFUSED_N and all(x.endswith("rejected") for x in sent):
        warn.append(f"{MAKER}: its last {REFUSED_N} orders were all refused")
    t = parse_time(last) if last else None
    if t is None or now - t.timestamp() > QUIET_S:
        warn.append(f"{MAKER}: no live cycle since {out['last_cycle']}")
    return out, warn


def _cfg(*paths: str) -> dict:
    import yaml
    for p in paths:
        if os.path.exists(p):
            with open(p) as fh:
                return yaml.safe_load(fh) or {}
    return {}


def label_bets(base: str = ".") -> None:
    """Sort the finished coin bets into groups (public prices, a file of its own). Trouble here never costs the report."""
    try:
        todo = []
        for _, name in COINS:
            cfg = _cfg(*(os.path.join(base, f"config/sleeve_{name}{x}.yaml") for x in (".local", "")))
            path = os.path.join(base, cfg.get("db") or f"data/sleeve_{name}.sqlite")
            if os.path.exists(path):
                s = _book(path, cfg)
                try:
                    todo += bet_groups.bets(s)
                finally:
                    s.conn.close()
        bet_groups.label(todo, os.path.join(base, bet_groups.DB))
    except Exception as exc:                               # noqa: BLE001
        print(f"bet groups not updated: {type(exc).__name__}: {str(exc)[:120]}")


def collect(base: str = ".", now: Optional[float] = None) -> dict:
    """Every book with its warnings. A book that cannot be read is a warning, never a blank."""
    now = time.time() if now is None else now
    books, warn = {}, []

    def add(label, fn):
        try:
            books[label], w = fn()
            warn.extend(w)
        except Exception as exc:                           # noqa: BLE001
            warn.append(f"{label}: its book could not be read ({type(exc).__name__}: {str(exc)[:80]})")

    def at(cfg: dict, key: str, default: str) -> dict:
        return {**cfg, key: os.path.join(base, cfg.get(key) or default)}

    try:
        seen = bet_groups.seen(os.path.join(base, bet_groups.DB))
    except (sqlite3.Error, ValueError):                    # only the two extra tables stay empty
        seen = {}
    for label, name in COINS:
        cfg = _cfg(*(os.path.join(base, f"config/sleeve_{name}{x}.yaml") for x in (".local", "")))
        add(label, lambda: coin_book(label, name, at(cfg, "db", f"data/sleeve_{name}.sqlite"), now, seen))
    cfg = _cfg(*(os.path.join(base, f"config/maker_test{x}.yaml") for x in (".local", "")))
    path = next((v["sqlite_path"] for v in cfg.values() if isinstance(v, dict) and v.get("sqlite_path")), None)
    add(MAKER, lambda: maker_book(at({**cfg, "sqlite_path": path, "storage": None}, "sqlite_path", "data/maker_test.sqlite"), now, base))
    if os.path.exists(os.path.join(base, "data", HALT_FILE_NAME)):
        warn.insert(0, "every bot is halted by hand: the file data/KILL_SWITCH exists")
    return {"at": iso(now), "books": books, "warnings": warn}


def _c(v: Optional[float]) -> str:
    return "      -" if v is None else f"{v:+6.2f}c"


def text(r: dict) -> str:
    out = [f"Live money report, {r['at']}", ""]
    out += [f"WARNING  {w}" for w in r["warnings"]] or ["No warnings."]
    total = sum(b["pnl"] for b in r["books"].values())
    out += ["", f"All together ${total:+.2f} since each one's own start date (finished bets)"]
    for label, b in r["books"].items():
        how = "lost" if "arms" in b else "below its best point"
        out += ["", f"{label}: ${b['pnl']:+.2f} since {b['since']}, stops at ${b['stop_usd']:.0f} {how}"]
        if "arms" in b:
            if b["window_usd"]:
                out[-1] += f", at most ${b['window_usd']:.0f} in one window"
            wait = "-" if b["order_answer_ms"] is None else f"{b['order_answer_ms'] / 1000:.1f} s"
            out.append(f"  last 24 h: ${b['pnl_24h']:+.2f}, {b['filled_24h']} of {b['orders_24h']} orders filled, "
                       f"answer in {wait}, {b['refused_24h']} refused, {b['answers_lost_24h']} answers lost; last looked {b['last_looked']}")
        else:
            out.append(f"  {b['finished']} of {b['filled']} bets finished; last cycle {b['last_cycle']}")
        for k, a in (b.get("arms") or b.get("sports")).items():
            fills = f"{a['filled']:4d} of {a['orders']:4d} filled" if "orders" in a else f"{a['filled']:4d} filled        "
            out.append(f"  {k:22s} {fills}  won {a['won']:3d} of {a['finished']:3d}  ${a['pnl']:+8.2f}  "
                       f"price after 60 s {_c(a['after_60s_cents'])}"
                       + (f"  paid {a['paid_cents']}c" if a.get("paid_cents") is not None else ""))
        if "groups" in b:
            out += _groups_text(b)
    return "\n".join(out)


def _groups_text(b: dict) -> list[str]:
    g, day = b["groups"], time.strftime("%b %d", time.gmtime(bet_groups.COUNT_FROM))
    one = lambda x: f"won {x['won']:3d} of {x['finished']:3d}  ${x['pnl']:+8.2f} {_c(x['cents_a_contract'])} a contract"      # noqa: E731
    out = [f"  Tracked groups (change no bet): since {day} | before, for information"]
    out += [f"  {n:32s} {one(g[n]['since'])} | {one(g[n]['before'])}" for pair in bet_groups.PAIRS.values() for n in pair]
    if g["unlabelled"]:
        out.append(f"  {g['unlabelled']} bets not sorted yet")
    for kind, r in (b.get("judged") or {}).items():
        a, z = bet_groups.PAIRS[kind]
        out.append(f"  {a} against {z}: " + (f"judged once at {r['needed']} bets in the smaller group, now {r['smaller_group']}" if r["state"] == "collecting" else
                   f"{'HOLDS UP' if r['holds'] else 'DOES NOT HOLD UP'}, {r['difference_c']:+.2f}c a contract, t {r['t']}"))
    return out


def notify(r: dict, state_path: str, send=None) -> str:
    """Send the warnings when they differ from the last ones sent; say what was done."""
    from sportsbot.bot import alerts
    if send is None and not alerts.webhook_url():
        return "Phone alerts: OFF (no Discord webhook on this machine)"
    send = send or (lambda t: alerts.notify("live", t, dedupe_seconds=0.0))
    try:
        with open(state_path) as fh:
            was = json.load(fh)
    except (OSError, ValueError):
        was = []
    # figures move every hour; the same trouble is not news again
    key = sorted("".join(ch for ch in w if not ch.isdigit()) for w in r["warnings"])
    if key == was:
        return "Phone alerts: on, nothing new to send"
    if send("; ".join(r["warnings"]) or "all clear: the last warnings are gone"):
        with open(state_path, "w") as fh:
            json.dump(key, fh)
        return "Phone alerts: on, sent"
    return "Phone alerts: on, but the message was refused"
