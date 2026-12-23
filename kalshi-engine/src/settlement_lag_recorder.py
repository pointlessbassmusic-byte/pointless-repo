"""Settlement-lag forward recorder (docs/SETTLEMENT_LAG_PREREG_2026-12-21.md). DATA ONLY.

Question: once ESPN's public scoreboard says a game is final, does the
decided winner still trade below $1 on Kalshi and on Polymarket US, for how
long and with how much displayed size?

Every ~15 s the recorder reads the ESPN NBA/NHL/NFL scoreboards and, for each
game in its last regulation period or later ("hot"), snapshots

* Kalshi: `/events/{event}` (status, result, close_time, top of book) and the
  full `/markets/{ticker}/orderbook` of both team markets. Kalshi books are two
  bid ladders: a NO bid at q is a YES ask at 1 - q.
* Polymarket US: `/v1/markets/{slug}/book` (YES = long = outcomes[0] terms,
  plus the book `state`) and `/bbo` (running `sharesTraded`).

`t0` is the first poll at which ESPN reports the game completed, and only if
the previous poll (<= 90 s earlier) saw it not completed; a game already final
when first seen gets no t0 and is excluded. After t0 the venues' settlements
are polled. Public, keyless reads only: never an order.

Team names map to the canonical names of `sportsbot/data/teams.py`; the table
is copied here because kalshi-engine never imports sportsbot. Unknown or
ambiguous -> None -> that venue skips the game.

Run:    python -m src.settlement_lag_recorder --db PATH --until 2026-12-22T06:45:00Z
Report: python -m src.settlement_lag_recorder --db PATH --report
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import re
import sqlite3
import statistics
import time
import unicodedata
from datetime import datetime, timezone
from typing import Any, Optional

log = logging.getLogger(__name__)

ESPN = "https://site.api.espn.com/apis/site/v2/sports/{}/scoreboard"
ESPN_PATHS = {"nba": "basketball/nba", "nhl": "hockey/nhl", "nfl": "football/nfl"}
KALSHI = "https://api.elections.kalshi.com/trade-api/v2"
KALSHI_SERIES = {"nba": "KXNBAGAME", "nhl": "KXNHLGAME", "nfl": "KXNFLGAME"}
PMUS = "https://gateway.polymarket.us"
PMUS_LEAGUE = {"nba": "nba", "nhl": "nhl", "nfl": "nfl"}
MONEYLINE = "SPORTS_MARKET_TYPE_MONEYLINE"
LAST_PERIOD = {"nba": 4, "nhl": 3, "nfl": 4}

KALSHI_TAKER = 0.07          # ceil-to-cent per order (sportsbot kalshi_taker_fee)
PMUS_TAKER = 0.0695          # Polymarket US API taker rate (CLAUDE.md)
KALSHI_FEE_CAP_CONTRACTS = 1000

# --------------------------------------------------------------- team tables
# Copied from sportsbot/data/teams.py (2026-12-21).
NBA = {
    "ATL": "Atlanta Hawks", "BOS": "Boston Celtics", "BKN": "Brooklyn Nets",
    "CHA": "Charlotte Hornets", "CHI": "Chicago Bulls", "CLE": "Cleveland Cavaliers",
    "DAL": "Dallas Mavericks", "DEN": "Denver Nuggets", "DET": "Detroit Pistons",
    "GSW": "Golden State Warriors", "HOU": "Houston Rockets", "IND": "Indiana Pacers",
    "LAC": "Los Angeles Clippers", "LAL": "Los Angeles Lakers", "MEM": "Memphis Grizzlies",
    "MIA": "Miami Heat", "MIL": "Milwaukee Bucks", "MIN": "Minnesota Timberwolves",
    "NOP": "New Orleans Pelicans", "NYK": "New York Knicks", "OKC": "Oklahoma City Thunder",
    "ORL": "Orlando Magic", "PHI": "Philadelphia 76ers", "PHX": "Phoenix Suns",
    "POR": "Portland Trail Blazers", "SAC": "Sacramento Kings", "SAS": "San Antonio Spurs",
    "TOR": "Toronto Raptors", "UTA": "Utah Jazz", "WAS": "Washington Wizards",
}
NBA_ALIASES = {"GS": "GSW", "NO": "NOP", "NY": "NYK", "SA": "SAS", "PHO": "PHX",
               "BRK": "BKN", "CHO": "CHA", "UTAH": "UTA", "WSH": "WAS"}
NFL = {
    "ARI": "Arizona Cardinals", "ATL": "Atlanta Falcons", "BAL": "Baltimore Ravens",
    "BUF": "Buffalo Bills", "CAR": "Carolina Panthers", "CHI": "Chicago Bears",
    "CIN": "Cincinnati Bengals", "CLE": "Cleveland Browns", "DAL": "Dallas Cowboys",
    "DEN": "Denver Broncos", "DET": "Detroit Lions", "GB": "Green Bay Packers",
    "HOU": "Houston Texans", "IND": "Indianapolis Colts", "JAX": "Jacksonville Jaguars",
    "KC": "Kansas City Chiefs", "LAC": "Los Angeles Chargers", "LAR": "Los Angeles Rams",
    "LV": "Las Vegas Raiders", "MIA": "Miami Dolphins", "MIN": "Minnesota Vikings",
    "NE": "New England Patriots", "NO": "New Orleans Saints", "NYG": "New York Giants",
    "NYJ": "New York Jets", "PHI": "Philadelphia Eagles", "PIT": "Pittsburgh Steelers",
    "SEA": "Seattle Seahawks", "SF": "San Francisco 49ers", "TB": "Tampa Bay Buccaneers",
    "TEN": "Tennessee Titans", "WAS": "Washington Commanders",
}
NFL_ALIASES = {"JAC": "JAX", "WSH": "WAS", "GNB": "GB", "KAN": "KC", "NWE": "NE",
               "NOR": "NO", "SFO": "SF", "TAM": "TB", "LVR": "LV"}
NHL = {
    "ANA": "Anaheim Ducks", "BOS": "Boston Bruins", "BUF": "Buffalo Sabres",
    "CGY": "Calgary Flames", "CAR": "Carolina Hurricanes", "CHI": "Chicago Blackhawks",
    "COL": "Colorado Avalanche", "CBJ": "Columbus Blue Jackets", "DAL": "Dallas Stars",
    "DET": "Detroit Red Wings", "EDM": "Edmonton Oilers", "FLA": "Florida Panthers",
    "LAK": "Los Angeles Kings", "MIN": "Minnesota Wild", "MTL": "Montreal Canadiens",
    "NSH": "Nashville Predators", "NJD": "New Jersey Devils", "NYI": "New York Islanders",
    "NYR": "New York Rangers", "OTT": "Ottawa Senators", "PHI": "Philadelphia Flyers",
    "PIT": "Pittsburgh Penguins", "SJS": "San Jose Sharks", "SEA": "Seattle Kraken",
    "STL": "St. Louis Blues", "TBL": "Tampa Bay Lightning", "TOR": "Toronto Maple Leafs",
    "UTA": "Utah Mammoth", "VAN": "Vancouver Canucks", "VGK": "Vegas Golden Knights",
    "WSH": "Washington Capitals", "WPG": "Winnipeg Jets",
}
NHL_ALIASES = {"LA": "LAK", "NJ": "NJD", "SJ": "SJS", "TB": "TBL", "UTAH": "UTA",
               "MON": "MTL", "WAS": "WSH", "VEG": "VGK", "CLB": "CBJ"}
TABLES = {"nba": (NBA, NBA_ALIASES), "nfl": (NFL, NFL_ALIASES), "nhl": (NHL, NHL_ALIASES)}
NAME_ALIASES = {"nba": {"la clippers": "Los Angeles Clippers"}, "nfl": {},
                "nhl": {"montreal canadiens": "Montreal Canadiens",
                        "st louis blues": "St. Louis Blues", "utah hockey club": "Utah Mammoth"}}


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9 ]", "", s.lower().replace("-", " ")).strip()


def by_code(league: str, code: str) -> Optional[str]:
    table, aliases = TABLES[league]
    c = (code or "").upper().strip()
    return table.get(aliases.get(c, c))


def canonical(league: str, text: str) -> Optional[str]:
    """Same resolution order as sportsbot's `canonical`: code, alias, full name,
    unique nickname, 'City Nickname' variant, unique bare city. Else None."""
    if league not in TABLES or not text:
        return None
    table, _ = TABLES[league]
    raw = str(text).strip()
    hit = by_code(league, raw)
    if hit and len(raw) <= 4:
        return hit
    t = _norm(raw)
    if not t:
        return None
    alias = NAME_ALIASES.get(league, {}).get(t)
    if alias:
        return alias
    full = {_norm(v): v for v in table.values()}
    if t in full:
        return full[t]
    nick = []
    for name in table.values():
        words = _norm(name).split()
        for k in (1, 2):
            if len(words) > k and t == " ".join(words[-k:]):
                nick.append(name)
                break
    if len(set(nick)) == 1:
        return nick[0]
    tail = [name for name in table.values()
            if t.endswith(_norm(name).split()[-1]) and len(t.split()) >= 2
            and _norm(name).split()[-1] in t.split()]
    if len(set(tail)) == 1 and t.split()[-1] == _norm(tail[0]).split()[-1]:
        return tail[0]
    city = [name for name in table.values()
            if _norm(name).startswith(t + " ") or _norm(name).rsplit(" ", 1)[0] == t]
    if len(set(city)) == 1:
        return city[0]
    return None


# ------------------------------------------------------------------ parsing
def _f(x: Any) -> Optional[float]:
    if isinstance(x, dict):
        x = x.get("value")
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def parse_ts(s: Any) -> Optional[float]:
    if not s:
        return None
    text = re.sub(r"(\.\d{6})\d+", r"\1", str(s).replace("Z", "+00:00"))
    try:
        d = datetime.fromisoformat(text)
    except ValueError:
        return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=timezone.utc)
    return d.timestamp()


def espn_games(payload: dict, league: str) -> list[dict]:
    """One dict per event: canonical home/away, state, completed, winner (None
    while undecided or on a tie / unmapped team), tie flag."""
    out = []
    for ev in payload.get("events") or []:
        comp = (ev.get("competitions") or [{}])[0]
        st = comp.get("status") or ev.get("status") or {}
        typ = st.get("type") or {}
        teams: dict[str, dict] = {}
        for c in comp.get("competitors") or []:
            t = c.get("team") or {}
            name = by_code(league, t.get("abbreviation") or "") or canonical(league, t.get("displayName") or "")
            teams[c.get("homeAway")] = {"name": name, "score": c.get("score"), "winner": c.get("winner")}
        home, away = teams.get("home", {}), teams.get("away", {})
        completed = bool(typ.get("completed")) and typ.get("state") == "post"
        winner, tie = None, False
        if completed:
            flags = [side for side in (home, away) if side.get("winner") is True]
            if len(flags) == 1:
                winner = flags[0].get("name")
            elif not flags:
                tie = home.get("score") is not None and home.get("score") == away.get("score")
        out.append({"league": league, "espn_id": str(ev.get("id")), "start": parse_ts(ev.get("date")),
                    "home": home.get("name"), "away": away.get("name"),
                    "home_score": home.get("score"), "away_score": away.get("score"),
                    "state": typ.get("state"), "status_name": typ.get("name"), "completed": completed,
                    "period": st.get("period") or 0, "clock": st.get("displayClock"),
                    "winner": winner, "tie": tie})
    return out


def is_hot(g: dict) -> bool:
    """In the last regulation period or later, or already completed."""
    if g["completed"]:
        return True
    return g["state"] == "in" and int(g["period"] or 0) >= LAST_PERIOD[g["league"]]


def kalshi_book(orderbook: dict) -> dict:
    """YES-terms top of one Kalshi market's book. Kalshi lists YES bids and NO
    bids; the YES ask is 1 - best NO bid, with that NO bid's size."""
    ob = orderbook.get("orderbook_fp") or orderbook.get("orderbook") or {}
    yes = [(float(p), float(s)) for p, s in (ob.get("yes_dollars") or []) if float(s) > 0]
    no = [(float(p), float(s)) for p, s in (ob.get("no_dollars") or []) if float(s) > 0]
    bid = max(yes) if yes else None
    nob = max(no) if no else None
    return {"yes_bid": bid[0] if bid else None, "yes_bid_size": bid[1] if bid else 0.0,
            "yes_ask": round(1.0 - nob[0], 4) if nob else None, "yes_ask_size": nob[1] if nob else 0.0,
            "empty": not yes and not no}


