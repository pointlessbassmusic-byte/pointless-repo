"""Build, preflight and report a sleeve by name (the CLI's back end)."""
from __future__ import annotations

import os
import time
from typing import Optional

from sportsbot.sleeves import KALSHI15, SLEEVES
from sportsbot.sleeves.base import Guard, SleeveStore, iso, load_sleeve_config

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"
SHARED_BOOKS = ("sportsbot.sqlite", "maker_test.sqlite", "pilot.sqlite", "pilot_pmus.sqlite", "prematch.sqlite")


def default_config(name: str) -> str:
    return f"config/sleeve_{name}.yaml"


def _check_name(name: str) -> None:
    if name not in SLEEVES:
        raise ValueError(f"unknown sleeve {name!r} (one of: {', '.join(SLEEVES)})")


def build(name: str, config_path: Optional[str] = None, venue=None):
    _check_name(name)
    cfg = load_sleeve_config(config_path or default_config(name))
    store = SleeveStore(cfg.get("db") or f"data/sleeve_{name}.sqlite").fresh_start(cfg)
    if name in KALSHI15:
        from sportsbot.sleeves.crypto15 import Crypto15Sleeve, KalshiCryptoVenue
        return Crypto15Sleeve(cfg, store, venue or KalshiCryptoVenue())
    if name == "pmus15":
        from sportsbot.sleeves.coins_us import CoinsUSSleeve, PMUSCoinVenue
        return CoinsUSSleeve(cfg, store, venue or PMUSCoinVenue())
    if name == "tabletennis":
        from sportsbot.sleeves.tabletennis import PMUSTableTennisVenue, TableTennisSleeve
        return TableTennisSleeve(cfg, store, venue or PMUSTableTennisVenue())
    from sportsbot.sleeves.tennis import PMUSTennisVenue, TennisSleeve
    return TennisSleeve(cfg, store, venue or PMUSTennisVenue())


def report(name: str, config_path: Optional[str] = None, mode: Optional[str] = None) -> dict:
    _check_name(name)
    cfg = load_sleeve_config(config_path or default_config(name))
    store = SleeveStore(cfg.get("db") or f"data/sleeve_{name}.sqlite").fresh_start(cfg)
    guard = Guard(name, store, str(cfg.get("mode", "paper")), float(cfg.get("stop_usd", 50.0)))
    mode = mode or ("live" if store.orders("live") or guard.mode == "live" or _started_live(store) else "paper")
    if name in KALSHI15:
        from sportsbot.sleeves.crypto15 import report as rep
    elif name == "pmus15":
        from sportsbot.sleeves.coins_us import report as rep
    elif name == "tabletennis":
        from sportsbot.sleeves.tabletennis import report as rep
    else:
        from sportsbot.sleeves.tennis import report as rep
    out = rep(store, mode, guard.stop_usd, cfg) if name not in (*KALSHI15, "pmus15") else rep(store, mode, guard.stop_usd)
    start = next(iter(reversed(store.logs("start"))), None)
    out.update(sleeve=name, last_start=(f"{start['data'].get('mode')} at {iso(start['ts'])}: "
                                        f"{start['data'].get('reason')}") if start else "never started",
               stopped=guard.stopped(), counted_from=iso(store.count_from) if store.count_from else "the first bet",
               counted_pnl=round(store.realised_pnl(mode), 4),       # what the loss limits read; realised_pnl is everything
               blocked=guard.peek(), db=store.path)        # this reader is never armed itself, so it does not say so
    return out


def ask_to_sell(name: str, match: Optional[str] = None, config_path: Optional[str] = None) -> tuple[list[dict], Optional[str]]:
    """The operator's own sale: (open bets, the market now asked for). The
    running sleeve does the selling, on its next tick with a live two-sided
    book; this only leaves the request. `match` is any part of the market's
    name, and must fit exactly one open bet."""
    if name != "tennis":
        raise ValueError("only the tennis sleeve holds bets that can be sold by hand")
    cfg = load_sleeve_config(config_path or default_config(name))
    store = SleeveStore(cfg.get("db") or f"data/sleeve_{name}.sqlite").fresh_start(cfg)
    mode = "live" if store.orders("live") or _started_live(store) else "paper"
    held = store.positions(mode, open_only=True)
    if not match:
        return held, None
    hits = sorted({p["market"] for p in held if match.lower() in p["market"].lower()})
    if len(hits) != 1:
        raise ValueError(f"{match!r} fits {len(hits)} open bets; it must fit exactly one")
    store.set_kv(f"sell:{mode}:{hits[0]}", {"at": iso(time.time())})
    store.log("sell_asked", market=hits[0], mode=mode)
    return held, hits[0]


