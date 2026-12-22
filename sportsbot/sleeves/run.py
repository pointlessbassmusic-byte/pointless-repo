"""Build, preflight and report a sleeve by name (the CLI's back end)."""
from __future__ import annotations

import os
from typing import Optional

from sportsbot.sleeves import SLEEVES
from sportsbot.sleeves.base import Guard, SleeveStore, load_sleeve_config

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
    store = SleeveStore(cfg.get("db") or f"data/sleeve_{name}.sqlite")
    if name == "crypto15":
        from sportsbot.sleeves.crypto15 import Crypto15Sleeve, KalshiCryptoVenue
        return Crypto15Sleeve(cfg, store, venue or KalshiCryptoVenue())
    from sportsbot.sleeves.tennis import PMUSTennisVenue, TennisSleeve
    return TennisSleeve(cfg, store, venue or PMUSTennisVenue())


def report(name: str, config_path: Optional[str] = None, mode: Optional[str] = None) -> dict:
    _check_name(name)
    cfg = load_sleeve_config(config_path or default_config(name))
    store = SleeveStore(cfg.get("db") or f"data/sleeve_{name}.sqlite")
    guard = Guard(name, store, str(cfg.get("mode", "paper")), float(cfg.get("stop_usd", 0)))
    mode = mode or ("live" if store.orders("live") or guard.mode == "live" else "paper")
    if name == "crypto15":
        from sportsbot.sleeves.crypto15 import report as rep
    else:
        from sportsbot.sleeves.tennis import report as rep
    out = rep(store, mode, guard.stop_usd, cfg) if name == "tennis" else rep(store, mode, guard.stop_usd)
    out.update(sleeve=name, armed=guard.armed, armed_reason=guard.armed_reason,
               blocked=guard.blocked(), db=store.path)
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
        add(PASS, "config.rule", f"stake ${sleeve.stake:.2f}, permanent stop ${sleeve.guard.stop_usd:.2f}")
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
    if name == "crypto15":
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
        if name == "crypto15":
            import time
            from sportsbot.sleeves.crypto15 import WINDOW_S, streak, ticker_for
            w = int(time.time() // WINDOW_S) * WINDOW_S
            for ser in sleeve.series:
                st = _patient(v.settled, ser)
                n, d = streak(st, w)
                if d is None:
                    n, d = streak(st, w - WINDOW_S)
                mk = _patient(v.market, ticker_for(ser, w + WINDOW_S))    # proves the ticker naming still holds
                ft = _patient(v.fee_type, ser)
                ok = bool(st) and mk is not None and mk["open_ts"] == w
                add(PASS if ok else FAIL, f"venue.{ser}",
                    f"{len(st)} settled windows read, streak {n} x {d}, open market {mk['ticker'] if mk else 'NOT FOUND'}")
                add(PASS if ft == "quadratic" else WARN, f"fees.{ser}",
                    f"fee_type {ft}" + ("" if ft == "quadratic" else ": resting fills are charged on this series"))
        else:
            ser = v.series()
            add(PASS if ser else FAIL, "venue.tennis", f"{len(ser)} tennis series: {', '.join(sorted(ser))}")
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