def kalshi_event_top(m: dict) -> dict:
    """YES-terms top of book from a market in an /events payload. Kalshi fills
    an absent side with bid 0.00 / ask 1.00 and size 0: those are no quote."""
    bid, ask = _f(m.get("yes_bid_dollars")), _f(m.get("yes_ask_dollars"))
    bs, asz = _f(m.get("yes_bid_size_fp")) or 0.0, _f(m.get("yes_ask_size_fp")) or 0.0
    if bid is None or bid <= 0 or bs <= 0:
        bid, bs = None, 0.0
    if ask is None or ask >= 1 or asz <= 0:
        ask, asz = None, 0.0
    return {"yes_bid": bid, "yes_bid_size": bs, "yes_ask": ask, "yes_ask_size": asz,
            "empty": bid is None and ask is None}


def kalshi_taker_fee(price: float, contracts: float) -> float:
    """Total fee for ONE order: ceil-to-cent(0.07 * C * p * (1-p))."""
    raw = KALSHI_TAKER * contracts * price * (1.0 - price)
    return math.ceil(round(raw * 100.0, 6)) / 100.0


def kalshi_net(ask: float, size: float) -> Optional[float]:
    """Net per contract buying `min(size, 1000)` contracts at `ask`, held to $1."""
    c = math.floor(min(size, KALSHI_FEE_CAP_CONTRACTS))
    if c < 1:
        return None
    return 1.0 - ask - kalshi_taker_fee(ask, c) / c


