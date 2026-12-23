"""Kalshi Trade API v2 client (2026 surface: fixed-point dollar strings,
Create Order V2). Thin httpx implementation — the official SDKs regenerate
weekly; ~100 lines of signing beats chasing that churn.

Auth: RSA-PSS-SHA256 over f"{timestamp_ms}{METHOD}{path}" (path from API
root, NO query string), base64 in KALSHI-ACCESS-SIGNATURE, with
KALSHI-ACCESS-KEY and KALSHI-ACCESS-TIMESTAMP (unix ms). Public market-data
endpoints need no auth, so scanning works without credentials.

Breaking changes this client is built for (verified 2026-09):
* integer-cent price fields are gone — parse ``yes_bid_dollars`` etc.
  (fixed-point strings) with Decimal, never float.
* ``POST /portfolio/orders`` is 410 Gone — orders go to
  ``POST /portfolio/events/orders`` with side "bid"(=long YES) / "ask"
  (=long NO) and a YES-terms dollar-string price. Cancels moved the same
  way: ``DELETE /portfolio/events/orders/{id}?market_ticker=...`` (the
  legacy ``DELETE /portfolio/orders/{id}`` is 410 too; checked against the
  docs 2026-12-10). Reads stay on ``GET /portfolio/orders[/{id}]``.

Sports series (verified): tennis KXATPMATCH / KXWTAMATCH (+challenger,
doubles, slams), MLB KXMLBGAME (fee_multiplier 0.5 2026-08-07..12-14, else 1; FEE_MULTIPLIER_HISTORY), table tennis
KXTABLETENNISMATCH / KXWTABLETENNISMATCH.
"""

from __future__ import annotations

import base64
import json
import logging
import math
import os
import re
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any, Optional