def _started_live(store: SleeveStore) -> bool:
    """Did the sleeve's latest start come up armed? A status read runs
    without the unit's environment, so its own guard always says paper; an
    armed sleeve that has not ordered yet must still report its live book."""
    starts = store.logs("start")
    return bool(starts) and starts[-1]["data"].get("mode") == "live"


# what a venue answer may show in a status page: quantities, prices, states and reasons, never an account
_SHOW = {"executions", "type", "lastShares", "lastPx", "orderRejectReason", "text", "state", "status", "quantity",
         "cumQuantity", "leavesQuantity", "avgPx", "price", "value", "commissionNotionalTotalCollected", "intent",
         "tif", "response", "venue", "venue_avg_px", "fee_source", "ms", "error", "reject_reason", "order",
         "fill_count_fp", "remaining_count_fp", "initial_count_fp", "taker_fees_dollars", "maker_fees_dollars",
         "yes_price_dollars", "no_price_dollars", "side", "action", "expiration_time", "signal", "bid", "ask", "f",
         "score", "shares", "streak", "direction", "why", "detail", "stake", "n", "mean", "lo", "pnl", "err",
         "mode", "reason", "fair", "mid0", "serve", "sa", "sna", "sb", "snb", "ba", "bb", "filled", "fee", "late_s", "side_mid", "what", "series", "on_venue", "not_traded",
         "ticker", "title", "category", "waited_s", "s_into_window", "placed_ms", "queue_ahead", "src", "age_s",
         "live", "watched", "missing", "lg", "slug", "arm", "reads_refused", "signed_reads", "window_open", "public",
         "agree", "trusted", "depth", "price2", "rule", "moved", "away", "mid"}


def _show(v):
    """Whitelisted keys only; plain values before nested ones, and only the
    last two rows of a list (an order's final execution carries its fill)."""
    if isinstance(v, dict):
        kept = {k: _show(x) for k, x in v.items() if k in _SHOW}
        return dict(sorted(kept.items(), key=lambda kv: isinstance(kv[1], (dict, list))))
    if isinstance(v, list):
        return [_show(x) for x in v[-2:]]
    return v


def detail(name: str, config_path: Optional[str] = None, mode: Optional[str] = None, n: int = 20) -> list[str]:
    """The newest `n` orders with what the venue answered, the open
    positions, and the newest guard / sizing / error log rows. For reading a
    first live order without a shell on the box. Offline."""
    import json

    from sportsbot.sleeves.base import iso

    _check_name(name)
    cfg = load_sleeve_config(config_path or default_config(name))
    store = SleeveStore(cfg.get("db") or f"data/sleeve_{name}.sqlite").fresh_start(cfg)
    mode = mode or ("live" if store.orders("live") or _started_live(store) else "paper")
    out = [f"-- last {n} {mode} orders (newest last)"]
    for o in store.orders(mode)[-n:]:
        out.append(f"{iso(o['ts'])} {o['status']:<9} {o['purpose']:<6} {o['market']} {o['side']} "
                   f"px {o['price']} size {o['size']} filled {o['filled']} fill_px {o['fill_price']} fee {o['fee']}")
        out.append("    " + json.dumps(_show(o.get("raw") or {}), default=str)[:1500])
    out.append(f"-- open {mode} positions")
    for p in store.positions(mode, open_only=True):
        out.append(f"{iso(p['opened'])} {p['market']} {p['side']} size {p['size']} px {p['price']} cost {p['cost']}")
    out.append("-- newest log rows")
    for kind in ("start", "mismatch", "mismatch_cleared", "exit", "manual", "manual_app", "sell_asked", "switch", "wide_reopened", "error", "skip", "ladder", "series", "coverage", "refused", "quotes", "miss", "score",
                 "unknown", "resolved", "unconfirmed", "found", "exit_blocked", "exit_reduced", "left_live", "key_refused", "cash_low", "by_hand",
                 "jump",
                 "wide_stopped", "lean_stopped"):
        for r in store.logs(kind)[-5:]:
            out.append(f"{iso(r['ts'])} {kind} {r.get('market') or ''} "
                       + json.dumps(_show(r["data"]), default=str)[:400])
    return out