def pmus_net(ask: float) -> float:
    return 1.0 - ask - PMUS_TAKER * ask * (1.0 - ask)


def pmus_book(book: dict) -> dict:
    """YES (long) top of a Polymarket US book plus its state."""
    md = book.get("marketData") or {}
    bids = [(_f(r.get("px")), _f(r.get("qty"))) for r in md.get("bids") or []]
    offers = [(_f(r.get("px")), _f(r.get("qty"))) for r in md.get("offers") or []]
    bids = [(p, q) for p, q in bids if p is not None and q and q > 0]
    offers = [(p, q) for p, q in offers if p is not None and q and q > 0]
    b = max(bids) if bids else None
    a = min(offers) if offers else None
    return {"yes_bid": b[0] if b else None, "yes_bid_size": b[1] if b else 0.0,
            "yes_ask": a[0] if a else None, "yes_ask_size": a[1] if a else 0.0,
            "state": md.get("state"), "empty": not bids and not offers}


def pmus_winner_quote(top: dict, winner_is_long: bool) -> tuple[Optional[float], float]:
    """(price, contracts) to BUY the winner, in the winner's own terms. Long
    winner: the YES offer. Short winner: buying short at 1 - YES bid, size of
    that bid."""
    if winner_is_long:
        return top["yes_ask"], top["yes_ask_size"]
    if top["yes_bid"] is None:
        return None, 0.0
    return round(1.0 - top["yes_bid"], 4), top["yes_bid_size"]


def kalshi_event_teams(ev: dict, league: str) -> dict[str, str]:
    """canonical team -> market ticker for a two-market Kalshi game event, or {}."""
    out: dict[str, str] = {}
    for m in ev.get("markets") or []:
        code = str(m.get("ticker", "")).rsplit("-", 1)[-1]
        name = by_code(league, code)
        if not name or name in out:
            return {}
        out[name] = m["ticker"]
    return out if len(out) == 2 else {}


def pmus_market_teams(m: dict, league: str) -> Optional[tuple[str, str]]:
    """(long team, short team) canonical names for a Polymarket US moneyline."""
    if m.get("sportsMarketTypeV2") != MONEYLINE:
        return None
    sides = m.get("marketSides") or []
    names = {}
    for s in sides:
        t = s.get("team") or {}
        n = canonical(league, t.get("name") or "") or by_code(league, t.get("abbreviation") or "")
        if n is None:
            n = canonical(league, t.get("safeName") or s.get("description") or "")
        names[s.get("long")] = n
    lo, sh = names.get(True), names.get(False)
    if not lo or not sh or lo == sh:
        return None
    outcomes = m.get("outcomes")
    if isinstance(outcomes, str):
        try:
            outcomes = json.loads(outcomes)
        except ValueError:
            outcomes = None
    if outcomes and canonical(league, str(outcomes[0])) not in (lo, None):
        return None                       # outcomes[0] must be the long side
    return lo, sh


def game_key(league: str, home: str, away: str) -> str:
    return f"{league}:{away}@{home}"


# ------------------------------------------------------------------ storage
SCHEMA = """
CREATE TABLE IF NOT EXISTS espn (ts REAL, league TEXT, espn_id TEXT, home TEXT, away TEXT, state TEXT,
    status_name TEXT, completed INT, period INT, clock TEXT, home_score TEXT, away_score TEXT, winner TEXT, tie INT);
CREATE INDEX IF NOT EXISTS espn_g ON espn(espn_id, ts);
CREATE TABLE IF NOT EXISTS games (gkey TEXT PRIMARY KEY, league TEXT, espn_id TEXT, home TEXT, away TEXT,
    start REAL, t0 REAL, winner TEXT, tie INT, excluded TEXT,
    kalshi_event TEXT, kalshi_tickers TEXT, pmus_slug TEXT, pmus_long TEXT, pmus_event_slug TEXT);
CREATE TABLE IF NOT EXISTS kalshi_snap (ts REAL, gkey TEXT, ticker TEXT, team TEXT, status TEXT, result TEXT,
    close_time TEXT, yes_bid REAL, yes_bid_size REAL, yes_ask REAL, yes_ask_size REAL, empty INT,
    ev_yes_bid REAL, ev_yes_ask REAL, book TEXT);
CREATE INDEX IF NOT EXISTS ks_g ON kalshi_snap(gkey, ts);
CREATE TABLE IF NOT EXISTS pmus_snap (ts REAL, gkey TEXT, slug TEXT, state TEXT, yes_bid REAL, yes_bid_size REAL,
    yes_ask REAL, yes_ask_size REAL, empty INT, shares_traded REAL, last_px REAL, last_ts TEXT, book TEXT);
CREATE INDEX IF NOT EXISTS ps_g ON pmus_snap(gkey, ts);
CREATE TABLE IF NOT EXISTS settle (ts REAL, gkey TEXT, venue TEXT, ref TEXT, value TEXT, raw TEXT);
CREATE TABLE IF NOT EXISTS pmus_event (ts REAL, gkey TEXT, ended INT, finished TEXT, score TEXT, period TEXT,
    status TEXT, raw TEXT);
CREATE TABLE IF NOT EXISTS errors (ts REAL, where_ TEXT, msg TEXT);
"""


