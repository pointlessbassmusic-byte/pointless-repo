"""`sportsbot doctor` — go-live preflight. One command that checks what
bites operators in production: config sanity, the paper/live double gate,
DB schema + migrations, ratings freshness, secret PRESENCE (values are
never read beyond truthiness, never printed), venue reachability, and
clock skew (RSA-signed orders need a true clock).

Every check returns PASS / WARN / FAIL with a one-line detail. FAIL means
"do not go live like this"; WARN is degraded-but-runnable. Pure reads —
the doctor never mutates anything except a KV round-trip probe it deletes.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime

PASS, WARN, FAIL = "PASS", "WARN", "FAIL"

GAMMA_PING = "https://gamma-api.polymarket.com/events?limit=1"
CLOB_PING = "https://clob.polymarket.com/ok"
PMUS_PING = "https://gateway.polymarket.us/v1/sports"
KALSHI_PING = {
    "prod": "https://api.elections.kalshi.com/trade-api/v2/exchange/status",
    "demo": "https://demo-api.kalshi.co/trade-api/v2/exchange/status",
}
RATINGS_STALE_DAYS = 7.0
CLOCK_WARN_S, CLOCK_FAIL_S = 10.0, 60.0
UPDATE_STALE_DAYS = 2.0


@dataclass
class Check:
    name: str
    level: str
    detail: str


def _ck(name: str, ok: bool, detail_ok: str, detail_bad: str,
        bad_level: str = FAIL) -> Check:
    return Check(name, PASS if ok else bad_level,
                 detail_ok if ok else detail_bad)


# ---------------------------------------------------------------- config

def check_mode(cfg: dict) -> list[Check]:
    out = []
    mode = cfg.get("mode", "paper")
    exchange = cfg.get("exchange", "polymarket")
    out.append(_ck("config.mode", mode in ("paper", "live"),
                   f"mode={mode}", f"unknown mode {mode!r}"))
    out.append(_ck("config.exchange",
                   exchange in ("polymarket", "kalshi", "polymarket_us", "paper"),
                   f"exchange={exchange}", f"unknown exchange {exchange!r}"))
    if mode == "live":
        from sportsbot.bot.livegate import live_armed
        gate = os.environ.get("SPORTSBOT_LIVE") == "1"
        out.append(Check("config.live_gate", PASS if gate else WARN,
                         "mode=live and SPORTSBOT_LIVE=1: LIVE TRADING armed"
                         if gate else
                         "mode=live but SPORTSBOT_LIVE!=1 — runner will "
                         "force paper (the double gate, working as designed)"))
        if gate:
            armed, why = live_armed(mode)
            pinned = bool(os.environ.get("SPORTSBOT_LIVE_COMMIT", "").strip())
            out.append(Check("live.commit_pin", PASS if (armed and pinned) else (WARN if armed else FAIL),
                             why if pinned or not armed else
                             why + " — deploy/golive.sh pins the approved commit"))
        out.extend(_check_live_book(cfg))
    else:
        out.append(Check("config.live_gate", PASS, "paper mode"))
    return out


SIM_DB = "data/sportsbot.sqlite"


def _check_live_book(cfg: dict) -> list[Check]:
    """A live config must trade its own ledger, sized to money that was
    actually deposited. Sharing the sim's file would let paper bets count
    toward the live book's exposure, drawdown and kill switch (and the
    reverse); a zero starting balance makes the equity curve, the allocator
    bankroll and the daily limits meaningless."""
    out = []
    path = cfg.get("storage", {}).get("sqlite_path", SIM_DB)
    out.append(_ck("live.own_db", os.path.normpath(path) != os.path.normpath(SIM_DB),
                   f"live book uses its own DB ({path})",
                   f"live config points at the sim DB {SIM_DB} — give it its own "
                   "storage.sqlite_path"))
    real = float((cfg.get("accounts", {}).get("real") or {}).get("starting_balance", 0.0) or 0.0)
    out.append(_ck("live.funded", real > 0.0,
                   f"accounts.real.starting_balance=${real:.2f}",
                   "accounts.real.starting_balance is 0 — set it to the deposit"))
    amount = float(cfg.get("bankroll", {}).get("amount", 0.0) or 0.0)
    out.append(_ck("live.bankroll_le_deposit", 0.0 < amount <= real or real == 0.0,
                   f"bankroll.amount=${amount:.2f} <= deposit",
                   f"bankroll.amount=${amount:.2f} exceeds the ${real:.2f} deposit — "
                   "the bot would size off money that is not there"))
    return out


def check_params(cfg: dict) -> list[Check]:
    try:
        return _check_params(cfg)
    except (TypeError, ValueError) as exc:
        # A null/non-numeric knob in the YAML is exactly what the doctor
        # exists to report — as a FAIL row, never a traceback.
        return [Check("params", FAIL, f"unparseable config value: {exc}")]


def _check_params(cfg: dict) -> list[Check]:
    out = []
    bank = cfg.get("bankroll", {})
    km = float(bank.get("kelly_multiplier", 0.25))
    out.append(_ck("params.kelly", 0.0 < km <= 1.0,
                   f"kelly_multiplier={km}", f"kelly_multiplier={km} outside (0,1]"))
    fm = float(bank.get("max_fraction_per_market", 0.05))
    fs = float(bank.get("max_fraction_per_sport", 0.20))
    ft = float(bank.get("max_total_exposure", 0.50))
    out.append(_ck("params.caps", 0 < fm <= fs <= ft <= 1.0,
                   f"market {fm:.0%} <= sport {fs:.0%} <= total {ft:.0%}",
                   f"cap ordering broken: {fm}/{fs}/{ft}"))
    pos = cfg.get("positions", {})
    ee = float(pos.get("exit_edge", -0.05))
    sf = float(pos.get("stop_fraction", 0.5))
    out.append(_ck("params.positions", ee < 0.0 and 0.0 < sf < 1.0,
                   f"exit_edge={ee} stop_fraction={sf}",
                   f"exit_edge must be <0 and stop_fraction in (0,1): "
                   f"{ee}/{sf}"))
    ad = cfg.get("adaptive", {})
    fl = float(ad.get("stake_floor", 0.25))
    sc = float(ad.get("stake_cut", 0.5))
    out.append(_ck("params.adaptive", 0.0 < fl <= 1.0 and 0.0 < sc <= 1.0,
                   f"stake_floor={fl} stake_cut={sc}",
                   f"adaptive knobs outside (0,1]: floor={fl} cut={sc}"))
    out.extend(_check_fee_floor(cfg))
    return out


def fee_floor(cfg: dict) -> float:
    """The most a taker pays per share on the configured venue (at p=0.5)
    plus the slippage buffer: the smallest edge bar under which a "winning"
    trade can still lose money. Polymarket sports 0.05 x 0.25; Kalshi
    0.07 x 0.25 at the full series multiplier."""
    venue = str(cfg.get("exchange", "polymarket")).lower()
    rate = {"kalshi": 0.07, "polymarket_us": 0.0695}.get(venue, 0.05)
    slip = float(cfg.get("execution", {}).get("slippage_buffer", 0.005))
    return rate * 0.25 + slip


def _check_fee_floor(cfg: dict) -> list[Check]:
    """Every edge bar must clear the fee at mid plus slippage, or the bar
    admits trades whose expected value is eaten by the venue before the
    outcome is known. A tuned exit threshold that sat under the round-trip
    fee once made every winning trade lose; this is the same mistake on
    the entry side, caught before it runs."""
    floor = fee_floor(cfg)
    bars = {"bankroll.min_edge": float(cfg.get("bankroll", {}).get("min_edge", 0.03))}
    for sport, sc in (cfg.get("sports", {}) or {}).items():
        if isinstance(sc, dict) and "min_edge_override" in sc:
            bars[f"sports.{sport}.min_edge_override"] = float(sc["min_edge_override"])
    out = []
    for name, bar in bars.items():
        out.append(_ck(f"params.fee_floor[{name}]", bar > floor,
                       f"{name}={bar:.4f} > fee+slippage floor {floor:.4f}",
                       f"{name}={bar:.4f} <= fee+slippage floor {floor:.4f}: "
                       f"a trade at the bar loses to the venue"))
    return out


# ---------------------------------------------------------------- storage

def check_storage(cfg: dict) -> list[Check]:
    from sportsbot.data.store import Store

    out = []
    path = cfg.get("storage", {}).get("sqlite_path", "data/sportsbot.sqlite")
    if not os.path.exists(path):
        # Opening would CREATE a fresh DB (and pass every check) — a wrong
        # cwd/path must not masquerade as a healthy install.
        return [Check("storage", WARN,
                      f"{path} does not exist — fresh install (bot has not "
                      "run here), or the doctor is running from the wrong "
                      "directory")]
    try:
        store = Store(path)
        cols = [r[1] for r in store.conn.execute("PRAGMA table_info(bets)")]
        out.append(_ck("storage.schema", "status" in cols,
                       f"{path}: bets schema current (status column present)",
                       f"{path}: bets.status missing — migration didn't run"))
        probe = "doctor:ping"
        store.set_kv(probe, "ok")
        ok = store.get_kv(probe) == "ok"
        with store._lock:
            store.conn.execute("DELETE FROM kv WHERE key=?", (probe,))
            store.conn.commit()
        out.append(_ck("storage.kv", ok, "KV read/write OK",
                       "KV round-trip failed"))
        ks = store.get_kv("kill_switch_tripped", False)
        out.append(Check("storage.kill_switch", WARN if ks else PASS,
                         f"TRIPPED: {ks} — reset-kill-switch after review"
                         if ks else "clear"))
    except Exception as exc:
        out.append(Check("storage", FAIL, f"{path}: {exc}"))
    return out


def check_ratings(cfg: dict) -> list[Check]:
    out = []
    ratings_dir = cfg.get("storage", {}).get("ratings_dir", "data/ratings")
    files = {"tennis": "tennis.json", "baseball": "baseball.json",
             "table_tennis": "tabletennis.json"}
    for sport, scfg in (cfg.get("sports", {}) or {}).items():
        if not (isinstance(scfg, dict) and scfg.get("enabled", True)):
            continue
        fname = files.get(sport)
        if fname is None:
            continue
        path = os.path.join(ratings_dir, fname)
        if not os.path.exists(path):
            out.append(Check(f"ratings.{sport}", WARN,
                             f"{path} missing — run `sportsbot fit {sport}` "
                             "(model starts cold: 0 markets scanned)"))
            continue
        age_d = (time.time() - os.path.getmtime(path)) / 86400.0
        stale = age_d > RATINGS_STALE_DAYS
        out.append(Check(f"ratings.{sport}", WARN if stale else PASS,
                         f"{path}: {age_d:.1f}d old"
                         + (" — stale, refresh via cron" if stale else "")))
    return out


def check_update(cfg: dict, now: float | None = None) -> list[Check]:
    """The server's unattended update (deploy/update.sh writes
    data/update_status.json on every run). A failing oneshot under a
    healthy-looking timer leaves every paper unit on old code, silently:
    WARN in paper, FAIL in live. Silent where the file is absent (not a
    server install)."""
    path = os.path.join(os.path.dirname(
        cfg.get("storage", {}).get("sqlite_path", "data/sportsbot.sqlite")) or ".",
        "update_status.json")
    if not os.path.exists(path):
        return []
    import json

    try:
        with open(path) as fh:
            st = json.load(fh)
        at = datetime.strptime(st["at"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        return [Check("deploy.update", WARN, f"{path} unreadable: {exc}")]
    bad = FAIL if cfg.get("mode", "paper") == "live" else WARN
    if st.get("status") != "ok":
        return [Check("deploy.update", bad,
                      f"last unattended update FAILED at step {st.get('step')} ({st['at']}); "
                      f"services run {str(st.get('deployed'))[:7]}, checkout at "
                      f"{str(st.get('head'))[:7]} — journalctl -u sportsbot-update -n 25")]
    age_d = ((now if now is not None else time.time()) - at.timestamp()) / 86400.0
    if age_d > UPDATE_STALE_DAYS:
        return [Check("deploy.update", WARN,
                      f"last update ran {age_d:.1f}d ago ({st['at']}) — "
                      "systemctl status sportsbot-update.timer")]
    return [Check("deploy.update", PASS,
                  f"updated {st['at']}, deployed {str(st.get('deployed'))[:7]}")]


# ---------------------------------------------------------------- secrets

def check_secrets(cfg: dict) -> list[Check]:
    """Presence only. Values are never read beyond truthiness or printed."""
    out = []
    mode = cfg.get("mode", "paper")
    exchange = cfg.get("exchange", "polymarket")
    missing_level = FAIL if mode == "live" else WARN
    if exchange == "kalshi":
        for var in ("KALSHI_API_KEY_ID", "KALSHI_PRIVATE_KEY_PATH"):
            out.append(_ck(f"secrets.{var}", bool(os.environ.get(var)),
                           "set", "not set — authed endpoints unavailable",
                           bad_level=missing_level))
        key_path = os.environ.get("KALSHI_PRIVATE_KEY_PATH")
        if key_path:
            if not os.path.exists(key_path):
                out.append(Check("secrets.kalshi_key_file", missing_level,
                                 "key file path set but file not found"))
            elif os.name == "posix" and (os.stat(key_path).st_mode & 0o077):
                out.append(Check("secrets.kalshi_key_file", WARN,
                                 "key file is group/world readable — chmod 600"))
            else:
                out.append(Check("secrets.kalshi_key_file", PASS, "present"))
                out.append(_check_kalshi_key_type(key_path, missing_level))
        if mode == "live" and (os.environ.get("KALSHI_ENV") or "demo").lower() != "prod":
            out.append(Check("secrets.KALSHI_ENV", WARN,
                             "KALSHI_ENV is not 'prod' — live orders go to the DEMO "
                             "exchange (set KALSHI_ENV=prod for real money)"))
    elif exchange == "polymarket_us":
        for var in ("POLYMARKET_US_KEY_ID", "POLYMARKET_US_SECRET_KEY"):
            out.append(_ck(f"secrets.{var}", bool(os.environ.get(var)),
                           "set", "not set — orders, positions and balance unavailable",
                           bad_level=missing_level))
    elif exchange == "polymarket" and mode == "live":
        out.append(_ck("secrets.POLYMARKET_PRIVATE_KEY",
                       bool(os.environ.get("POLYMARKET_PRIVATE_KEY")),
                       "set", "not set — live orders impossible"))
    else:
        out.append(Check("secrets", PASS,
                         "paper mode on public data: no keys required"))
    return out


def _check_kalshi_key_type(key_path: str, bad_level: str) -> Check:
    """Kalshi signs with an RSA key (RSA-PSS) or, since 2026-09-24, an Ed25519
    key. Anything else loads and then fails on the first signed request,
    which in a live run is the first order. Only the key's TYPE is reported,
    never its contents; `net.kalshi_auth` then proves the key with a real
    signed read."""
    try:
        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ed25519, rsa

        with open(key_path, "rb") as fh:
            key = serialization.load_pem_private_key(fh.read(), password=None)
    except Exception as exc:
        return Check("secrets.kalshi_key_type", bad_level,
                     f"key file does not load as an unencrypted PEM private key "
                     f"({type(exc).__name__})")
    if isinstance(key, rsa.RSAPrivateKey):
        return Check("secrets.kalshi_key_type", PASS, f"RSA {key.key_size}-bit")
    if isinstance(key, ed25519.Ed25519PrivateKey):
        return Check("secrets.kalshi_key_type", PASS, "Ed25519")
    return Check("secrets.kalshi_key_type", bad_level,
                 f"{type(key).__name__.replace('PrivateKey', '')} key — Kalshi needs an RSA or "
                 "Ed25519 key from its API-keys page (this one cannot sign Kalshi requests)")


def check_tape(cfg: dict) -> list[Check]:
    """Polymarket US only: the recorded trade tape (`sportsbot us-tape`) is
    the live maker test's fill-share denominator and the paper venue's fill
    rule. Missing or silent: WARN in paper, FAIL in live (a live test with no
    denominator measures nothing)."""
    if cfg.get("exchange") != "polymarket_us":
        return []
    from sportsbot.exchanges.polymarket_us_tape import DEFAULT_DB, ENV_DB, TapeStore

    path = os.environ.get(ENV_DB) or DEFAULT_DB
    bad = FAIL if cfg.get("mode", "paper") == "live" else WARN
    if not os.path.exists(path):
        return [Check("tape.polymarket_us", bad,
                      f"no tape at {path} — start the recorder (systemctl restart sportsbot-ustape)")]
    st = TapeStore(path).status()
    if not st["alive"]:
        return [Check("tape.polymarket_us", bad,
                      f"recorder silent (last message {st['last_seen']}) — check journalctl -u sportsbot-ustape")]
    return [Check("tape.polymarket_us", PASS,
                  f"recording: {st['slugs_subscribed']} slugs subscribed, {st['prints']} prints")]


def check_tape_frame(cfg: dict, bbo=None) -> list[Check]:
    """Polymarket US only, online: the tape's field names and YES price frame
    confirmed against the venue's public last trade (`us-tape --verify`). A
    live maker test on an unconfirmed frame would measure its fill share
    against the wrong side: FAIL in live, WARN in paper. Silent when there is
    no tape (check_tape already says so)."""
    if cfg.get("exchange") != "polymarket_us":
        return []
    from sportsbot.exchanges.polymarket_us_tape import DEFAULT_DB, ENV_DB, TapeStore, verify

    path = os.environ.get(ENV_DB) or DEFAULT_DB
    if not os.path.exists(path):
        return []
    if bbo is None:
        from sportsbot.exchanges.polymarket_us import PolymarketUSClient
        bbo = PolymarketUSClient().get_bbo
    res = verify(TapeStore(path), bbo)
    if res["ok"]:
        return [Check("tape.polymarket_us.frame", PASS,
                      f"fields parse; {res['frame']['agree']} covered prints equal the venue's last trade")]
    bad = FAIL if cfg.get("mode", "paper") == "live" else WARN
    return [Check("tape.polymarket_us.frame", bad, "; ".join(res["problems"]) + " — sbot us-tape --verify")]


# ---------------------------------------------------------------- network

def _ping(url: str, timeout: float = 6.0):
    import httpx

    t0 = time.time()
    resp = httpx.get(url, timeout=timeout,
                     headers={"User-Agent": "sportsbot-doctor/1.0"})
    return resp, (time.time() - t0) * 1000.0


def check_network(cfg: dict) -> list[Check]:
    out = []
    skew: float | None = None
    exchange = cfg.get("exchange", "polymarket")
    # Only the venues this deployment actually talks to: a blocked venue
    # the config never uses must not fail the preflight.
    targets = []
    if exchange in ("polymarket", "paper"):
        targets += [("net.gamma", GAMMA_PING), ("net.clob", CLOB_PING)]
    if exchange == "polymarket_us":
        targets.append(("net.polymarket_us", PMUS_PING))
    if exchange == "kalshi":
        kalshi_env = (os.environ.get("KALSHI_ENV") or "demo").lower()
        targets.append(("net.kalshi",
                        KALSHI_PING["prod" if kalshi_env == "prod" else "demo"]))
    for name, url in targets:
        try:
            resp, ms = _ping(url)
            # Skew is measured against the clock IMMEDIATELY after this
            # response — never after later (possibly slow) pings.
            # A cached response's Date is when the copy was made and its Age
            # how long ago that was (Gamma: max-age=300). Reading the raw Date
            # reported a 99-s-old copy as 98.7 s of skew on a synchronised box.
            if skew is None and resp.headers.get("date"):
                try:
                    age = float(resp.headers.get("age") or 0.0)
                    skew = abs((datetime.now(timezone.utc)
                                - parsedate_to_datetime(resp.headers["date"])
                                ).total_seconds() - age)
                except (TypeError, ValueError):
                    pass
            if resp.status_code < 400:
                out.append(Check(name, PASS,
                                 f"{resp.status_code} in {ms:.0f}ms"))
            else:
                out.append(Check(name, WARN,
                                 f"HTTP {resp.status_code} — reachable but "
                                 "not OK (geoblock/auth/maintenance?)"))
        except Exception as exc:
            out.append(Check(name, FAIL, f"unreachable: {exc}"))
    if exchange == "kalshi" and cfg.get("mode", "paper") == "live":
        out.append(_check_kalshi_auth())
    if skew is not None:
        level = (FAIL if skew > CLOCK_FAIL_S
                 else WARN if skew > CLOCK_WARN_S else PASS)
        out.append(Check("net.clock_skew", level,
                         f"{skew:.1f}s vs venue Date header"
                         + ("" if level == PASS else
                            " — fix NTP/chrony before signing orders")))
    return out


def _check_kalshi_auth() -> Check:
    """One signed read (the balance) against the exchange the orders will
    go to. Key presence is not key validity: a wrong key type, a revoked key
    or a key ID that does not match the file all fail here, before the first
    order instead of on it."""
    try:
        from sportsbot.exchanges.kalshi import API_ROOT, KalshiClient

        data = KalshiClient()._request("GET", f"{API_ROOT}/portfolio/balance", auth=True)
    except Exception as exc:
        return Check("net.kalshi_auth", FAIL,
                     f"signed request failed ({type(exc).__name__}: {str(exc)[:120]})")
    for field, scale in (("balance_fp", 1.0), ("balance", 0.01)):
        if isinstance(data, dict) and data.get(field) not in (None, ""):
            try:
                return Check("net.kalshi_auth", PASS,
                             f"authenticated; balance ${float(data[field]) * scale:.2f}")
            except (TypeError, ValueError):
                break
    return Check("net.kalshi_auth", PASS, "authenticated")


# ---------------------------------------------------------------- driver

def run_checks(cfg: dict, offline: bool = False) -> list[Check]:
    checks = (check_mode(cfg) + check_params(cfg) + check_storage(cfg)
              + check_ratings(cfg) + check_update(cfg) + check_secrets(cfg)
              + check_tape(cfg))
    if not offline:
        checks += check_tape_frame(cfg) + check_network(cfg)
    return checks


def worst_level(checks: list[Check]) -> str:
    levels = {c.level for c in checks}
    return FAIL if FAIL in levels else WARN if WARN in levels else PASS
