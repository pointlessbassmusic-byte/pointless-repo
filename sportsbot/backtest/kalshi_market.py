"""Walk-forward backtest against REAL Kalshi prices and outcomes.

`backtest/engine.py` scores the model against outcomes: it answers "is the
model calibrated". That is not the profitability question. A model can be
well calibrated and still lose money to the price, which is exactly what a
near-efficient market does to one.

This scores the model against the PRICE it would actually have paid:

* ratings are walk-forward — each game is predicted with the model state
  built only from games that finished before it, then the model is updated,
  which is precisely how the live loop runs;
* the entry price is a real recorded quote at a chosen lead before close,
  from Kalshi's hourly candlesticks, not a mid reconstructed after the fact;
* fees come from the same `kalshi_taker_fee` the executor charges;
* settlement is the market's own result.

The headline number is CLV. PnL over a few hundred bets is mostly variance;
beating the closing line is the thing that persists.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Optional

log = logging.getLogger(__name__)

CACHE_DIR = "data/cache/kalshi_candles"
_EVENT_DATE = re.compile(r"-(\d{2})([A-Z]{3})(\d{2})")
_EVENT_START = re.compile(r"-(\d{2})([A-Z]{3})(\d{2})(\d{4})")
_MONTHS = {m: i for i, m in enumerate(
    ["JAN", "FEB", "MAR", "APR", "MAY", "JUN",
     "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], start=1)}


@dataclass
class MarketGame:
    """One settled game with the ticker whose YES pays on the home team."""
    date: datetime
    home: str
    away: str
    home_ticker: str
    close_ts: int
    home_won: bool
    start_ts: Optional[int] = None   # first pitch, from the event ticker


@dataclass
class Bet:
    date: datetime
    market: str
    side: str            # "YES" (home) or "NO" (away)
    model_prob: float    # our probability for the side taken
    entry: float
    close: float
    stake: float
    edge: float
    won: bool
    pnl: float

    @property
    def clv(self) -> float:
        """Closing-line value in probability points, signed for the side."""
        return self.close - self.entry


@dataclass
class Result:
    bets: list[Bet] = field(default_factory=list)
    considered: int = 0
    priced: int = 0
    unfilled: int = 0     # maker orders the strict fill model refused

    def summary(self) -> dict:
        n = len(self.bets)
        if not n:
            return {"bets": 0, "considered": self.considered, "priced": self.priced,
                    "unfilled": self.unfilled}
        staked = sum(b.stake for b in self.bets)
        pnl = sum(b.pnl for b in self.bets)
        clvs = [b.clv for b in self.bets]
        brier = sum((b.model_prob - (1.0 if b.won else 0.0)) ** 2
                    for b in self.bets) / n
        return {
            "considered": self.considered,
            "priced": self.priced,
            "unfilled": self.unfilled,
            "bets": n,
            "staked": round(staked, 2),
            "pnl": round(pnl, 2),
            "roi": round(pnl / staked, 4) if staked else 0.0,
            "hit_rate": round(sum(1 for b in self.bets if b.won) / n, 4),
            "mean_clv": round(sum(clvs) / n, 4),
            "clv_positive_rate": round(sum(1 for c in clvs if c > 0) / n, 4),
            "brier": round(brier, 4),
            "mean_edge": round(sum(b.edge for b in self.bets) / n, 4),
        }


def event_start_ts(event_ticker: str) -> Optional[int]:
    """First pitch from the event ticker (…-26SEP242210SDLAD = 22:10 ET).

    This matters for CLV. Kalshi's MLB markets close AFTER the game ends, so
    the last quote before close is a near-settlement price that already knows
    the result — comparing an entry against it measures whether the bet won,
    not whether it beat the closing line. The closing line is the last quote
    before first pitch.
    """
    m = _EVENT_START.search(event_ticker)
    if not m:
        return None
    yy, mon, dd, hhmm = m.groups()
    month = _MONTHS.get(mon)
    if month is None:
        return None
    try:
        # Kalshi stamps these in US Eastern; -4h covers the season (EDT).
        naive = datetime(2000 + int(yy), month, int(dd),
                         int(hhmm[:2]) % 24, int(hhmm[2:]), tzinfo=timezone.utc)
    except ValueError:
        return None
    return int(naive.timestamp()) + 4 * 3600


def event_date(event_ticker: str) -> Optional[datetime]:
    m = _EVENT_DATE.search(event_ticker)
    if not m:
        return None
    yy, mon, dd = m.groups()
    month = _MONTHS.get(mon)
    if month is None:
        return None
    try:
        return datetime(2000 + int(yy), month, int(dd), tzinfo=timezone.utc)
    except ValueError:
        return None


def _team_lookup(series: str):
    """Code -> team name for a game series (MLB's own table; NBA, NHL and
    NFL through `data.teams`). An unknown series names no team."""
    from sportsbot.core.types import Sport
    from sportsbot.data import teams
    from sportsbot.exchanges.kalshi import KALSHI_MLB_TEAMS

    if series == "KXMLBGAME":
        return KALSHI_MLB_TEAMS.get
    sport = {"KXNBAGAME": Sport.BASKETBALL, "KXNHLGAME": Sport.HOCKEY,
             "KXNFLGAME": Sport.FOOTBALL}.get(series)
    if sport is None:
        return lambda code: None
    return lambda code: teams.by_code(sport, code)


def fetch_settled_games(client, series: str = "KXMLBGAME",
                        max_pages: int = 40) -> list[MarketGame]:
    """Settled two-sided games, with the home team's ticker."""
    from sportsbot.exchanges.kalshi import (
        API_ROOT,
        OCCURRENCE_START_SERIES,
        OCCURRENCE_TO_START,
        split_mlb_event,
    )

    team_name = _team_lookup(series)

    by_event: dict[str, list[dict]] = {}
    cursor, pages = None, 0
    while pages < max_pages:
        params: dict = {"series_ticker": series, "status": "settled", "limit": 200}
        if cursor:
            params["cursor"] = cursor
        data = client._request("GET", f"{API_ROOT}/markets", params=params)
        markets = data.get("markets", [])
        for m in markets:
            ev = m.get("event_ticker")
            if ev:
                by_event.setdefault(ev, []).append(m)
        cursor = data.get("cursor")
        pages += 1
        if not cursor or not markets:
            break

    out: list[MarketGame] = []
    for ev, group in by_event.items():
        if len(group) != 2:
            continue
        codes = {m["ticker"].rsplit("-", 1)[-1] for m in group}
        split = split_mlb_event(ev, codes)
        if split is None:
            continue
        away_code, home_code = split
        home_mkt = next((m for m in group
                         if m["ticker"].rsplit("-", 1)[-1] == home_code), None)
        home_name = team_name(home_code)
        away_name = team_name(away_code)
        when = event_date(ev)
        if not home_mkt or not home_name or not away_name or when is None:
            continue
        result = str(home_mkt.get("result", "")).lower()
        if result not in ("yes", "no"):
            continue
        close = home_mkt.get("close_time")
        try:
            close_ts = int(datetime.fromisoformat(
                str(close).replace("Z", "+00:00")).timestamp())
        except (TypeError, ValueError):
            continue
        start = event_start_ts(ev)
        if start is None and series in OCCURRENCE_START_SERIES:
            # NBA/NHL/NFL tickers carry no time: occurrence_datetime is the
            # scheduled end, and minus 3.5 h runs about half an hour early.
            # Callers that need the real start re-anchor on a schedule.
            try:
                occ = datetime.fromisoformat(
                    str(home_mkt.get("occurrence_datetime")).replace("Z", "+00:00"))
                start = int((occ - OCCURRENCE_TO_START).timestamp())
            except (TypeError, ValueError):
                start = None
        out.append(MarketGame(date=when, home=home_name, away=away_name,
                              home_ticker=home_mkt["ticker"], close_ts=close_ts,
                              home_won=(result == "yes"),
                              start_ts=start))
    out.sort(key=lambda g: g.date)
    return out