class Recorder:
    def __init__(self, db: str, session=None, clock=time.time, sleep=time.sleep):
        self.conn = sqlite3.connect(db)
        self.conn.executescript(SCHEMA)
        if session is None:
            import requests
            session = requests.Session()
            session.headers.update({"User-Agent": "kalshi-engine-research/1.0", "Accept": "application/json"})
        self.s = session
        self.clock, self.sleep = clock, sleep
        self.last_espn: dict[str, tuple[float, bool]] = {}
        self.kalshi_events: dict[str, dict] = {}      # gkey -> {event_ticker, tickers}
        self.pmus: dict[str, dict] = {}               # gkey -> {slug, long, event_slug}
        self.last_discovery = 0.0
        self.kalshi_pause_until = 0.0
        self.last_kalshi_call = 0.0
        self.last_settle_check: dict[tuple[str, str], float] = {}
        self.pmus_series: dict[str, str] = {}
        # resume: venue mappings already stored survive a restart (and a 429 on rediscovery)
        for gk, ev, tk, slug, plong, eslug in self.conn.execute(
                "SELECT gkey, kalshi_event, kalshi_tickers, pmus_slug, pmus_long, pmus_event_slug FROM games"):
            if ev and tk:
                self.kalshi_events[gk] = {"event": ev, "tickers": json.loads(tk)}
            if slug and plong:
                self.pmus[gk] = {"slug": slug, "long": plong, "event_slug": eslug}

    # -- http
    def _get(self, url: str, params: Optional[dict] = None, kalshi: bool = False) -> Any:
        if kalshi and self.clock() < self.kalshi_pause_until:
            raise RuntimeError("kalshi backoff")
        if kalshi:                          # space Kalshi calls: it 429s on bursts here
            gap = self.last_kalshi_call + 0.7 - time.monotonic()
            if gap > 0:
                self.sleep(gap)
            self.last_kalshi_call = time.monotonic()
        r = self.s.get(url, params=params, timeout=12)
        if r.status_code == 429:
            if kalshi:
                self.kalshi_pause_until = self.clock() + 4
            raise RuntimeError(f"429 {url}")
        if r.status_code >= 400:
            raise RuntimeError(f"{r.status_code} {url} {r.text[:200]}")
        return r.json()

    def _err(self, where: str, exc: Exception) -> None:
        log.warning("%s: %s", where, exc)
        self.conn.execute("INSERT INTO errors VALUES (?,?,?)", (self.clock(), where, str(exc)[:500]))

    # -- discovery
    def discover(self, games: list[dict]) -> None:
        wanted = {game_key(g["league"], g["home"], g["away"]): g for g in games if g["home"] and g["away"]}
        for league, series in KALSHI_SERIES.items():
            if all(gk in self.kalshi_events for gk, g in wanted.items() if g["league"] == league):
                continue
            try:
                cursor = None
                for _ in range(5):
                    params = {"series_ticker": series, "with_nested_markets": "true", "limit": 200}
                    if cursor:
                        params["cursor"] = cursor
                    data = self._get(f"{KALSHI}/events", params, kalshi=True)
                    for ev in data.get("events") or []:
                        teams = kalshi_event_teams(ev, league)
                        if not teams:
                            continue
                        for gk, g in wanted.items():
                            if g["league"] == league and set(teams) == {g["home"], g["away"]} \
                                    and gk not in self.kalshi_events and self._same_day(ev, g):
                                self.kalshi_events[gk] = {"event": ev["event_ticker"], "tickers": teams}
                    cursor = data.get("cursor")
                    if not cursor or all(gk in self.kalshi_events for gk, g in wanted.items()
                                         if g["league"] == league):
                        break
                    self.sleep(0.3)
            except Exception as exc:  # noqa: BLE001
                self._err(f"kalshi discover {series}", exc)
            self.sleep(0.3)
        try:
            if not self.pmus_series:
                for s in self._get(f"{PMUS}/v1/sports").get("sports", []):
                    if s.get("sport") in PMUS_LEAGUE.values():
                        self.pmus_series[s["sport"]] = str(s.get("series"))
            for league, code in PMUS_LEAGUE.items():
                sid = self.pmus_series.get(code)
                if not sid or all(gk in self.pmus for gk, g in wanted.items() if g["league"] == league):
                    continue
                now = datetime.fromtimestamp(self.clock(), timezone.utc)
                lo = datetime.fromtimestamp(self.clock() - 12 * 3600, timezone.utc)
                data = self._get(f"{PMUS}/v1/events", {
                    "seriesId": sid, "limit": 100,
                    "startTimeMin": lo.strftime("%Y-%m-%dT%H:%M:%SZ"),
                    "startTimeMax": datetime.fromtimestamp(now.timestamp() + 12 * 3600,
                                                           timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")})
                for ev in data.get("events") or []:
                    for m in ev.get("markets") or []:
                        pair = pmus_market_teams(m, league)
                        if not pair:
                            continue
                        for gk, g in wanted.items():
                            if g["league"] == league and set(pair) == {g["home"], g["away"]} and gk not in self.pmus:
                                st = parse_ts(m.get("gameStartTime") or ev.get("startTime"))
                                if st and g["start"] and abs(st - g["start"]) > 6 * 3600:
                                    continue
                                self.pmus[gk] = {"slug": m["slug"], "long": pair[0], "event_slug": ev.get("slug")}
        except Exception as exc:  # noqa: BLE001
            self._err("pmus discover", exc)
        for gk, g in wanted.items():
            k = self.kalshi_events.get(gk, {})
            p = self.pmus.get(gk, {})
            self.conn.execute(
                "INSERT INTO games (gkey, league, espn_id, home, away, start) VALUES (?,?,?,?,?,?) "
                "ON CONFLICT(gkey) DO NOTHING", (gk, g["league"], g["espn_id"], g["home"], g["away"], g["start"]))
            self.conn.execute(
                "UPDATE games SET kalshi_event=COALESCE(?, kalshi_event), kalshi_tickers=COALESCE(?, kalshi_tickers), "
                "pmus_slug=COALESCE(?, pmus_slug), pmus_long=COALESCE(?, pmus_long), "
                "pmus_event_slug=COALESCE(?, pmus_event_slug) WHERE gkey=?", (k.get("event"), json.dumps(k.get("tickers")) if k else None,
                                 p.get("slug"), p.get("long"), p.get("event_slug"), gk))
        self.conn.commit()
        self.last_discovery = self.clock()

    @staticmethod
    def _same_day(ev: dict, g: dict) -> bool:
        occ = [parse_ts(m.get("occurrence_datetime")) for m in ev.get("markets") or []]
        occ = [o for o in occ if o]
        if not occ or not g["start"]:
            return True
        return abs(min(occ) - g["start"]) < 10 * 3600

    # -- one cycle
    def poll_espn(self) -> list[dict]:
        games = []
        now = self.clock()
        for league, path in ESPN_PATHS.items():
            try:
                data = self._get(ESPN.format(path))
            except Exception as exc:  # noqa: BLE001
                self._err(f"espn {league}", exc)
                continue
            for g in espn_games(data, league):
                games.append(g)
                self.conn.execute("INSERT INTO espn VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                    now, league, g["espn_id"], g["home"], g["away"], g["state"], g["status_name"],
                    int(g["completed"]), int(g["period"] or 0), g["clock"], g["home_score"], g["away_score"],
                    g["winner"], int(g["tie"])))
        return games

    def update_t0(self, g: dict, now: float) -> None:
        if not g["home"] or not g["away"]:
            return
        gk = game_key(g["league"], g["home"], g["away"])
        prev = self.last_espn.get(g["espn_id"])
        if prev is None:
            # recover from the stored record after a restart
            row = self.conn.execute("SELECT ts, completed FROM espn WHERE espn_id=? AND ts<? ORDER BY ts DESC LIMIT 1",
                                    (g["espn_id"], now)).fetchone()
            prev = (row[0], bool(row[1])) if row else None
        self.last_espn[g["espn_id"]] = (now, g["completed"])
        if not g["completed"]:
            return
        row = self.conn.execute("SELECT t0, excluded, winner, tie FROM games WHERE gkey=?", (gk,)).fetchone()
        if row is not None and row[0] is not None and not row[2] and (g["winner"] or g["tie"]):
            # ESPN can flip to final one poll before it sets the winner flags
            self.conn.execute("UPDATE games SET winner=?, tie=? WHERE gkey=?", (g["winner"], int(g["tie"]), gk))
            return
        if row is None or row[0] is not None or row[1]:
            return
        if prev is not None and not prev[1] and now - prev[0] <= 90:
            self.conn.execute("UPDATE games SET t0=?, winner=?, tie=? WHERE gkey=?", (now, g["winner"], int(g["tie"]), gk))
            log.info("FINAL %s winner=%s t0=%s", gk, g["winner"], now)
        else:
            self.conn.execute("UPDATE games SET excluded='final when first seen' WHERE gkey=?", (gk,))

    def snap_kalshi(self, gk: str, now: float) -> None:
        k = self.kalshi_events.get(gk)
        if not k:
            return
        try:
            data = self._get(f"{KALSHI}/events/{k['event']}", {"with_nested_markets": "true"}, kalshi=True)
        except Exception as exc:  # noqa: BLE001
            self._err(f"kalshi event {k['event']}", exc)
            return
        ev = data.get("event") or data
        markets = {m["ticker"]: m for m in (ev.get("markets") or data.get("markets") or [])}
        with_book = now - self.last_settle_check.get((gk, "kbook"), 0) >= 60
        if with_book:
            self.last_settle_check[(gk, "kbook")] = now
        for team, ticker in k["tickers"].items():
            m = markets.get(ticker, {})
            # top of book from the event payload (one call per game: Kalshi throttles
            # this sandbox); the full orderbook at most once a minute per game
            book, raw = kalshi_event_top(m), {"src": "event"}
            if with_book:
                try:
                    self.sleep(0.4)
                    raw = self._get(f"{KALSHI}/markets/{ticker}/orderbook", kalshi=True)
                    book = kalshi_book(raw)
                except Exception as exc:  # noqa: BLE001
                    self._err(f"kalshi book {ticker}", exc)
                    raw = {"src": "event"}
            self.conn.execute("INSERT INTO kalshi_snap VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                now, gk, ticker, team, m.get("status"), m.get("result"), m.get("close_time"),
                book["yes_bid"], book["yes_bid_size"], book["yes_ask"], book["yes_ask_size"], int(book["empty"]),
                _f(m.get("yes_bid_dollars")), _f(m.get("yes_ask_dollars")), json.dumps(raw) if raw else None))
            if m.get("result"):
                self.conn.execute("INSERT INTO settle VALUES (?,?,?,?,?,?)", (
                    now, gk, "kalshi", ticker, m.get("result"),
                    json.dumps({k2: m.get(k2) for k2 in ("status", "result", "close_time", "settlement_ts",
                                                         "expiration_value", "settlement_value_dollars")})))

    def snap_pmus(self, gk: str, now: float, with_settlement: bool) -> None:
        p = self.pmus.get(gk)
        if not p:
            return
        try:
            raw = self._get(f"{PMUS}/v1/markets/{p['slug']}/book")
            top = pmus_book(raw)
            bbo = {}
            try:
                bbo = (self._get(f"{PMUS}/v1/markets/{p['slug']}/bbo") or {}).get("marketData") or {}
            except Exception as exc:  # noqa: BLE001
                self._err(f"pmus bbo {p['slug']}", exc)
            self.conn.execute("INSERT INTO pmus_snap VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                now, gk, p["slug"], top["state"], top["yes_bid"], top["yes_bid_size"], top["yes_ask"],
                top["yes_ask_size"], int(top["empty"]), _f(bbo.get("sharesTraded")), _f(bbo.get("lastTradePx")),
                (bbo.get("lastPriceSample") or {}).get("ts"), json.dumps(raw)[:20000]))
        except Exception as exc:  # noqa: BLE001
            self._err(f"pmus book {p['slug']}", exc)
        if with_settlement:
            try:
                r = self.s.get(f"{PMUS}/v1/markets/{p['slug']}/settlement", timeout=12)
                if r.status_code == 200:
                    d = r.json()
                    if isinstance(d, dict) and "settlement" in d:
                        self.conn.execute("INSERT INTO settle VALUES (?,?,?,?,?,?)", (
                            now, gk, "pmus", p["slug"], str(d["settlement"]), json.dumps(d)))
            except Exception as exc:  # noqa: BLE001
                self._err(f"pmus settle {p['slug']}", exc)

    def snap_pmus_event(self, gk: str, now: float) -> None:
        p = self.pmus.get(gk)
        if not p or not p.get("event_slug"):
            return
        try:
            d = self._get(f"{PMUS}/v1/events/slug/{p['event_slug']}")
        except Exception as exc:  # noqa: BLE001
            self._err(f"pmus event {p['event_slug']}", exc)
            return
        ev = d.get("event", d) if isinstance(d, dict) else {}
        ms = [m for m in ev.get("markets") or [] if m.get("slug") == p["slug"]]
        self.conn.execute("INSERT INTO pmus_event VALUES (?,?,?,?,?,?,?,?)", (
            now, gk, int(bool(ev.get("ended"))), ev.get("finishedTimestamp"), ev.get("score"), ev.get("period"),
            (ms[0].get("status") if ms else None),
            json.dumps({k2: ev.get(k2) for k2 in ("ended", "finishedTimestamp", "score", "period", "live")})))

    def settled(self, gk: str, venue: str) -> bool:
        return self.conn.execute("SELECT 1 FROM settle WHERE gkey=? AND venue=? LIMIT 1", (gk, venue)).fetchone() is not None

    def cycle(self, window: tuple[float, float]) -> bool:
        """One poll. Returns False when every in-window game is done."""
        now = self.clock()
        games = [g for g in self.poll_espn() if g["start"] and window[0] <= g["start"] <= window[1]]
        if now - self.last_discovery > 600 or any(
                game_key(g["league"], g["home"], g["away"]) not in self.kalshi_events for g in games if is_hot(g)
        ) and now - self.last_discovery > 120:
            self.discover(games)
        pending = False
        # post-final games first (the measure), pre-final hot games after and at most once a minute
        games.sort(key=lambda g: not g["completed"])
        for g in games:
            if not g["home"] or not g["away"]:
                continue
            self.update_t0(g, now)
            gk = game_key(g["league"], g["home"], g["away"])
            row = self.conn.execute("SELECT t0, excluded FROM games WHERE gkey=?", (gk,)).fetchone()
            t0, excluded = (row or (None, None))
            if excluded:
                continue
            if not g["completed"]:
                pending = True
                if is_hot(g) and now - self.last_settle_check.get((gk, "pre"), 0) >= 60:
                    self.last_settle_check[(gk, "pre")] = now
                    self.last_settle_check[(gk, "kbook")] = now      # pre-final: event top only
                    self.snap_kalshi(gk, now)
                    self.snap_pmus(gk, now, with_settlement=False)
                continue
            if t0 is None:
                continue
            age = now - t0
            done_k = self.settled(gk, "kalshi") or gk not in self.kalshi_events
            done_p = self.settled(gk, "pmus") or gk not in self.pmus
            if age <= 12 * 60:
                pending = True
                self.snap_kalshi(gk, now)
                self.snap_pmus(gk, now, with_settlement=age > 60)
                if age < 20 or int(age) % 120 < 16:
                    self.snap_pmus_event(gk, now)
            elif age <= 90 * 60 and not (done_k and done_p):
                pending = True
                key = (gk, "slow")
                if now - self.last_settle_check.get(key, 0) >= 60:
                    self.last_settle_check[key] = now
                    if not done_k:
                        self.snap_kalshi(gk, now)
                    if not done_p:
                        self.snap_pmus(gk, now, with_settlement=True)
                        self.snap_pmus_event(gk, now)
        self.conn.commit()
        return pending

    def run(self, until: float, window: tuple[float, float], interval: float = 15.0) -> None:
        while self.clock() < until:
            t = self.clock()
            try:
                pending = self.cycle(window)
            except Exception as exc:  # noqa: BLE001 — never die on one bad cycle
                self._err("cycle", exc)
                self.conn.commit()
                pending = True
            if not pending and self.clock() > window[0]:
                log.info("all games done")
                break
            self.sleep(max(1.0, interval - (self.clock() - t)))