import httpx
from tenacity import (
    retry,
    retry_if_not_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from sportsbot.core.books import sell_levels, walk_sell
from sportsbot.core.types import (
    BookLevel,
    Exchange,
    MarketInfo,
    MarketQuote,
    Order,
    OrderStatus,
    OrderType,
    Position,
    Side,
    Sport,
    TapePrint,
)
from sportsbot.data.teams import by_code, is_team_sport
from sportsbot.exchanges.base import ExchangeClient

log = logging.getLogger(__name__)

PROD_BASE = "https://api.elections.kalshi.com"
DEMO_BASE = "https://demo-api.kalshi.co"
API_ROOT = "/trade-api/v2"

SPORT_SERIES: dict[str, list[str]] = {
    "tennis": ["KXATPMATCH", "KXWTAMATCH", "KXATPCHALLENGERMATCH", "KXWTACHALLENGERMATCH"],
    "baseball": ["KXMLBGAME"],
    "table_tennis": ["KXTABLETENNISMATCH", "KXWTABLETENNISMATCH"],
    # Team sports (2026-10-09): one market per side like MLB, the league
    # code in the ticker tail (KXNBAGAME-26OCT09MEMCHI-MEM). The ticker
    # carries a DATE but no time, so start_time stays None and the risk
    # layer refuses entries on Kalshi until a start is known (fail closed).
    "basketball": ["KXNBAGAME"],
    "football": ["KXNFLGAME"],
    "hockey": ["KXNHLGAME"],
}

# Kalshi MLB market tickers end in a team code and the event ticker
# concatenates AWAY+HOME (KXMLBGAME-26SEP242210SDLAD = SD at LAD). The
# display names are city-only short forms ("Los Angeles D"), which cannot
# match the full team names the ratings are keyed by, so map the codes.
KALSHI_MLB_TEAMS: dict[str, str] = {
    "ATH": "athletics", "ATL": "atlanta braves", "AZ": "arizona diamondbacks",
    "BAL": "baltimore orioles", "BOS": "boston red sox", "CHC": "chicago cubs",
    "CIN": "cincinnati reds", "CLE": "cleveland guardians",
    "COL": "colorado rockies", "CWS": "chicago white sox",
    "DET": "detroit tigers", "HOU": "houston astros",
    "KC": "kansas city royals", "LAA": "los angeles angels",
    "LAD": "los angeles dodgers", "MIA": "miami marlins",
    "MIL": "milwaukee brewers", "MIN": "minnesota twins",
    "NYM": "new york mets", "NYY": "new york yankees",
    "PHI": "philadelphia phillies", "PIT": "pittsburgh pirates",
    "SD": "san diego padres", "SEA": "seattle mariners",
    "SF": "san francisco giants", "STL": "st. louis cardinals",
    "TB": "tampa bay rays", "TEX": "texas rangers",
    "TOR": "toronto blue jays", "WSH": "washington nationals",
}


_MLB_TICKER = re.compile(r"^KXMLBGAME-(\d{2})([A-Z]{3})(\d{2})(\d{2})(\d{2})")
_MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN",
     "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}


# Team-sport series whose occurrence_datetime is a fixed offset after the
# scheduled start (see _to_market_info). Tennis is NOT here: its
# occurrence slot does not track the match start.
OCCURRENCE_START_SERIES = {"KXNHLGAME", "KXNFLGAME", "KXNBAGAME"}
OCCURRENCE_TO_START = timedelta(hours=3, minutes=30)


def mlb_first_pitch(ticker: str):
    """Scheduled first pitch from a KXMLBGAME ticker, as an aware UTC time.

    The ticker encodes YYMONDDHHMM in US Eastern (Kalshi's clock).
    Verified 2026-09-23 on 250 settled markets: occurrence_datetime is this
    time + 3h exactly, and the tape's first >10c move is a median 15
    minutes after it. Returns None for anything that does not parse --
    never a guess.
    """
    from datetime import datetime, timezone
    from zoneinfo import ZoneInfo

    m = _MLB_TICKER.match(ticker or "")
    if not m:
        return None
    yy, mon, dd, hh, mm = m.groups()
    try:
        local = datetime(2000 + int(yy), _MONTHS[mon], int(dd), int(hh), int(mm),
                         tzinfo=ZoneInfo("America/New_York"))
    except (KeyError, ValueError):
        return None
    return local.astimezone(timezone.utc)


def split_mlb_event(event_ticker: str, codes: set[str]) -> tuple[str, str] | None:
    """(away_code, home_code) from an event ticker whose tail concatenates the
    two, given the codes its markets actually carry.

    The pair is found by testing the two known codes against the END of the
    ticker (which also carries a date/time prefix: 26SEP242210SDLAD) rather
    than guessing a boundary — SDLAD is SD+LAD, but a naive split cannot tell
    where the first code stops, and getting it backwards silently hands home
    advantage to the wrong team.
    """
    tail = event_ticker.rsplit("-", 1)[-1]
    matches = [(a, b) for a in codes for b in codes
               if a != b and tail.endswith(a + b)]
    return matches[0] if len(matches) == 1 else None


SPORT_FOR_KEY = {
    "tennis": Sport.TENNIS,
    "baseball": Sport.BASEBALL,
    "table_tennis": Sport.TABLE_TENNIS,
    "basketball": Sport.BASKETBALL,
    "football": Sport.FOOTBALL,
    "hockey": Sport.HOCKEY,
}


FEE_RATE = 0.07

# Per-series fee multipliers, fetched from /series/{ticker} and cached for the
# process. The fallbacks are what the API returned on 2026-09-23 and are only
# used if the lookup fails; 1.0 is the conservative default for an unknown
# series, since overstating a fee costs a skipped bet while understating one
# books a loser as a winner.
_FEE_MULTIPLIERS: dict[str, float] = {}

# Every multiplier change on record, from Kalshi's own log
# (GET /series/fee_changes?series_ticker=<S>&show_historical=true, read
# 2026-12-16): (in force from, multiplier). A series not listed has been 1.0.
# KXMLBGAME was 1 from 2025-10-04, 0.5 from 2026-08-07, 1 again from
# 2026-12-14: a fixed 0.5 (the old KNOWN_FEE_MULTIPLIERS) was right only in
# between, so a backtest prices each game at its own date.
FEE_MULTIPLIER_HISTORY: dict[str, tuple[tuple[datetime, float], ...]] = {
    "KXMLBGAME": (
        (datetime(2025, 10, 4, 7, 0, 0, tzinfo=timezone.utc), 1.0),
        (datetime(2026, 8, 7, 4, 59, 45, tzinfo=timezone.utc), 0.5),
        (datetime(2026, 12, 14, 1, 16, 0, tzinfo=timezone.utc), 1.0),
    ),
}


def fee_multiplier_at(market_or_series: str, when=None) -> float:
    """The series' fee multiplier in force at `when` (a datetime, or a date
    meaning the end of that UTC day, when the evening's games trade); now if
    omitted. 1.0 before the first recorded change and for unlisted series."""
    if when is None:
        when = datetime.now(timezone.utc)
    elif not isinstance(when, datetime):
        when = datetime(when.year, when.month, when.day, 23, 59, 59, tzinfo=timezone.utc)
    elif when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    mult = 1.0
    for since, m in FEE_MULTIPLIER_HISTORY.get(series_of(market_or_series), ()):
        if since <= when:
            mult = m
    return mult


def _fp(raw: Any) -> Optional[float]:
    """Kalshi's fixed-point string fields ('0.4400', '44.58') as floats;
    None for missing/blank/unparseable."""
    if raw in (None, ""):
        return None
    try:
        return float(Decimal(str(raw)))
    except (ValueError, ArithmeticError):
        return None


def trade_taker_side(t: dict) -> Optional[str]:
    """yes|no for a /markets/trades row: `taker_outcome_side`, falling back to
    `taker_side`, which Kalshi has deprecated (both served as of 2026-12-10)."""
    side = t.get("taker_outcome_side") or t.get("taker_side")
    return str(side).lower() if side else None


def series_of(market_id: str) -> str:
    """Series ticker out of a market ticker (KXMLBGAME-26SEP...-SD)."""
    return str(market_id or "").split("-", 1)[0]


def kalshi_fee_multiplier(market_id: str) -> float:
    """Cached multiplier without a client. Exact on a series already looked
    up by `KalshiClient.fee_multiplier`, otherwise the recorded schedule as of
    now (`fee_multiplier_at`); unknown series pay full rate."""
    ser = series_of(market_id)
    if ser in _FEE_MULTIPLIERS:
        return _FEE_MULTIPLIERS[ser]
    return fee_multiplier_at(ser)


def kalshi_taker_fee(price: float, contracts: float, fee_multiplier: float = 1.0) -> float:
    """TOTAL settled fee for one order: ceil-to-cent(0.07 × mult × C × P × (1−P)).

    The ceil applies ONCE PER ORDER, so this is NOT linear in `contracts`:
    calling it with contracts=1.0 does not yield the marginal per-share fee
    (at P=0.20 it returns $0.02 against a true marginal of $0.0112). Use it
    for what the venue actually charges — execution and accounting — and use
    `kalshi_fee_per_share` for edge/sizing/exit math.
    """
    raw = FEE_RATE * fee_multiplier * contracts * price * (1.0 - price)
    # round() guards against FP noise (e.g. 1.7500000000000002) inflating the ceil
    return math.ceil(round(raw * 100.0, 6)) / 100.0


# Kalshi reports a per-series `fee_type` on /series/<ticker>:
#   "quadratic"                  -> takers pay, RESTING orders pay nothing
#   "quadratic_with_maker_fees"  -> resting orders pay too
# Verified live 2026-10-08: KXATPMATCH, KXWTAMATCH (mult 1) and KXMLBGAME
# (mult 0.5) charge makers; KXATPCHALLENGERMATCH and KXITFMATCH do not.
#
# Maker rate: 0.0175 × mult × C × P × (1−P), rounded up to the cent per
# order (a quarter of the 0.07 taker coefficient). Source: secondary fee
# write-ups (rivermarkets.com/insights/kalshi-fees, ingame.com) quoting the
# Kalshi fee schedule, consistent with the series' fee_type naming. The
# primary PDF (kalshi.com/docs/kalshi-fee-schedule.pdf) returned 429 again
# on 2026-10-08 — re-verify it before trusting maker-side PnL to the cent.
# KALSHI_MAKER_FEE_PER_CONTRACT still overrides with a flat per-contract
# rate, and with no price given the old flat default applies (errs toward
# over-costing).
MAKER_FEE_ENV = "KALSHI_MAKER_FEE_PER_CONTRACT"
DEFAULT_MAKER_FEE = 0.0025
MAKER_FEE_RATE = 0.0175
MAKER_FEE_FREE_SERIES = frozenset({"KXATPCHALLENGERMATCH", "KXITFMATCH"})


def kalshi_maker_fee_per_share(market_id: str = "",
                               fee_multiplier: Optional[float] = None,
                               price: Optional[float] = None) -> float:
    """MARGINAL fee per contract for a RESTING order, in dollars.

    With `price`: 0.0175 × mult × p(1−p) (no rounding — marginal, like
    `kalshi_fee_per_share`). Series whose fee_type is plain "quadratic"
    charge makers nothing. Without `price`, or with the env override set,
    a flat per-contract rate is used.
    """
    series = (market_id or "").split("-")[0]
    if series in MAKER_FEE_FREE_SERIES:
        return 0.0
    mult = (kalshi_fee_multiplier(market_id) if fee_multiplier is None
            else fee_multiplier)
    raw = os.environ.get(MAKER_FEE_ENV)
    if raw not in (None, ""):
        try:
            return max(0.0, float(raw) * mult)
        except ValueError:
            log.warning("%s=%r is not a number; using %.4f",
                        MAKER_FEE_ENV, raw, DEFAULT_MAKER_FEE)
            return max(0.0, DEFAULT_MAKER_FEE * mult)
    if price is None:
        return max(0.0, DEFAULT_MAKER_FEE * mult)
    return MAKER_FEE_RATE * mult * price * (1.0 - price)


def kalshi_fee_per_share(price: float, fee_multiplier: float = 1.0) -> float:
    """MARGINAL fee per contract — linear, no rounding.

    This is the number every decision path needs (edge thresholds, Kelly
    sizing, exit value, arb cost). Quantising it to whole cents by way of
    `kalshi_taker_fee(price, 1.0)` inflates modelled cost by up to ~2x
    inside the bot's [0.15, 0.85] entry band, which silently suppresses
    real trades and can trip the exit hard stop on phantom cost.
    """
    return FEE_RATE * fee_multiplier * price * (1.0 - price)


class KalshiClientError(httpx.HTTPStatusError):
    """A 4xx that is not a rate limit: the request itself is wrong (bad
    ticker, bad signature, no permission). Retrying cannot change the
    answer, so `_request` must not — five backed-off attempts per settled
    ticker would stall the trading loop for half a minute apiece. Subclasses
    HTTPStatusError so existing `except httpx.HTTPError` handlers still
    catch it and keep `.response`."""


class KalshiClient(ExchangeClient):
    exchange = Exchange.KALSHI

    def __init__(
        self,
        api_key_id: Optional[str] = None,
        private_key_path: Optional[str] = None,
        env: Optional[str] = None,
        timeout: float = 15.0,
    ) -> None:
        self.api_key_id = api_key_id or os.environ.get("KALSHI_API_KEY_ID") or None
        self.private_key_path = private_key_path or os.environ.get("KALSHI_PRIVATE_KEY_PATH") or None
        env = (env or os.environ.get("KALSHI_ENV") or "demo").lower()
        self.base = PROD_BASE if env == "prod" else DEMO_BASE
        self.http = httpx.Client(timeout=timeout, headers={"User-Agent": "sportsbot/1.0"})
        self._private_key = None

    @property
    def _order_tickers(self) -> dict[str, str]:
        """order_id -> ticker. Cancel Order V2 routes on market_ticker (an
        order id alone cannot name the exchange shard the order rests on)."""
        return self.__dict__.setdefault("_order_tickers_map", {})

    # ------------------------------------------------------------------
    # Signing
    # ------------------------------------------------------------------
    def _load_key(self):
        if self._private_key is None:
            if not self.private_key_path:
                raise RuntimeError(
                    "KALSHI_PRIVATE_KEY_PATH not set — authed endpoints unavailable "
                    "(public market data still works)"
                )
            from cryptography.hazmat.primitives import serialization

            with open(self.private_key_path, "rb") as fh:
                self._private_key = serialization.load_pem_private_key(fh.read(), password=None)
        return self._private_key

    def _auth_headers(self, method: str, path: str) -> dict[str, str]:
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding

        if not self.api_key_id:
            raise RuntimeError("KALSHI_API_KEY_ID not set")
        from cryptography.hazmat.primitives.asymmetric import ed25519

        ts = str(int(time.time() * 1000))
        msg = f"{ts}{method.upper()}{path.split('?')[0]}".encode()
        key = self._load_key()
        if isinstance(key, ed25519.Ed25519PrivateKey):
            # API keys may be Ed25519 since 2026-09-24; they sign the message
            # directly, no hash or padding (docs: quick start, authenticated requests)
            sig = key.sign(msg)
        else:
            sig = key.sign(
                msg,
                padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=padding.PSS.DIGEST_LENGTH),
                hashes.SHA256(),
            )
        return {
            "KALSHI-ACCESS-KEY": self.api_key_id,
            "KALSHI-ACCESS-TIMESTAMP": ts,
            "KALSHI-ACCESS-SIGNATURE": base64.b64encode(sig).decode(),
        }

    def _request_once(self, method: str, path: str, params: dict | None = None,
                      json_body: dict | None = None, auth: bool = False) -> Any:
        """Single attempt, no retry. Order submission uses this directly: a
        resubmit of the same client_order_id after a timeout either duplicates
        the order or comes back rejected while the first attempt is live, and
        `ExchangeClient.place_order` promises no blind resubmits."""
        url = f"{self.base}{path}"
        headers = self._auth_headers(method, path) if auth else {}
        resp = self.http.request(method, url, params=params, json=json_body, headers=headers)
        if resp.status_code == 429:
            # Kalshi sends no Retry-After; let tenacity back off.
            raise httpx.HTTPStatusError("rate limited", request=resp.request, response=resp)
        if 400 <= resp.status_code < 500:
            raise KalshiClientError(
                f"kalshi {resp.status_code} on {method.upper()} {path}: "
                f"{resp.text[:200]}",
                request=resp.request,
                response=resp,
            )
        resp.raise_for_status()
        return resp.json() if resp.content else {}

    @retry(
        stop=stop_after_attempt(5),
        wait=wait_exponential(multiplier=1, max=10),
        retry=retry_if_not_exception_type(KalshiClientError),
        reraise=True,
    )
    def _request(self, method: str, path: str, params: dict | None = None,
                 json_body: dict | None = None, auth: bool = False) -> Any:
        """Retrying path for reads and idempotent writes (cancel). Five
        attempts: the public market endpoints 429 in bursts, and on the
        weather snapshot service a dropped series means a market's max-lead
        first sighting is lost for good (the protocol forbids backfilling).
        4xx responses are raised straight through — they are answers, not
        transient failures."""
        return self._request_once(method, path, params=params,
                                  json_body=json_body, auth=auth)

    # ------------------------------------------------------------------
    # Discovery / quotes (public)
    # ------------------------------------------------------------------
    def list_sports_markets(self, sport_tag: str) -> list[MarketInfo]:
        series_list = SPORT_SERIES.get(sport_tag)
        if not series_list:
            raise ValueError(f"unknown sport {sport_tag!r}; known: {sorted(SPORT_SERIES)}")
        sport = SPORT_FOR_KEY[sport_tag]
        out: list[MarketInfo] = []
        for series in series_list:
            cursor = None
            while True:
                params: dict[str, Any] = {
                    "series_ticker": series,
                    "status": "open",
                    "mve_filter": "exclude",
                    "limit": 200,
                }
                if cursor:
                    params["cursor"] = cursor
                data = self._request("GET", f"{API_ROOT}/markets", params=params)
                for m in data.get("markets", []):
                    out.append(self._to_market_info(m, sport, series))
                cursor = data.get("cursor")
                if not cursor or not data.get("markets"):
                    break
        return self._pair_event_opponents(out, sport)

    @staticmethod
    def _pair_event_opponents(markets: list[MarketInfo],
                              sport: Sport) -> list[MarketInfo]:
        """Fill in each market's opponent from its sibling in the same event.

        Kalshi lists one market per competitor and sets `no_sub_title` to the
        SAME name as `yes_sub_title`, so on its own every market looks like a
        contest against itself and the scanner drops it (it skips
        `home == away`). The opponent can only come from the other market in
        the event.

        `home` stays the YES side, because `Prediction.prob_yes` is defined as
        P(home wins) repo-wide. For baseball the real home team additionally
        goes in meta["home_field"], so the model can put home advantage on the
        right side — tennis has no such asymmetry.

        ONE market is returned per event, not two. The two tickers are exact
        complements — YES on one is NO on the other — and the strategy already
        prices both sides of every market it sees. Returning both let the bot
        buy the same outcome twice, on two tickers, paying two fees, with
        per-market caps none the wiser (it did: Giants-to-win four times on
        2026-09-27). For baseball the kept ticker is the one whose YES is the
        home-field team, so prob_yes is P(home wins) in the model's natural
        orientation; otherwise the alphabetically first competitor, which is
        arbitrary but deterministic.
        """
        if sport not in (Sport.BASEBALL, Sport.TENNIS, Sport.TABLE_TENNIS) \
                and not is_team_sport(sport):
            return markets
        is_mlb = sport is Sport.BASEBALL
        coded = is_mlb or is_team_sport(sport)   # names come from the code tables

        def name_for(code: str) -> Optional[str]:
            if is_mlb:
                return KALSHI_MLB_TEAMS.get(code)
            return by_code(sport, code)

        by_event: dict[str, list[MarketInfo]] = {}
        for m in markets:
            by_event.setdefault(str(m.meta.get("event_ticker") or ""), []).append(m)

        out: list[MarketInfo] = []
        for event_ticker, group in by_event.items():
            if len(group) != 2:
                continue  # not a clean two-sided contest; skip rather than guess
            home_code = None
            if coded:
                codes = {str(m.meta.get("team_code")) for m in group
                         if m.meta.get("team_code")}
                if len(codes) != 2:
                    continue
                split = split_mlb_event(event_ticker, codes)
                home_code = split[1] if split else None
            paired: list[MarketInfo] = []
            for m in group:
                other = next(x for x in group if x is not m)
                if coded:
                    mine = name_for(str(m.meta.get("team_code")))
                    theirs = name_for(str(other.meta.get("team_code")))
                else:
                    mine, theirs = m.home, other.home
                if not mine or not theirs or mine == theirs:
                    continue  # unmapped or degenerate: skip, never guess
                meta = dict(m.meta)
                if home_code is not None:
                    meta["home_field"] = name_for(home_code)
                paired.append(m.model_copy(update={
                    "home": mine, "away": theirs, "meta": meta}))
            if len(paired) != 2:
                continue
            if coded and home_code is not None:
                keep = next((x for x in paired
                             if str(x.meta.get("team_code")) == home_code), None)
            else:
                keep = None
            if keep is None:
                keep = min(paired, key=lambda x: x.home)
            out.append(keep)
        return out

    def fee_multiplier(self, market_id: Optional[str]) -> float:
        """Fee multiplier for the market's series.

        MLB runs 0.5 and tennis 1.0, so a single hard-coded rate is wrong for
        one of them either way: charging tennis's rate on MLB doubles the fee
        the edge test subtracts, which silently suppresses bets that clear the
        bar."""
        ser = series_of(market_id)
        if not ser:
            return 1.0
        if ser in _FEE_MULTIPLIERS:
            return _FEE_MULTIPLIERS[ser]
        # Unreachable API: full rate, never the backtests' historical table.
        # MLB's 0.5 there turned into 1 on the venue by 2026-12-14, and an
        # understated fee books a loser as a winner.
        mult = 1.0
        try:
            data = self._request("GET", f"{API_ROOT}/series/{ser}")
            raw = (data.get("series") or data).get("fee_multiplier")
            if raw is not None:
                mult = float(raw)
        except Exception as exc:  # noqa: BLE001 — fall back, never block a scan
            log.warning("fee multiplier lookup failed for %s: %s", ser, exc)
        _FEE_MULTIPLIERS[ser] = mult
        return mult

    @staticmethod
    def _dollars(m: dict, field: str) -> Optional[float]:
        v = m.get(field)
        if v in (None, ""):
            return None
        return float(Decimal(str(v)))

    @staticmethod
    def _ts(m: dict, *fields: str):
        from datetime import datetime, timezone

        for f in fields:
            v = m.get(f)
            if not v:
                continue
            try:
                dt = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
                return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
            except ValueError:
                continue
        return None

    def _to_market_info(self, m: dict, sport: Sport, series: str) -> MarketInfo:
        # occurrence_datetime == expected_expiration_time on every market
        # checked (2026-09-23): it is the expected SETTLE bound, not the
        # start. On MLB it is the ticker time + 3h exactly (250/250
        # markets); on tennis the tape shows in-play price action a median
        # 2.7h before it. Using it as the start proxy points the pre-match
        # guard at the END of the match.
        #
        # MLB tickers embed the scheduled first pitch in US EASTERN time
        # (26SEP222210SDLAD -> Sep 22 22:10 ET). Verified against the tape:
        # the first >10c move lands a median 15 minutes after it. That is
        # the only real start Kalshi exposes, so it is parsed as one.
        # (A single earlier check read the ticker as Pacific and happened
        # to coincide with occurrence -- a timezone error, now corrected.)
        #
        # Tennis tickers carry no time of day: start_time stays None and
        # the risk layer refuses the entry (fail closed) rather than trade
        # blind into a live match. The price-movement in-play detector in
        # risk.py backstops the clock on every venue.
        #
        # close_time / expiration_time are far-future legal bounds (+2
        # weeks) and must never stand in for the start.
        close_time = self._ts(m, "expected_expiration_time", "close_time")
        start_time = (mlb_first_pitch(m.get("ticker", ""))
                      if sport is Sport.BASEBALL else None)
        start_source = "ticker" if start_time is not None else None
        if start_time is None and series in OCCURRENCE_START_SERIES:
            # NHL/NFL/NBA: occurrence_datetime is the scheduled END, a
            # fixed 3.0 h after the scheduled start on every game checked
            # (69 of 69 against Polymarket US's start times, 2026-10-14).
            # Subtracting 3.5 h puts the estimate half an hour EARLY, so
            # the pre-match guards stop quoting before the real start;
            # a late estimate would let the bot quote in play.
            occ = self._ts(m, "occurrence_datetime")
            if occ is not None:
                start_time = occ - OCCURRENCE_TO_START
                start_source = "occurrence-3.5h"
        return MarketInfo(
            exchange=Exchange.KALSHI,
            market_id=m.get("ticker", ""),
            question=m.get("title", ""),
            slug=m.get("ticker", ""),
            sport=sport,
            # yes_sub_title names the player the YES contract pays on;
            # no_sub_title MIRRORS it (verified live), so the true opponent
            # is recovered by _pair_event_opponents after discovery.
            home=m.get("yes_sub_title") or m.get("subtitle") or None,
            # Kalshi repeats the same team in no_sub_title on MLB markets;
            # _pair_event_opponents replaces this with the real opponent.
            away=m.get("no_sub_title") or None,
            start_time=start_time,
            close_time=close_time,
            active=m.get("status") in ("active", "open"),
            tick_size=0.01,
            min_order_size=1.0,
            meta={
                "series": series,
                "event_ticker": m.get("event_ticker"),
                "start_source": start_source,
                # trailing segment of the ticker: the team this contract pays on
                "team_code": str(m.get("ticker", "")).rsplit("-", 1)[-1],
                "yes_bid": self._dollars(m, "yes_bid_dollars"),
                "yes_ask": self._dollars(m, "yes_ask_dollars"),
                "last_price": self._dollars(m, "last_price_dollars"),
                "volume_fp": m.get("volume_fp"),
                "open_interest_fp": m.get("open_interest_fp"),
            },
        )

    def get_quote(self, market: MarketInfo) -> MarketQuote:
        data = self._request(
            "GET", f"{API_ROOT}/markets/{market.market_id}/orderbook", params={"depth": 10}
        )
        ob = data.get("orderbook_fp") or data.get("orderbook") or {}
        yes_bids_raw = ob.get("yes_dollars") or []
        no_bids_raw = ob.get("no_dollars") or []
        # Both sides are BIDS. A NO bid at price q is a YES ask at 1 - q.
        bids = sorted(
            (BookLevel(price=float(Decimal(p)), size=float(Decimal(s))) for p, s in yes_bids_raw),
            key=lambda lvl: -lvl.price,
        )
        asks = sorted(
            (BookLevel(price=round(1.0 - float(Decimal(p)), 4), size=float(Decimal(s)))
             for p, s in no_bids_raw),
            key=lambda lvl: lvl.price,
        )
        return MarketQuote(
            market_id=market.market_id,
            bid=bids[0].price if bids else None,
            ask=asks[0].price if asks else None,
            bids=bids,
            asks=asks,
        )

    # ------------------------------------------------------------------
    # Public trade tape (no auth; prod serves dollar strings)
    # ------------------------------------------------------------------
    TAPE_PAGE = 200
    TAPE_MAX_PAGES = 5

    def recent_trades(self, market: MarketInfo, since: datetime) -> list[TapePrint]:
        """Prints on the ticker since `since`, newest first, in the ticker's
        own YES frame (the kept ticker is the home side, so this is already
        `Prediction.prob_yes`'s frame). Fields are the 2026 shapes:
        `yes_price_dollars` / `count_fp` strings, `created_time` RFC3339,
        `taker_side` yes|no; the integer-cent fields are None on prod."""
        params: dict[str, Any] = {"ticker": market.market_id, "limit": self.TAPE_PAGE,
                                  "min_ts": int(since.timestamp())}
        out: list[TapePrint] = []
        for _ in range(self.TAPE_MAX_PAGES):
            data = self._request("GET", f"{API_ROOT}/markets/trades", params=params)
            rows = data.get("trades") or []
            for r in rows:
                price = _fp(r.get("yes_price_dollars"))
                if price is None and r.get("yes_price") is not None:
                    price = float(r["yes_price"]) / 100.0
                size = _fp(r.get("count_fp"))
                if size is None and r.get("count") is not None:
                    size = float(r["count"])
                raw_ts = r.get("created_time")
                if price is None or size is None or not raw_ts:
                    continue
                ts = datetime.fromisoformat(str(raw_ts).replace("Z", "+00:00"))
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                if ts < since:
                    continue
                out.append(TapePrint(ts=ts, price_yes=price, size=size,
                                     taker_side=trade_taker_side(r),
                                     trade_id=str(r.get("trade_id") or "")))
            cursor = data.get("cursor")
            if len(rows) < self.TAPE_PAGE or not cursor:
                break
            params = {**params, "cursor": cursor}
        out.sort(key=lambda t: t.ts, reverse=True)
        return out

    def get_resolution(self, market_id: str) -> Optional[bool]:
        """True/False once the market settles with a yes/no result."""
        try:
            data = self._request("GET", f"{API_ROOT}/markets/{market_id}")
        except httpx.HTTPError:
            return None
        m = data.get("market", data)
        if m.get("status") not in ("settled", "finalized", "determined"):
            return None
        result = (m.get("result") or "").lower()
        if result == "yes":
            return True
        if result == "no":
            return False
        return None                          # e.g. "scalar": see get_payout

    def get_payout(self, market_id: str) -> Optional[float]:
        """A settlement with no yes/no winner: Kalshi marks it result "scalar"
        and pays `settlement_value_dollars` a YES contract. Measured
        2026-12-21: an NFL tie (KXNFLGAME-26DEC20BALPIT, 0.50) and tennis
        walkovers at a fair price (KXATPMATCH 34 of 684 settled markets,
        KXWTAMATCH 70 of 736, 0.16-0.84). Anything unreadable stays None,
        so the bet stays open."""
        try:
            data = self._request("GET", f"{API_ROOT}/markets/{market_id}")
        except httpx.HTTPError:
            return None
        m = data.get("market", data)
        if m.get("status") not in ("settled", "finalized", "determined"):
            return None
        if (m.get("result") or "").lower() != "scalar":
            return None
        try:
            v = float(m.get("settlement_value_dollars"))
        except (TypeError, ValueError):
            return None
        return v if 0.0 <= v <= 1.0 else None

    # ------------------------------------------------------------------
    # Trading (Create Order V2)
    # ------------------------------------------------------------------
    def place_order(self, order: Order) -> Order:
        # Engine semantics: we BUY `order.side` at `order.price` (price of that
        # side). Kalshi V2 books everything in YES terms:
        #   buy YES @ p  -> side "bid", price = p
        #   buy NO  @ p  -> side "ask", price = 1 - p (YES-terms price)
        if order.side == Side.YES:
            k_side, k_price = "bid", order.price
        else:
            k_side, k_price = "ask", round(1.0 - order.price, 4)
        tif = {
            OrderType.LIMIT: "good_till_canceled",
            OrderType.LIMIT_GTD: "good_till_canceled",
            OrderType.FOK: "fill_or_kill",
            OrderType.IOC: "immediate_or_cancel",
        }[order.order_type]
        body: dict[str, Any] = {
            "ticker": order.market_id,
            "side": k_side,
            "count": f"{order.size:.2f}",
            "price": f"{k_price:.4f}",
            "time_in_force": tif,
            "client_order_id": order.client_id,
            "self_trade_prevention_type": "maker",
        }
        if order.expires_at is not None and tif == "good_till_canceled":
            body["expiration_time"] = int(order.expires_at.timestamp())
        if order.reduce_only:
            body["reduce_only"] = True                     # the venue caps it at what is held; IOC only
        if order.post_only:
            # A maker intent was priced to rest: Create Order V2 rejects it
            # instead of crossing, so it can never become a taker fill at a
            # price the edge math (maker fee, no walk) never approved.
            body["post_only"] = True
        try:
            resp = self._request_once(
                "POST", f"{API_ROOT}/portfolio/events/orders", json_body=body, auth=True
            )
            payload = resp.get("order", resp)
            order.order_id = str(payload.get("order_id", ""))
            if order.order_id:
                self._order_tickers[order.order_id] = order.market_id
            fill = payload.get("fill_count")
            order.filled = float(Decimal(str(fill))) if fill not in (None, "") else 0.0
            order.status = (
                OrderStatus.FILLED if order.filled >= order.size else
                OrderStatus.PARTIAL if order.filled > 0 else OrderStatus.OPEN
            )
            order.raw = {"response": resp}
        except Exception as exc:
            log.error("kalshi order failed: %s", exc)
            order.status = OrderStatus.REJECTED
            order.raw = {"error": str(exc), "unknown": self._create_unknown(exc),
                         "http_status": getattr(getattr(exc, "response", None), "status_code", None)}
        return order

    @staticmethod
    def _create_unknown(exc: Exception) -> bool:
        """Could the order exist at the venue despite this failure? Kalshi's
        order-errors page: a 4xx is a definite refusal, except 408 and the two
        409 codes that say the client id is already in use; a timeout, a lost
        connection or a 5xx leaves the outcome unknown."""
        resp = getattr(exc, "response", None)
        code = getattr(resp, "status_code", None)
        if code is None:
            # an answer that cannot be read came after the order went out; a signing failure came before
            return isinstance(exc, (httpx.TransportError, json.JSONDecodeError))
        if code == 409:
            return any(k in resp.text for k in ("order_already_exists", "order_in_progress"))
        return code == 408 or code >= 500

    def close_position(self, market_id: str, side: Side, quote: MarketQuote,
                       min_price: float = 0.02) -> Optional[dict]:
        """Close an open position by buying the opposite side — Kalshi nets
        YES against NO automatically, so buying NO while holding YES settles
        the pair to cash. The IOC limit is priced so net proceeds per
        contract are never below `min_price`; an empty or collapsed book
        closes nothing (the caller holds and retries).

        Returns {closed_size, avg_price, proceeds, fee} like the paper
        venue, with avg_price/proceeds derived from walking the quote's
        levels for the filled count (the same levels the IOC crossed)."""
        pos_size = 0.0
        for p in self.get_positions():
            if p.market_id == market_id and p.side == side and p.size > 0:
                pos_size = p.size
                break
        if pos_size <= 0:
            return None
        exit_avg, sellable = walk_sell(sell_levels(quote, side),
                                       min_price, pos_size)
        if sellable <= 0 or exit_avg <= 0:
            return None

        opposite = Side.NO if side == Side.YES else Side.YES
        order = Order(
            client_id=f"close-{int(time.time() * 1000)}",
            market_id=market_id,
            side=opposite,
            # price of the side being bought; proceeds/contract >= min_price
            price=round(1.0 - min_price, 4),
            size=sellable,
            order_type=OrderType.IOC,
        )
        placed = self.place_order(order)
        if placed.status == OrderStatus.REJECTED or placed.filled <= 0:
            return None
        avg, _ = walk_sell(sell_levels(quote, side), min_price, placed.filled)
        fee = kalshi_taker_fee(avg, placed.filled,
                               fee_multiplier=kalshi_fee_multiplier(market_id))
        return {"closed_size": placed.filled, "avg_price": round(avg, 4),
                "proceeds": round(avg * placed.filled - fee, 4),
                "fee": round(fee, 4)}

    def cancel_order(self, order_id: str) -> bool:
        """Cancel Order V2. The legacy DELETE /portfolio/orders/{id} returns
        410 Gone (deprecated_v1_order_endpoint) since 2026, and V2 auto-routes
        only with `market_ticker`: without it the venue looks on shard 0 and
        answers 404 for an order resting elsewhere. The ticker comes from the
        order this client placed or read, else from a read of the order (a
        previous process's order at restore)."""
        ticker = self._order_tickers.get(order_id)
        if not ticker:
            o = self.get_order(order_id)
            ticker = o.market_id if o is not None else None
        params = {"market_ticker": ticker} if ticker else None
        try:
            self._request("DELETE", f"{API_ROOT}/portfolio/events/orders/{order_id}",
                          params=params, auth=True)
            return True
        except Exception as exc:
            log.error("kalshi cancel failed: %s", exc)
            return False

    @staticmethod
    def _num(o: dict, *fields: str) -> Optional[float]:
        """First present numeric field, Decimal-parsed. The 2026 surface
        serves counts as `*_fp` decimal strings ("330.35"), so never float()
        the raw value and never treat a missing field as zero."""
        for f in fields:
            v = o.get(f)
            if v not in (None, ""):
                try:
                    return float(Decimal(str(v)))
                except Exception:
                    continue
        return None

    @staticmethod
    def _order_outcome(o: dict) -> str:
        """Which contract the order is long. Create Order V2 books in YES
        terms with side "bid"/"ask"; some payloads still carry the outcome
        directly as "yes"/"no". Reading a literal "yes" through the bid/ask
        branch would invert the side, so match the vocabulary first."""
        raw = str(o.get("outcome_side") or o.get("side") or "").lower()
        if raw in ("yes", "no"):
            return raw
        return "yes" if raw == "bid" else "no"

    def get_order(self, order_id: str) -> Optional[Order]:
        """One order by venue id, whatever its state — the executor asks for
        the final fill count once an order has left the resting book."""
        try:
            data = self._request("GET", f"{API_ROOT}/portfolio/orders/{order_id}", auth=True)
        except Exception as exc:
            log.error("kalshi get_order %s failed: %s", order_id, exc)
            return None
        o = data.get("order") if isinstance(data, dict) else None
        return self._parse_order(o) if o else None

    def get_open_orders(self) -> list[Order]:
        try:
            data = self._request(
                "GET", f"{API_ROOT}/portfolio/orders", params={"status": "resting"}, auth=True
            )
        except Exception as exc:
            log.error("kalshi get_open_orders failed: %s", exc)
            return []
        return [self._parse_order(o) for o in data.get("orders", [])]

    def _parse_order(self, o: dict) -> Order:
        if o.get("order_id") and o.get("ticker"):
            self._order_tickers[str(o["order_id"])] = str(o["ticker"])
        outcome = self._order_outcome(o)
        size = self._num(o, "initial_count_fp", "initial_count", "count_fp", "count")
        remaining = self._num(o, "remaining_count_fp", "remaining_count")
        explicit = self._num(o, "fill_count_fp", "fill_count")
        if explicit is None:
            taker = self._num(o, "taker_fill_count_fp", "taker_fill_count")
            maker = self._num(o, "maker_fill_count_fp", "maker_fill_count")
            if taker is not None or maker is not None:
                explicit = (taker or 0.0) + (maker or 0.0)
        if explicit is not None:
            filled = explicit
        elif size is not None and remaining is not None:
            filled = max(0.0, size - remaining)
        else:
            # The executor books a maker fill only when the venue reports
            # MORE filled than it already knows, so a silent 0.0 here
            # means a partially filled resting order is never booked:
            # untracked exposure in live mode. Say so loudly instead.
            filled = 0.0
            log.warning(
                "kalshi order %s: no fill count in payload (keys=%s); "
                "fills on this resting order cannot be reconciled",
                o.get("order_id"), sorted(o),
            )
        # Price of the side we are long, in that side's own terms.
        price = self._num(o, "yes_price_dollars" if outcome == "yes"
                          else "no_price_dollars")
        if price is None:
            yes_px = self._num(o, "yes_price_dollars")
            if yes_px is not None:
                price = round(1.0 - yes_px, 4)
        venue_status = str(o.get("status") or "resting").lower()
        if venue_status in ("executed", "filled"):
            status = OrderStatus.FILLED
        elif venue_status in ("canceled", "cancelled", "expired"):
            status = OrderStatus.CANCELED
        else:
            status = OrderStatus.PARTIAL if filled > 0 else OrderStatus.OPEN
        return Order(
            order_id=str(o.get("order_id", "")),
            client_id=str(o.get("client_order_id") or ""),
            exchange=Exchange.KALSHI,
            market_id=o.get("ticker", ""),
            side=Side.YES if outcome == "yes" else Side.NO,
            price=price or 0.0,
            size=size or 0.0,
            filled=filled,
            status=status,
            raw=o,
        )

    def get_positions(self) -> list[Position]:
        try:
            data = self._request("GET", f"{API_ROOT}/portfolio/positions", auth=True)
        except Exception as exc:
            log.error("kalshi get_positions failed: %s", exc)
            return []
        positions = []
        for p in data.get("market_positions", []):
            qty = p.get("position_fp") or p.get("position") or 0
            qty = float(Decimal(str(qty)))
            if qty == 0:
                continue
            # market_exposure is what the contracts cost; without it
            # Position.cost reads 0 and any PnL derived from venue state
            # would silently look like pure profit.
            exposure = self._num(p, "market_exposure_dollars", "total_traded_dollars")
            avg = round(abs(exposure) / abs(qty), 4) if exposure else 0.0
            positions.append(
                Position(
                    market_id=p.get("ticker", ""),
                    side=Side.YES if qty > 0 else Side.NO,
                    size=abs(qty),
                    avg_price=avg,
                )
            )
        return positions

    def get_balance(self) -> float:
        try:
            data = self._request("GET", f"{API_ROOT}/portfolio/balance", auth=True)
            for field, scale in (("balance_fp", 1.0), ("balance", 0.01)):
                if field in data and data[field] not in (None, ""):
                    return float(Decimal(str(data[field]))) * scale
        except Exception as exc:
            log.error("kalshi get_balance failed: %s", exc)
        return 0.0