def quote_at_lead(client, series: str, ticker: str, close_ts: int,
                  lead_hours: float, pause: float = 0.4,
                  start_ts: Optional[int] = None) -> Optional[tuple]:
    """(yes_bid, yes_ask, closing_mid) `lead_hours` before first pitch.

    `start_ts` is first pitch. Both the entry and the closing line are taken
    relative to it, never to `close_ts`: these markets stay open through the
    game, so a quote near close has already seen the result. Cached on disk —
    the history never changes and a season sweep is thousands of calls.
    """
    from sportsbot.exchanges.kalshi import API_ROOT

    os.makedirs(CACHE_DIR, exist_ok=True)
    path = os.path.join(CACHE_DIR, f"{ticker}.json")
    candles = None
    if os.path.exists(path):
        try:
            with open(path) as fh:
                candles = json.load(fh)
        except (OSError, ValueError):
            candles = None
    if candles is None:
        try:
            data = client._request(
                "GET", f"{API_ROOT}/series/{series}/markets/{ticker}/candlesticks",
                params={"start_ts": close_ts - 86400 * 2, "end_ts": close_ts,
                        "period_interval": 60})
            candles = data.get("candlesticks", [])
        except Exception as exc:  # noqa: BLE001 — one missing market is not fatal
            log.debug("candles failed for %s: %s", ticker, exc)
            return None
        try:
            with open(path, "w") as fh:
                json.dump(candles, fh)
        except OSError:
            pass
        time.sleep(pause)
    if not candles:
        return None

    def dollars(c: dict, side: str, field_: str) -> Optional[float]:
        try:
            return float(c[side][field_])
        except (KeyError, TypeError, ValueError):
            return None

    anchor = start_ts or close_ts
    target = anchor - lead_hours * 3600
    entry = min(candles, key=lambda c: abs(c.get("end_period_ts", 0) - target))
    if abs(entry.get("end_period_ts", 0) - target) > 3 * 3600:
        return None           # nothing quoted near the decision point
    bid = dollars(entry, "yes_bid", "close_dollars")
    ask = dollars(entry, "yes_ask", "close_dollars")
    if bid is None or ask is None or ask <= bid:
        return None

    # Closing line = the last candle ending strictly BEFORE first pitch. The
    # boundary candle is dropped on purpose: first pitch comes from the
    # ticker via an assumed Eastern offset, so a candle straddling it could
    # carry an in-play print, and an in-play price (already ~0 or ~1) does not
    # dent CLV, it destroys it.
    pre = [c for c in candles if c.get("end_period_ts", 0) < anchor]
    if not pre:
        return None
    last = pre[-1]
    cb = dollars(last, "yes_bid", "close_dollars")
    ca = dollars(last, "yes_ask", "close_dollars")
    closing = ((cb + ca) / 2.0 if cb is not None and ca is not None
               else dollars(last, "price", "close_dollars"))
    if closing is None:
        return None
    return bid, ask, closing