TRADES_SCHEMA = """
CREATE TABLE IF NOT EXISTS kalshi_trades (trade_id TEXT PRIMARY KEY, gkey TEXT, ticker TEXT, team TEXT,
    ts REAL, yes_price REAL, count REAL, taker_side TEXT);
"""


def fetch_kalshi_trades(db: str, session=None, before: float = 900, after: float = 3600) -> int:
    """Post-hoc: Kalshi's public trade prints for each decided game's two markets
    in [t0 - before, t0 + after] (what actually executed around the final)."""
    conn = sqlite3.connect(db)
    conn.executescript(TRADES_SCHEMA)
    if session is None:
        import requests
        session = requests.Session()
    n = 0
    for gk, t0, ktk in conn.execute("SELECT gkey, t0, kalshi_tickers FROM games WHERE t0 IS NOT NULL "
                                    "AND kalshi_tickers IS NOT NULL").fetchall():
        for team, ticker in json.loads(ktk).items():
            cursor = None
            for _ in range(20):
                params = {"ticker": ticker, "limit": 1000, "min_ts": int(t0 - before), "max_ts": int(t0 + after)}
                if cursor:
                    params["cursor"] = cursor
                r = session.get(f"{KALSHI}/markets/trades", params=params, timeout=15)
                if r.status_code == 429:
                    time.sleep(5)
                    continue
                r.raise_for_status()
                d = r.json()
                for t in d.get("trades") or []:
                    conn.execute("INSERT OR IGNORE INTO kalshi_trades VALUES (?,?,?,?,?,?,?,?)", (
                        t.get("trade_id"), gk, ticker, team, parse_ts(t.get("created_time")),
                        _f(t.get("yes_price_dollars")), _f(t.get("count_fp")), t.get("taker_side")))
                    n += 1
                cursor = d.get("cursor")
                if not cursor:
                    break
                time.sleep(0.3)
            time.sleep(0.3)
    conn.commit()
    return n