def preflight(name: str, config_path: Optional[str] = None, offline: bool = False) -> list[tuple[str, str, str]]:
    """(level, check, detail) rows. FAIL means do not switch it on. Never
    prints a secret."""
    _check_name(name)
    rows: list[tuple[str, str, str]] = []

    def add(level: str, check: str, detail: str) -> None:
        rows.append((level, check, detail))

    path = config_path or default_config(name)
    try:
        cfg = load_sleeve_config(path)
    except Exception as exc:                               # noqa: BLE001
        return [(FAIL, "config.read", f"{path}: {exc}")]
    add(PASS, "config.read", path)
    live_cfg = str(cfg.get("mode", "paper")) == "live"
    db = str(cfg.get("db") or f"data/sleeve_{name}.sqlite")
    if os.path.basename(db) in SHARED_BOOKS or "sleeve" not in os.path.basename(db):
        add(FAIL, "book.own_file", f"{db} is not this sleeve's own database")
    else:
        add(PASS, "book.own_file", db)
    try:
        sleeve = build(name, path)
        add(PASS, "config.rule", f"stake ${sleeve.stake:.2f}, permanent stop ${sleeve.guard.stop_usd:.2f}"
            + (f", at most ${u:.0f} in one window" if (u := getattr(sleeve, "window_usd", None)) else ""))
    except Exception as exc:                               # noqa: BLE001
        add(FAIL, "config.rule", str(exc))
        return rows
    g = sleeve.guard
    add(PASS if g.armed else WARN, "live_gate",
        g.armed_reason if g.armed else f"paper ({g.armed_reason}); deploy/golive_sleeve.sh {name} arms it")
    if g.stopped():
        add(FAIL, "permanent_stop", f"latched: {g.stopped()}")
    else:
        add(PASS, "permanent_stop", f"not latched; realised live PnL ${sleeve.store.realised_pnl('live'):+.2f}")
    add(WARN if os.path.exists(g.halt_file()) else PASS, "kill_switch",
        f"{g.halt_file()} " + ("EXISTS: no new orders until removed" if os.path.exists(g.halt_file()) else "clear"))

    missing = FAIL if live_cfg else WARN
    if name in KALSHI15:
        key_ok = bool(os.environ.get("KALSHI_API_KEY_ID")) and \
            os.path.isfile(os.environ.get("KALSHI_PRIVATE_KEY_PATH") or "")
        add(PASS if key_ok else missing, "keys.kalshi",
            "key id and private key file present" if key_ok else "KALSHI_API_KEY_ID / KALSHI_PRIVATE_KEY_PATH not set: run deploy/keys_kalshi.sh")
        env = (os.environ.get("KALSHI_ENV") or "demo").lower()
        add(PASS if env == "prod" else missing, "keys.kalshi_env",
            f"KALSHI_ENV={env}" + ("" if env == "prod" else " (orders would go to the demo exchange)"))
    else:
        key_ok = bool(os.environ.get("POLYMARKET_US_KEY_ID")) and bool(os.environ.get("POLYMARKET_US_SECRET_KEY"))
        add(PASS if key_ok else missing, "keys.polymarket_us",
            "key id and secret present" if key_ok else "POLYMARKET_US_KEY_ID / POLYMARKET_US_SECRET_KEY not set: run deploy/keys.sh")
    if offline:
        return rows

    v = sleeve.venue
    try:
        if name in KALSHI15:
            import time
            from sportsbot.sleeves.crypto15 import WINDOW_S, NotUpDown
            w = int(time.time() // WINDOW_S) * WINDOW_S
            running, none, wrong, index = [], [], [], {}
            for ser in sleeve.series:                      # one read each: the open window, found by its event
                try:
                    mk = _patient(v.window, ser, w + WINDOW_S)
                except NotUpDown as exc:
                    wrong.append(f"{ser} ({exc})")
                    continue
                (running if mk is not None and mk["open_ts"] == w else none).append(ser)
                if mk is not None and mk.get("index") is not None:
                    index[ser] = mk["index"]
            if key_ok:
                cash = _patient(v.cash_by_index)
                for idx in sorted(set(index.values())):
                    need = sum(sleeve._full_stake(s) for s, i in index.items() if i == idx)
                    have = cash.get(idx, 0.0)
                    add(PASS if have >= need else WARN, f"venue.cash_index_{idx}",
                        f"${have:.2f} on index {idx}; a full window can need ${need:.2f}" + ("" if have >= need else
                        ": orders will be refused. Move cash at kalshi.com/account/exchange-indexes"))
            if wrong:
                add(FAIL, "venue.contract", "not a 15-minute Up/Down series, take it off the list: " + "; ".join(wrong))
            add(PASS if running else FAIL, "venue.markets",
                f"{len(running)} of {len(sleeve.series)} listed series have a market open now"
                + (f"; none (a closed session, or not run by Kalshi) for {', '.join(none)}" if none else ""))
            on_venue = {x["ticker"]: x for x in _patient(v.fifteen_minute_series)}
            charged = [f"{t} ({(on_venue.get(t) or {}).get('fee_type')})" for t in running
                       if (on_venue.get(t) or {}).get("fee_type") != "quadratic"]
            add(WARN if charged else PASS, "fees",
                ("resting fills are charged, or the fee type is unknown, on: " + ", ".join(charged)) if charged
                else f"no maker fee on any of the {len(running)} running series (fee_type quadratic)")
            others = sorted(t for t in on_venue if t not in sleeve.series)
            add(PASS, "venue.coverage", f"Kalshi lists {len(on_venue)} 15-minute series; not on this test's list: "
                + (", ".join(others) or "none"))
        elif name == "pmus15":
            _coins_us_rows(sleeve, add, key_ok, missing)
        else:
            import time
            ms = v.matches(time.time())
            live = [m for m in ms if m["live"] and not m["ended"]]
            add(PASS, f"venue.{name}", f"{len(ms)} unfinished matches listed, {len(live)} in play "
                f"({', '.join(sorted({m['lg'] for m in live})) or 'none'})")
            if key_ok and ms:
                from sportsbot.exchanges.polymarket_us_quotes import probe
                p = probe(v.client.key_id, v.client.secret_key, [m["slug"] for m in (live or ms)[:5]])
                add(PASS if p.get("books") else WARN, "venue.live_prices",
                    f"live book received for {len(p['books'])} of {min(5, len(live or ms))} matches" if p.get("books")
                    else f"no live book ({p.get('last_error') or p.get('why') or 'nothing arrived in 8 s'}); "
                         + ("no entries until there is one" if name == "tabletennis"
                            else "the 30 s old public price is used until there is one"))
    except Exception as exc:                               # noqa: BLE001
        add(FAIL, "venue.read", repr(exc)[:200])
    if key_ok:
        try:
            bal = float(v.balance())
            need = sleeve.stake * 3
            level = PASS if bal >= g.stop_usd else WARN if bal >= need else FAIL
            add(level, "venue.balance", f"${bal:.2f} available; the sleeve can lose up to ${g.stop_usd:.2f}")
        except Exception as exc:                           # noqa: BLE001
            add(FAIL, "venue.balance", repr(exc)[:200])
    return rows


def _coins_us_rows(sleeve, add, key_ok: bool, missing: str) -> None:
    """The live book of every coin, the price values the runs are read from, and today's sizes."""
    from sportsbot.sleeves.crypto15 import WINDOW_S
    v = sleeve.venue
    end, books, held = time.time() + 20.0, [], []
    while time.time() < end and not (len(held) == len(sleeve.series) and (books or not key_ok) and time.time() > end - 12):
        now = time.time()
        w = int(now // WINDOW_S) * WINDOW_S
        if key_ok:
            v.tick(sleeve.series, now)
            books = [s for s in sleeve.series if v.window(s, w + WINDOW_S)["status"] == "active"]
        elif v.gw.ready():
            v._started = True                              # no key: the prices only, no connection
            v.tick(sleeve.series, now)
        held = [s for s in sleeve.series if (v.window(s, w)["result"])]
        time.sleep(0.5)
    v.stream.stop()
    add(PASS if len(held) == len(sleeve.series) else FAIL, "venue.results",
        f"the last window's result read for {len(held)} of {len(sleeve.series)} coins")
    add(PASS if len(books) == len(sleeve.series) else WARN if books else missing, "venue.live_prices",
        f"live book received for {len(books)} of {len(sleeve.series)} coins"
        + ("" if books else f" ({v.stream.last_error or 'nothing arrived'})"))
    try:
        n = len(sleeve.kalshi.positions())
        add(PASS, "sizes", f"half of the Kalshi bot's, from its {n} bets (and any minimum)")
    except Exception as exc:                               # noqa: BLE001
        add(WARN, "sizes", f"the Kalshi bot's book is unread, base sizes are used: {exc!r}"[:200])
    names = {"t967": "streak", "wide15": "streak", "breakaway": "no streak"}
    from sportsbot.sleeves.crypto15 import arm_of
    for s in sleeve.series:
        arm = arm_of(s)
        a = sleeve.bet_usd(s, arm, sleeve.stake if arm == "t967" else sleeve._wide_size(0.0, s))
        b = sleeve.bet_usd(s, "breakaway", sleeve.break_size()[0])
        add(PASS, f"size.{s[2:-3]}", f"{names[arm]} ${a:.2f}, no streak ${b:.2f}"
            + (f", no 20c gap ${sleeve.lean_usd:.2f}" if s in sleeve.lean_series else ""))


def _patient(fn, *args, tries: int = 5):
    """A preflight read is not time-critical: wait out a rate limit."""
    import time

    import httpx
    for i in range(tries):
        try:
            return fn(*args)
        except httpx.HTTPStatusError as exc:
            if i == tries - 1 or exc.response is None or exc.response.status_code != 429:
                raise
            time.sleep(2.0 * (i + 1))


def worst(rows: list[tuple[str, str, str]]) -> str:
    levels = {r[0] for r in rows}
    return FAIL if FAIL in levels else WARN if WARN in levels else PASS