# ---------------------------------------------------------------- live policy
FILL_MODELS = ("pessimistic", "optimistic")


def live_policy_bet(*, ticker: str, sport, date, bid: float, ask: float,
                    closing: float, prediction, home_won: bool,
                    fee_multiplier: float, model_weight: float, slippage: float,
                    min_edge: float, kelly: float, bankroll: float,
                    max_stake: float, fill_model: str = "pessimistic",
                    max_uncertainty: float = 0.20,
                    staking=None) -> Optional["Bet"]:
    """Decide with the LIVE strategy (`bot.strategy.evaluate_market`) so the
    backtest cannot drift from what the bot would do: same blend, entry
    band, spread and uncertainty filters, fee model and sizing.

    `fill_model`:
      pessimistic — taker at the ask (`post_inside_spread=False`); every
                    intent is fillable, at the worst price.
      optimistic  — the live default, a maker one tick inside the spread,
                    ASSUMED filled at that price. An upper bound: queue and
                    adverse selection are invisible to candle data.
    A "strict" model (fill only when a later trade prints through the quote)
    needs the trade tape; see research/settle_vpin and research/lip_hist.
    """
    from sportsbot.bot.strategy import StrategyConfig, evaluate_market_verbose
    from sportsbot.core.staking import StakingConfig
    from sportsbot.core.types import BookLevel, Exchange, MarketInfo, MarketQuote, Side
    from sportsbot.exchanges.kalshi import (
        kalshi_fee_per_share,
        kalshi_maker_fee_per_share,
        kalshi_taker_fee,
    )

    if fill_model not in FILL_MODELS:
        raise ValueError(f"fill_model must be one of {FILL_MODELS}; "
                         "'strict' needs a trade tape (research/settle_vpin)")
    cfg = StrategyConfig(model_weight=model_weight, slippage_buffer=slippage,
                         post_inside_spread=(fill_model == "optimistic"),
                         max_uncertainty=max_uncertainty)
    staking = staking or StakingConfig(bankroll=bankroll, kelly_multiplier=kelly,
                                       min_edge=min_edge, min_stake=1.0,
                                       max_stake_per_market=max_stake)
    market = MarketInfo(exchange=Exchange.KALSHI, market_id=ticker, sport=sport)
    deep = 1e6   # candles carry no depth; the live depth cap cannot bind here
    quote = MarketQuote(market_id=ticker, bid=bid, ask=ask,
                        bids=[BookLevel(price=bid, size=deep)],
                        asks=[BookLevel(price=ask, size=deep)])

    def fee_fn(price, shares, market_id=None):   # noqa: ARG001
        return kalshi_fee_per_share(price, fee_multiplier) * shares

    def maker_fee_fn(price, market_id=""):        # noqa: ARG001
        return kalshi_maker_fee_per_share(ticker, fee_multiplier, price=price)

    exposure = {"total": 0.0, "by_sport": {}, "by_market": {}, "by_event": {},
                "open_positions": 0}
    intent, _why = evaluate_market_verbose(market, quote, prediction, staking, cfg,
                                           fee_fn, exposure, maker_fee_fn=maker_fee_fn)
    if intent is None:
        return None
    yes = intent.side == Side.YES
    entry, size = float(intent.price), float(intent.size)
    taker_px = ask if yes else 1.0 - bid
    if fill_model == "optimistic" and entry < taker_px - 1e-9:
        fee = kalshi_maker_fee_per_share(ticker, fee_multiplier, price=entry) * size
    else:
        fee = kalshi_taker_fee(entry, size, fee_multiplier)
    stake = size * entry
    won = home_won if yes else not home_won
    pnl = (size if won else 0.0) - stake - fee
    return Bet(date=date, market=ticker, side="YES" if yes else "NO",
               model_prob=round(float(intent.prob), 4), entry=round(entry, 4),
               close=round(closing if yes else 1.0 - closing, 4),
               stake=round(stake, 2), edge=round(float(intent.edge), 4),
               won=won, pnl=round(pnl, 2))


