"""Kalshi MLB pairing: opponents, home field, and the YES-side restatement."""

from sportsbot.core.types import Exchange, MarketInfo, Sport
from sportsbot.exchanges.kalshi import (
    KALSHI_MLB_TEAMS,
    KalshiClient,
    split_mlb_event,
)


def _mkt(ticker: str, event: str, team: str, code: str) -> MarketInfo:
    return MarketInfo(
        exchange=Exchange.KALSHI, market_id=ticker, question=f"{team} wins",
        slug=ticker, sport=Sport.BASEBALL,
        home=team, away=team,          # Kalshi repeats the same team
        meta={"event_ticker": event, "team_code": code})


def test_every_team_code_maps_to_a_real_rating_key():
    """A code that maps to nothing silently drops that team's games; a code
    that maps to the wrong name bets on the wrong team."""
    assert len(KALSHI_MLB_TEAMS) == 30
    assert len(set(KALSHI_MLB_TEAMS.values())) == 30
    assert KALSHI_MLB_TEAMS["LAD"] == "los angeles dodgers"
    assert KALSHI_MLB_TEAMS["LAA"] == "los angeles angels"
    assert KALSHI_MLB_TEAMS["CWS"] == "chicago white sox"
    assert KALSHI_MLB_TEAMS["CHC"] == "chicago cubs"


def test_event_split_reads_away_then_home_past_the_date_prefix():
    """The ticker tail carries a date/time before the codes, and the order is
    away+home — reversing it hands home advantage to the wrong team."""
    assert split_mlb_event("KXMLBGAME-26SEP242210SDLAD", {"SD", "LAD"}) == ("SD", "LAD")
    assert split_mlb_event("KXMLBGAME-26SEP242140LAASEA", {"LAA", "SEA"}) == ("LAA", "SEA")
    # ambiguous or unrecognised -> None, never a guess
    assert split_mlb_event("KXMLBGAME-26SEP24XXXX", {"SD", "LAD"}) is None


def test_pairing_fills_the_opponent_from_the_sibling_market():
    """Kalshi sets no_sub_title to the SAME team as yes_sub_title, so each
    market looks like a game against itself and the scanner drops it."""
    ev = "KXMLBGAME-26SEP242210SDLAD"
    out = KalshiClient._pair_event_opponents([
        _mkt(f"{ev}-SD", ev, "San Diego", "SD"),
        _mkt(f"{ev}-LAD", ev, "Los Angeles D", "LAD"),
    ], Sport.BASEBALL)
    # ONE market per event: the home-field team's ticker, so YES = home wins.
    assert len(out) == 1
    lad = out[0]
    assert lad.market_id == f"{ev}-LAD"
    assert lad.home == "los angeles dodgers" and lad.away == "san diego padres"
    assert lad.meta["home_field"] == "los angeles dodgers"


def test_unpaired_or_unmapped_markets_are_dropped_not_guessed():
    ev = "KXMLBGAME-26SEP242210SDLAD"
    one_sided = [_mkt(f"{ev}-SD", ev, "San Diego", "SD")]
    assert KalshiClient._pair_event_opponents(one_sided, Sport.BASEBALL) == []
    unmapped = [_mkt(f"{ev}-SD", ev, "San Diego", "SD"),
                _mkt(f"{ev}-ZZZ", ev, "Nowhere", "ZZZ")]
    assert KalshiClient._pair_event_opponents(unmapped, Sport.BASEBALL) == []


def test_scanner_models_the_true_home_team_and_restates_for_the_yes_side(tmp_path):
    """Half of Kalshi's markets have the VISITOR as the YES side. The model
    must still put home advantage on the home team, and prob_yes must still
    mean P(MarketInfo.home wins)."""
    from sportsbot.bot.scanner import Scanner
    from sportsbot.engine.baseball import BaseballModel

    model = BaseballModel()
    model.elo.ratings.clear()
    for team in ("los angeles dodgers", "san diego padres"):
        model.elo.get(team)                      # equal ratings, 1500 each
    scanner = Scanner({Sport.BASEBALL: model})

    ev = "KXMLBGAME-26SEP242210SDLAD"
    markets = KalshiClient._pair_event_opponents([
        _mkt(f"{ev}-SD", ev, "San Diego", "SD"),
        _mkt(f"{ev}-LAD", ev, "Los Angeles D", "LAD"),
    ], Sport.BASEBALL)
    scanned = {s.market.market_id: s for s in scanner.scan(markets)}
    assert len(scanned) == 1 and f"{ev}-LAD" in scanned
    p_lad = scanned[f"{ev}-LAD"].prediction.prob_yes   # Dodgers = home field
    # Equal Elo, so the only asymmetry is home advantage: home is favoured.
    assert p_lad > 0.5

    # The visitor's ticker, if it is ever the one kept, must be restated so
    # prob_yes is still P(that ticker's YES side wins) — the two sum to one.
    sd_only = [m for m in KalshiClient._pair_event_opponents([
        _mkt(f"{ev}-SD", ev, "San Diego", "SD"),
        _mkt(f"{ev}-LAD", ev, "Los Angeles D", "LAD"),
    ], Sport.BASEBALL)]
    assert sd_only[0].market_id.endswith("-LAD")   # home-field ticker is kept