def trades_after_final(conn: sqlite3.Connection) -> list[dict]:
    """Per game: Kalshi prints after t0 in the winner's frame (a print of the
    loser's market at yes p is the winner at 1 - p)."""
    try:
        conn.execute("SELECT 1 FROM kalshi_trades LIMIT 1")
    except sqlite3.OperationalError:
        return []
    out = []
    for gk, t0, winner in conn.execute("SELECT gkey, t0, winner FROM games WHERE t0 IS NOT NULL AND winner IS NOT NULL"):
        rows = conn.execute("SELECT ts, team, yes_price, count FROM kalshi_trades WHERE gkey=? ORDER BY ts",
                            (gk,)).fetchall()
        before = [r for r in rows if r[0] < t0]
        after = [r for r in rows if r[0] >= t0]
        wpx = [(r[0] - t0, r[2] if r[1] == winner else round(1 - r[2], 4), r[3]) for r in after]
        out.append({"gkey": gk, "prints_before_t0_15m": len(before),
                    "last_print_dt": (rows[-1][0] - t0) if rows else None,
                    "prints_after_t0": len(after),
                    "contracts_after_t0": sum(r[2] for r in wpx),
                    "contracts_after_t0_le98": sum(r[2] for r in wpx if r[1] <= 0.98),
                    "min_winner_px_after_t0": min((r[1] for r in wpx), default=None)})
    return out


# ------------------------------------------------------------------- report
def _at(rows: list[tuple], target: float, slack: float = 45.0) -> Optional[tuple]:
    """First row with ts in [target, target + slack]; rows sorted by ts (ts first)."""
    for r in rows:
        if r[0] >= target:
            return r if r[0] <= target + slack else None
    return None


MOMENTS = (("t0", 0), ("+30s", 30), ("+2m", 120), ("+10m", 600))


# A Kalshi row whose orderbook read failed under the first recorder version was
# stored with book NULL and empty=1: a failed read, not an empty book.
K_OK = "book IS NOT NULL"