def _match_key(when: datetime, home: str, away: str) -> tuple:
    return (when.date(), home, away)


def run_backtest(history, games: list[MarketGame], client,
                 series: str = "KXMLBGAME",
                 lead_hours: float = 6.0,
                 min_edge: float = 0.03,
                 model_weight: float = 0.30,
                 slippage: float = 0.005,
                 kelly: float = 0.25,
                 bankroll: float = 100.0,
                 max_stake: float = 8.0,
                 home_advantage: float = 24.0,
                 prob_shrink: float = 0.8,
                 fee_multiplier: Optional[float] = None,
                 policy: str = "live",
                 fill_model: str = "pessimistic") -> Result:
    """Walk forward through `history` (MLB GameResults, chronological).

    `policy="live"` decides with the live strategy (`live_policy_bet`);
    `policy="legacy"` reproduces the pre-2026-10-08 hand-rolled taker rule
    that the dated docs were produced with.

    Every game is predicted with ratings built only from earlier games, then
    used to update them. Games that have a settled Kalshi market are priced
    at `lead_hours` before close and bet if the edge clears `min_edge`.
    """
    from sportsbot.core.staking import kelly_binary
    from sportsbot.core.types import Sport
    from sportsbot.engine.base import EventInput
    from sportsbot.engine.baseball import BaseballModel
    from sportsbot.exchanges.kalshi import fee_multiplier_at, kalshi_taker_fee

    # Charge the rate in force on each game's date (FEE_MULTIPLIER_HISTORY):
    # MLB was 1, then 0.5 from 2026-08-07, then 1 again from 2026-12-14. One
    # run-wide value (formerly today's live lookup) mispriced every game on
    # the other side of a change. An explicit `fee_multiplier` still wins.
    fixed_multiplier = fee_multiplier

    model = BaseballModel(home_advantage=home_advantage, prob_shrink=prob_shrink)
    by_key = {_match_key(g.date, g.home, g.away): g for g in games}
    res = Result()

    for g in sorted(history, key=lambda x: x.date):
        mg = by_key.get(_match_key(g.date, g.home, g.away))
        if mg is None:                      # also try the neighbouring day:
            for delta in (-1, 1):           # Kalshi tickers are ET-dated
                alt = g.date.replace(hour=12)
                alt = alt.fromtimestamp(alt.timestamp() + delta * 86400,
                                        tz=timezone.utc)
                mg = by_key.get(_match_key(alt, g.home, g.away))
                if mg is not None:
                    break
        if mg is not None:
            res.considered += 1
            fee_multiplier = (fixed_multiplier if fixed_multiplier is not None
                              else fee_multiplier_at(series, g.date))
            quote = quote_at_lead(client, series, mg.home_ticker,
                                  mg.close_ts, lead_hours,
                                  start_ts=mg.start_ts)
            if quote is not None:
                res.priced += 1
                bid, ask, closing = quote
                mid = (bid + ask) / 2.0
                # Predict BEFORE the update: ratings hold only earlier games.
                # Go through the real `predict` path so the backtest cannot
                # drift from what the live scanner computes.
                pred = model.predict(EventInput(
                    sport=Sport.BASEBALL, home=g.home, away=g.away,
                    start_time=g.date,
                    context={"home_sp": g.home_sp, "away_sp": g.away_sp},
                ))
                p_home = pred.prob_yes
                if policy == "live":
                    bet = live_policy_bet(
                        ticker=mg.home_ticker, sport=Sport.BASEBALL, date=g.date,
                        bid=bid, ask=ask, closing=closing, prediction=pred,
                        home_won=mg.home_won, fee_multiplier=fee_multiplier,
                        model_weight=model_weight, slippage=slippage,
                        min_edge=min_edge, kelly=kelly, bankroll=bankroll,
                        max_stake=max_stake, fill_model=fill_model)
                    if bet is not None:
                        res.bets.append(bet)
                    model.update_result(g)
                    continue
                q = (1.0 - model_weight) * mid + model_weight * p_home

                yes_fee = kalshi_taker_fee(ask, 1.0, fee_multiplier)
                no_fee = kalshi_taker_fee(1.0 - bid, 1.0, fee_multiplier)
                yes_edge = q - ask - yes_fee - slippage
                no_edge = (1.0 - q) - (1.0 - bid) - no_fee - slippage

                side, prob, entry, edge, close_px = (
                    ("YES", q, ask, yes_edge, closing) if yes_edge >= no_edge
                    else ("NO", 1.0 - q, 1.0 - bid, no_edge, 1.0 - closing))
                if edge >= min_edge and 0.0 < entry < 1.0:
                    frac = kelly_binary(prob, entry) * kelly
                    stake = min(max_stake, bankroll * max(0.0, frac))
                    if stake >= 1.0:
                        won = mg.home_won if side == "YES" else not mg.home_won
                        size = stake / entry
                        fee = kalshi_taker_fee(entry, size, fee_multiplier)
                        pnl = (size - stake - fee) if won else -(stake + fee)
                        res.bets.append(Bet(
                            date=g.date, market=mg.home_ticker, side=side,
                            model_prob=prob, entry=round(entry, 4),
                            close=round(close_px, 4), stake=round(stake, 2),
                            edge=round(edge, 4), won=won, pnl=round(pnl, 2)))
        model.update_result(g)
    return res