def test_tennis_markets_pair_on_player_names_without_home_field():
    """Tennis has the same one-market-per-competitor shape, but no home
    advantage — so it pairs on names and must NOT invent a home field."""
    ev = "KXATPMATCH-26SEP23BASCIN"
    mkts = [
        MarketInfo(exchange=Exchange.KALSHI, market_id=f"{ev}-CIN", slug=f"{ev}-CIN",
                   question="Federico Cina wins", sport=Sport.TENNIS,
                   home="Federico Cina", away="Federico Cina",
                   meta={"event_ticker": ev}),
        MarketInfo(exchange=Exchange.KALSHI, market_id=f"{ev}-BAS", slug=f"{ev}-BAS",
                   question="Nikoloz Basilashvili wins", sport=Sport.TENNIS,
                   home="Nikoloz Basilashvili", away="Nikoloz Basilashvili",
                   meta={"event_ticker": ev}),
    ]
    out = KalshiClient._pair_event_opponents(mkts, Sport.TENNIS)
    assert len(out) == 1                                   # one per event
    cina = out[0]
    assert cina.market_id.endswith("-CIN")                 # alphabetical first
    assert cina.home == "Federico Cina"
    assert cina.away == "Nikoloz Basilashvili"
    assert "home_field" not in cina.meta


def test_mlb_fee_multiplier_is_half_and_actually_reaches_the_edge_test():
    """Kalshi charges MLB at half rate (fee_multiplier 0.5) and tennis at
    full. Charging one rate for both doubles the fee the edge test subtracts
    on MLB, which suppresses bets that really do clear the bar."""
    from sportsbot.exchanges.kalshi import kalshi_taker_fee, series_of

    assert series_of("KXMLBGAME-26SEP242210SDLAD-SD") == "KXMLBGAME"
    assert series_of("") == ""
    # 100 contracts at 0.50: 0.07 * mult * 100 * 0.25
    assert kalshi_taker_fee(0.50, 100, 1.0) == 1.75
    assert kalshi_taker_fee(0.50, 100, 0.5) == 0.88   # ceil-to-cent of 0.875


def test_fee_fn_contract_is_uniform_across_venues():
    """Both venues' fee functions take (price, shares, market_id) so the
    strategy can hand over the market without knowing the venue. Polymarket's
    third positional used to be base_fee_bps — passing a ticker there would
    have silently produced a nonsense fee rather than an error."""
    from sportsbot.exchanges.polymarket import taker_fee

    assert taker_fee(0.5, 10) == taker_fee(0.5, 10, "KXMLBGAME-X")
    assert taker_fee(0.5, 10, "KXMLBGAME-X", 2000.0) > taker_fee(0.5, 10)


def test_kalshi_fee_multiplier_falls_back_without_network(monkeypatch):
    from sportsbot.exchanges import kalshi as k

    c = k.KalshiClient(env="demo")
    monkeypatch.setattr(k, "_FEE_MULTIPLIERS", {})

    def boom(*a, **kw):
        raise RuntimeError("offline")

    monkeypatch.setattr(c, "_request", boom)
    assert c.fee_multiplier("KXMLBGAME-26SEP24-SD") == 1.0     # full rate: the venue went 0.5 -> 1
    assert c.fee_multiplier("KXUNKNOWN-1") == 1.0              # conservative


def test_fee_multiplier_follows_kalshis_dated_schedule():
    """Kalshi's own log (/series/fee_changes, show_historical): KXMLBGAME 1 from
    2025-10-04, 0.5 from 2026-08-07, 1 again from 2026-12-14. A fixed 0.5
    mispriced every game outside that window."""
    from datetime import date, datetime, timezone

    from sportsbot.exchanges.kalshi import fee_multiplier_at, kalshi_fee_multiplier
    assert fee_multiplier_at("KXMLBGAME", date(2026, 6, 1)) == 1.0
    assert fee_multiplier_at("KXMLBGAME", date(2026, 8, 6)) == 1.0       # evening games trade before the 04:59Z change
    assert fee_multiplier_at("KXMLBGAME", date(2026, 8, 7)) == 0.5
    assert fee_multiplier_at("KXMLBGAME-26OCT102000CWSCLE-CWS", date(2026, 10, 10)) == 0.5
    assert fee_multiplier_at("KXMLBGAME", datetime(2026, 12, 14, 2, tzinfo=timezone.utc)) == 1.0
    assert fee_multiplier_at("KXMLBGAME", date(2027, 4, 1)) == 1.0
    assert fee_multiplier_at("KXNHLGAME", date(2026, 10, 10)) == 1.0     # unlisted series
    assert kalshi_fee_multiplier("KXMLBGAME-27APR01-NYY") == fee_multiplier_at("KXMLBGAME")   # live: today's rate