def game_obs(conn: sqlite3.Connection) -> list[dict]:
    """One observation per (venue, game, moment) in the winner's frame."""
    out = []
    for gk, league, t0, winner, tie, ktk, slug, plong in conn.execute(
            "SELECT gkey, league, t0, winner, tie, kalshi_tickers, pmus_slug, pmus_long FROM games "
            "WHERE t0 IS NOT NULL AND (excluded IS NULL OR excluded='')"):
        if not winner:
            continue
        if ktk:
            tickers = json.loads(ktk)
            wt = tickers.get(winner)
            lt = next((t for n, t in tickers.items() if n != winner), None)
            if wt and lt:
                wrows = conn.execute("SELECT ts, status, yes_ask, yes_ask_size, empty FROM kalshi_snap "
                                     f"WHERE gkey=? AND ticker=? AND {K_OK} ORDER BY ts", (gk, wt)).fetchall()
                lrows = {r[0]: r for r in conn.execute("SELECT ts, status, yes_bid, yes_bid_size, empty FROM kalshi_snap "
                                                       f"WHERE gkey=? AND ticker=? AND {K_OK}", (gk, lt))}
                for name, off in MOMENTS:
                    r = _at(wrows, t0 + off)
                    if r is None:
                        out.append({"venue": "kalshi", "gkey": gk, "moment": name, "missing": True})
                        continue
                    lr = lrows.get(r[0])
                    is_open = r[1] == "active" and not r[4]
                    ask, size = r[2], r[3] or 0.0
                    lb = lr[2] if lr else None
                    out.append({"venue": "kalshi", "gkey": gk, "moment": name, "missing": False, "open": is_open,
                                "ask": ask, "size": size, "usd": (ask or 0) * size,
                                "net": kalshi_net(ask, size) if ask is not None else None,
                                "loser_bid": lb, "loser_bid_size": lr[3] if lr else None,
                                "dt": r[0] - t0})
        if slug:
            prows = conn.execute("SELECT ts, state, yes_bid, yes_bid_size, yes_ask, yes_ask_size, empty FROM pmus_snap "
                                 "WHERE gkey=? ORDER BY ts", (gk,)).fetchall()
            for name, off in MOMENTS:
                r = _at(prows, t0 + off)
                if r is None:
                    out.append({"venue": "pmus", "gkey": gk, "moment": name, "missing": True})
                    continue
                top = {"yes_bid": r[2], "yes_bid_size": r[3] or 0.0, "yes_ask": r[4], "yes_ask_size": r[5] or 0.0}
                ask, size = pmus_winner_quote(top, plong == winner)
                is_open = r[1] == "MARKET_STATE_OPEN" and not r[6]
                out.append({"venue": "pmus", "gkey": gk, "moment": name, "missing": False, "open": is_open,
                            "ask": ask, "size": size, "usd": (ask or 0) * size,
                            "net": pmus_net(ask) if ask is not None else None,
                            "loser_bid": round(1 - ask, 4) if ask is not None else None, "dt": r[0] - t0})
    return out


def qualifies(o: dict) -> bool:
    return (not o["missing"] and o["open"] and o["ask"] is not None and o["ask"] <= 0.98
            and o["usd"] >= 10 and (o["net"] or -1) >= 0.01)


def verdict(obs: list[dict]) -> dict:
    res = {}
    for venue in ("kalshi", "pmus"):
        prim = [o for o in obs if o["venue"] == venue and o["moment"] == "+30s" and not o["missing"]]
        q = sum(qualifies(o) for o in prim)
        n = len(prim)
        if n < 10:
            v = "INCONCLUSIVE"
        elif q >= 8 and q >= 0.5 * n:
            v = "PASS"
        elif q <= 2:
            v = "FAIL"
        else:
            v = "INCONCLUSIVE"
        res[venue] = {"observed": n, "qualifying": q, "verdict": v}
    vs = [r["verdict"] for r in res.values()]
    if "PASS" in vs:
        overall = "PASS"
    elif all(v == "FAIL" for v in vs):
        overall = "FAIL"
    else:
        overall = "INCONCLUSIVE"
    res["overall"] = overall
    return res


def _halt(rows: list[tuple], t0: float) -> dict:
    """rows: (ts, open) sorted. Last open snapshot, and the first non-open one
    after it (trading never reopened from there), both relative to t0."""
    last_open = max((ts for ts, ok in rows if ok), default=None)
    after = [ts for ts, ok in rows if not ok and (last_open is None or ts > last_open)]
    return {"last_open_dt": (last_open - t0) if last_open is not None else None,
            "halt_dt": (after[0] - t0) if after else None}


def halts(conn: sqlite3.Connection) -> list[dict]:
    out = []
    for gk, t0, ktk, slug in conn.execute("SELECT gkey, t0, kalshi_tickers, pmus_slug FROM games WHERE t0 IS NOT NULL"):
        rec = {"gkey": gk}
        if ktk:
            # the game is open while either team market is active with a quote
            rows = conn.execute(f"SELECT ts, MAX(status='active' AND empty=0) FROM kalshi_snap WHERE gkey=? AND {K_OK} "
                                "GROUP BY ts ORDER BY ts", (gk,)).fetchall()
            h = _halt(rows, t0)
            rec["kalshi_last_open_dt"], rec["kalshi_halt_dt"] = h["last_open_dt"], h["halt_dt"]
            ct = conn.execute("SELECT close_time, status FROM kalshi_snap WHERE gkey=? AND status!='active' ORDER BY ts "
                              "DESC LIMIT 1", (gk,)).fetchone()
            rec["kalshi_close_dt"] = (parse_ts(ct[0]) - t0) if ct and parse_ts(ct[0]) else None
            rec["kalshi_status_last"] = ct[1] if ct else None
        if slug:
            rows = conn.execute("SELECT ts, state='MARKET_STATE_OPEN' AND empty=0 FROM pmus_snap WHERE gkey=? ORDER BY ts",
                                (gk,)).fetchall()
            h = _halt(rows, t0)
            rec["pmus_last_open_dt"], rec["pmus_halt_dt"] = h["last_open_dt"], h["halt_dt"]
            fin = conn.execute("SELECT finished FROM pmus_event WHERE gkey=? AND finished IS NOT NULL AND finished!='' "
                               "ORDER BY ts DESC LIMIT 1", (gk,)).fetchone()
            rec["pmus_finished_dt"] = (parse_ts(fin[0]) - t0) if fin and parse_ts(fin[0]) else None
        out.append(rec)
    return out