# ---------------------------------------------------------------- tennis
# Kalshi tennis tickers carry a date but no start time, and the market's
# `occurrence_datetime` is a scheduled slot the match often finishes BEFORE
# (a quarter of settled markets in a 400-market sample). Settlement is
# reliable to the minute, and a best-of-three rarely exceeds three hours, so
# "three hours before settlement" is the pre-match anchor: conservative for
# almost every match, and for the rare four-hour one it lands early in play
# where the price has barely moved rather than at the settlement print.
TENNIS_PRE_MATCH_MARGIN_H = 3.0
TENNIS_SERIES = ("KXATPMATCH", "KXWTAMATCH")


def fetch_settled_tennis(client, series=TENNIS_SERIES,
                         max_pages: int = 25) -> list[MarketGame]:
    """Settled two-sided tennis matches, one MarketGame per event.

    Both markets in an event are complements, so one side's candles price
    both. The side priced is the alphabetically first player — arbitrary but
    deterministic, which is what a repeatable backtest needs. `home` is that
    player, `away` the opponent, `home_won` whether that market settled YES.
    """
    from datetime import datetime as _dt

    from sportsbot.data.tennis_data import normalize_player
    from sportsbot.exchanges.kalshi import API_ROOT

    out: list[MarketGame] = []
    for ser in series:
        by_event: dict[str, list[dict]] = {}
        cursor, pages = None, 0
        while pages < max_pages:
            params: dict = {"series_ticker": ser, "status": "settled", "limit": 200}
            if cursor:
                params["cursor"] = cursor
            data = client._request("GET", f"{API_ROOT}/markets", params=params)
            markets = data.get("markets", [])
            for m in markets:
                ev = m.get("event_ticker")
                if ev:
                    by_event.setdefault(ev, []).append(m)
            cursor = data.get("cursor")
            pages += 1
            if not cursor or not markets:
                break

        for ev, group in by_event.items():
            if len(group) != 2:
                continue
            results = {str(m.get("result", "")).lower() for m in group}
            if results != {"yes", "no"}:
                continue
            names = [normalize_player(m.get("yes_sub_title") or "") for m in group]
            if not all(names) or names[0] == names[1]:
                continue
            first = min(range(2), key=lambda i: names[i])
            mkt = group[first]
            when = event_date(ev)
            try:
                settle = int(_dt.fromisoformat(
                    str(mkt.get("settlement_ts")).replace("Z", "+00:00")).timestamp())
                close_ts = int(_dt.fromisoformat(
                    str(mkt.get("close_time")).replace("Z", "+00:00")).timestamp())
            except (TypeError, ValueError):
                continue
            if when is None:
                continue
            out.append(MarketGame(
                date=when, home=names[first], away=names[1 - first],
                home_ticker=mkt["ticker"], close_ts=close_ts,
                home_won=(str(mkt.get("result")).lower() == "yes"),
                start_ts=settle - int(TENNIS_PRE_MATCH_MARGIN_H * 3600)))
    out.sort(key=lambda g: g.date)
    return out


def run_tennis_backtest(history, games: list[MarketGame], client,
                        lead_hours: float = 6.0,
                        min_edge: float = 0.03,
                        model_weight: float = 0.30,
                        slippage: float = 0.005,
                        kelly: float = 0.25,
                        bankroll: float = 100.0,
                        max_stake: float = 8.0,
                        surface_weight: float = 0.5,
                        min_matches: int = 10,
                        max_uncertainty: float = 0.20,
                        policy: str = "live",
                        fill_model: str = "pessimistic") -> Result:
    """Walk forward through tennis `history` (MatchResults, day-granular).

    `policy` / `fill_model`: as in `run_backtest`.

    Dates come from tickers with no time of day, so matches are batched by
    day: every match on a date is predicted with the model as it stood at the
    end of the previous date, and only then are that day's results applied.
    Nothing from a day can inform a prediction on the same day.
    """
    from sportsbot.core.staking import kelly_binary
    from sportsbot.core.types import Sport
    from sportsbot.engine.base import EventInput
    from sportsbot.engine.tennis import TennisModel
    from sportsbot.exchanges.kalshi import kalshi_taker_fee, series_of

    model = TennisModel(surface_weight=surface_weight, min_matches=min_matches)
    by_key = {(g.date.date(), frozenset((g.home, g.away))): g for g in games}
    res = Result()
    fee_mult: dict[str, float] = {}

    def mult(ticker: str) -> float:
        ser = series_of(ticker)
        if ser not in fee_mult:
            try:
                fee_mult[ser] = client.fee_multiplier(ticker)
            except Exception:  # noqa: BLE001 — offline: tennis is 1.0
                fee_mult[ser] = 1.0
        return fee_mult[ser]

    by_day: dict = {}
    for m in history:
        by_day.setdefault(m.date.date(), []).append(m)

    for day in sorted(by_day):
        todays = by_day[day]
        # --- predict every match of the day with yesterday's model --------
        for m in todays:
            mg = by_key.get((day, frozenset((m.winner, m.loser))))
            if mg is None:
                continue
            res.considered += 1
            quote = quote_at_lead(client, series_of(mg.home_ticker), mg.home_ticker,
                                  mg.close_ts, lead_hours, start_ts=mg.start_ts)
            if quote is None:
                continue
            res.priced += 1
            bid, ask, closing = quote
            mid = (bid + ask) / 2.0
            pred = model.predict(EventInput(sport=Sport.TENNIS, home=mg.home,
                                            away=mg.away, best_of=3))
            if pred.uncertainty > max_uncertainty:
                continue          # the live scanner would not price this one
            if policy == "live":
                bet = live_policy_bet(
                    ticker=mg.home_ticker, sport=Sport.TENNIS, date=mg.date,
                    bid=bid, ask=ask, closing=closing, prediction=pred,
                    home_won=mg.home_won, fee_multiplier=mult(mg.home_ticker),
                    model_weight=model_weight, slippage=slippage, min_edge=min_edge,
                    kelly=kelly, bankroll=bankroll, max_stake=max_stake,
                    fill_model=fill_model, max_uncertainty=max_uncertainty)
                if bet is not None:
                    res.bets.append(bet)
                continue
            q = (1.0 - model_weight) * mid + model_weight * pred.prob_yes
            fm = mult(mg.home_ticker)
            yes_fee = kalshi_taker_fee(ask, 1.0, fm)
            no_fee = kalshi_taker_fee(1.0 - bid, 1.0, fm)
            yes_edge = q - ask - yes_fee - slippage
            no_edge = (1.0 - q) - (1.0 - bid) - no_fee - slippage
            side, prob, entry, edge, close_px = (
                ("YES", q, ask, yes_edge, closing) if yes_edge >= no_edge
                else ("NO", 1.0 - q, 1.0 - bid, no_edge, 1.0 - closing))
            if edge >= min_edge and 0.0 < entry < 1.0:
                frac = kelly_binary(prob, entry) * kelly
                stake = min(max_stake, bankroll * max(0.0, frac))
                if stake >= 1.0:
                    won = mg.home_won if side == "YES" else not mg.home_won
                    size = stake / entry
                    fee = kalshi_taker_fee(entry, size, fm)
                    pnl = (size - stake - fee) if won else -(stake + fee)
                    res.bets.append(Bet(
                        date=mg.date, market=mg.home_ticker, side=side,
                        model_prob=prob, entry=round(entry, 4),
                        close=round(close_px, 4), stake=round(stake, 2),
                        edge=round(edge, 4), won=won, pnl=round(pnl, 2)))
        # --- then, and only then, learn from the day --------------------
        for m in todays:
            model.update_result(m.winner, m.loser, surface="", when=m.date)
    return res