def winner_ask_path(conn: sqlite3.Connection) -> list[dict]:
    """Context, not the bar: per venue and game, the last snapshot before t0 at
    which the winner could be bought below $1 (price, size, dt), and every
    post-t0 open snapshot with a winner ask (the lag itself, if any)."""
    out = []
    for gk, t0, winner, ktk, slug, plong in conn.execute(
            "SELECT gkey, t0, winner, kalshi_tickers, pmus_slug, pmus_long FROM games "
            "WHERE t0 IS NOT NULL AND winner IS NOT NULL"):
        if ktk:
            wt = json.loads(ktk).get(winner)
            rows = conn.execute(f"SELECT ts, status, yes_ask, yes_ask_size FROM kalshi_snap WHERE gkey=? AND ticker=? "
                                f"AND {K_OK} ORDER BY ts", (gk, wt)).fetchall()
            pre = [r for r in rows if r[0] < t0 and r[2] is not None]
            post = [r for r in rows if r[0] >= t0 and r[2] is not None and r[1] == "active"]
            out.append({"venue": "kalshi", "gkey": gk,
                        "last_pre_ask": (round(pre[-1][0] - t0), pre[-1][2], pre[-1][3]) if pre else None,
                        "pre_snaps": sum(1 for r in rows if r[0] < t0),
                        "post_asks": [(round(r[0] - t0), r[2], r[3]) for r in post]})
        if slug:
            rows = conn.execute("SELECT ts, state, yes_bid, yes_bid_size, yes_ask, yes_ask_size FROM pmus_snap "
                                "WHERE gkey=? ORDER BY ts", (gk,)).fetchall()
            q = [(r[0], r[1], *pmus_winner_quote({"yes_bid": r[2], "yes_bid_size": r[3] or 0.0, "yes_ask": r[4],
                                                  "yes_ask_size": r[5] or 0.0}, plong == winner)) for r in rows]
            pre = [r for r in q if r[0] < t0 and r[2] is not None]
            post = [r for r in q if r[0] >= t0 and r[2] is not None and r[1] == "MARKET_STATE_OPEN"]
            out.append({"venue": "pmus", "gkey": gk,
                        "last_pre_ask": (round(pre[-1][0] - t0), pre[-1][2], pre[-1][3]) if pre else None,
                        "pre_snaps": sum(1 for r in q if r[0] < t0),
                        "post_asks": [(round(r[0] - t0), r[2], r[3]) for r in post]})
    return out


def settlement_check(conn: sqlite3.Connection) -> list[dict]:
    out = []
    for gk, winner, tie, ktk, plong in conn.execute(
            "SELECT gkey, winner, tie, kalshi_tickers, pmus_long FROM games WHERE t0 IS NOT NULL"):
        rec = {"gkey": gk, "espn_winner": winner, "tie": bool(tie), "kalshi": None, "pmus": None}
        if ktk:
            tickers = json.loads(ktk)
            yes = [team for team, t in tickers.items()
                   if conn.execute("SELECT 1 FROM settle WHERE venue='kalshi' AND ref=? AND value='yes' LIMIT 1",
                                   (t,)).fetchone()]
            anyres = conn.execute("SELECT COUNT(DISTINCT ref) FROM settle WHERE venue='kalshi' AND gkey=?",
                                  (gk,)).fetchone()[0]
            rec["kalshi"] = (yes[0] if len(yes) == 1 else ("none-yes" if anyres else None))
        r = conn.execute("SELECT value FROM settle WHERE venue='pmus' AND gkey=? ORDER BY ts DESC LIMIT 1",
                         (gk,)).fetchone()
        if r and plong:
            v = float(r[0])
            rec["pmus"] = plong if v >= 0.999 else ("short" if v <= 0.001 else f"fraction {v}")
            if rec["pmus"] == "short":
                g = conn.execute("SELECT home, away FROM games WHERE gkey=?", (gk,)).fetchone()
                rec["pmus"] = g[0] if g[1] == plong else g[1]
        rec["disagree"] = [v for v in ("kalshi", "pmus") if rec[v] not in (None, winner)]
        out.append(rec)
    return out


def summary(obs: list[dict]) -> list[dict]:
    rows = []
    for venue in ("kalshi", "pmus"):
        for name, _ in MOMENTS:
            os_ = [o for o in obs if o["venue"] == venue and o["moment"] == name]
            seen = [o for o in os_ if not o["missing"]]
            opened = [o for o in seen if o["open"] and o["ask"] is not None]
            asks = [o["ask"] for o in opened]
            rows.append({
                "venue": venue, "moment": name, "games": len(os_), "observed": len(seen), "open": len(opened),
                "le99": sum(a <= 0.99 for a in asks), "le98": sum(a <= 0.98 for a in asks),
                "le97": sum(a <= 0.97 for a in asks),
                "median_ask": statistics.median(asks) if asks else None,
                "median_usd": statistics.median([o["usd"] for o in opened]) if opened else None,
                "median_net": statistics.median([o["net"] for o in opened if o["net"] is not None])
                if any(o["net"] is not None for o in opened) else None,
                "qualifying": sum(qualifies(o) for o in seen),
            })
    return rows


def report(db: str) -> dict:
    conn = sqlite3.connect(db)
    obs = game_obs(conn)
    return {"summary": summary(obs), "verdict": verdict(obs), "halts": halts(conn),
            "settlement": settlement_check(conn), "winner_ask_path": winner_ask_path(conn),
            "kalshi_trades": trades_after_final(conn), "observations": obs,
            "games": [dict(zip(("gkey", "t0", "winner", "tie", "excluded", "kalshi", "pmus"), r)) for r in conn.execute(
                "SELECT gkey, t0, winner, tie, excluded, kalshi_event, pmus_slug FROM games ORDER BY start")]}


def main(argv: Optional[list[str]] = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--db", required=True)
    ap.add_argument("--until", default="2026-12-22T06:45:00Z")
    ap.add_argument("--window-start", default="2026-12-21T23:30:00Z", help="first game start included")
    ap.add_argument("--window-end", default="2026-12-22T04:00:00Z", help="last game start included")
    ap.add_argument("--interval", type=float, default=15.0)
    ap.add_argument("--report", action="store_true")
    ap.add_argument("--trades", action="store_true", help="post-hoc: fetch Kalshi prints around each final")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    if a.trades:
        print(fetch_kalshi_trades(a.db), "prints stored")
        return
    if a.report:
        print(json.dumps(report(a.db), indent=1, default=str))
        return
    rec = Recorder(a.db)
    rec.run(parse_ts(a.until), (parse_ts(a.window_start), parse_ts(a.window_end)), a.interval)


if __name__ == "__main__":
    main()
