"""core/hedge.py: locking a sportsbook promotion with an exchange hedge."""

import pytest

from sportsbot.core.hedge import american_to_decimal, hedge
from sportsbot.exchanges.kalshi import kalshi_taker_fee


def no_fee(price, n):
    return 0.0


def test_american_to_decimal():
    assert american_to_decimal(+300) == pytest.approx(4.0)
    assert american_to_decimal(-200) == pytest.approx(1.5)
    with pytest.raises(ValueError):
        american_to_decimal(50)


def test_bonus_bet_locks_the_same_result_either_way():
    # $100 bonus bet at +300 (d 4.0); the other side costs 0.74 on the exchange
    h = hedge(100, 4.0, 0.74, no_fee)
    assert h.contracts == pytest.approx(300.0)            # N = B (d - 1)
    assert h.outcome(True) == pytest.approx(h.outcome(False))
    assert h.locked == pytest.approx(300 * 0.26)          # 78% of face before fees
    assert h.conversion == pytest.approx(0.78)


def test_the_fee_is_paid_either_way_and_only_lowers_the_lock():
    fee = lambda p, n: kalshi_taker_fee(p, n)              # noqa: E731
    free, paid = hedge(100, 4.0, 0.74, no_fee), hedge(100, 4.0, 0.74, fee)
    assert paid.contracts == free.contracts
    assert paid.fee == pytest.approx(kalshi_taker_fee(0.74, 300))
    assert paid.locked == pytest.approx(free.locked - paid.fee)
    assert abs(paid.outcome(True) - paid.outcome(False)) <= 0.01


def test_a_cash_qualifying_bet_locks_a_small_loss_at_a_fair_price():
    # S=$50 at -110 (d 1.909); the other side at a fair 0.50 and the hedge costs the vig
    h = hedge(50, american_to_decimal(-110), 0.50, no_fee, kind="cash")
    assert h.contracts == pytest.approx(round(50 * 1.909091, 2))
    assert h.outcome(True) == pytest.approx(h.outcome(False), abs=0.01)
    assert -3.0 < h.locked < 0.0


def test_bad_inputs_are_refused():
    with pytest.raises(ValueError):
        hedge(100, 4.0, 1.0, no_fee)
    with pytest.raises(ValueError):
        hedge(100, 4.0, 0.5, no_fee, kind="boost")


class _FakeMarket:
    market_id = "KXNBAGAME-26DEC10ORLCHI-ORL"


class _FakeRecorder:
    """One NBA game: Chicago (home) +276 / Orlando -340 on DraftKings; the
    Kalshi market's YES pays on Orlando, book 0.74 / 0.75."""
    def games(self, sport):
        return [{"id": "1", "start": 2000.0, "home": "Chicago Bulls", "away": "Orlando Magic",
                 "home_names": {"chicago"}, "away_names": {"orlando"}, "home_won": None}] if sport == "nba" else []

    def _json(self, url, params=None):
        return {"items": [{"provider": {"name": "DraftKings"},
                           "homeTeamOdds": {"moneyLine": 276}, "awayTeamOdds": {"moneyLine": -340}}]}

    def match(self, slot, sport, g):
        return (_FakeMarket(), False) if slot == "pm" else (None, None)   # YES = Orlando = ESPN away

    def _book(self, slot, m):
        return 0.74, 0.75


def test_scanner_hedges_each_bet_with_the_other_team_at_its_buy_price():
    from sportsbot.bot.bonus_hedge import Scanner
    rows = Scanner(recorder=_FakeRecorder(), clock=lambda: 1000.0).candidates(100, hours=1)
    by = {r["bet_on"]: r for r in rows}
    # bonus on Chicago +276: buy Orlando = the market's YES at the ask
    assert by["Chicago Bulls"]["hedge"].price == pytest.approx(0.75)
    assert by["Chicago Bulls"]["hedge"].contracts == pytest.approx(276.0)
    # bonus on Orlando -340: buy Chicago = the market's NO at 1 - bid
    assert by["Orlando Magic"]["hedge"].price == pytest.approx(0.26)
    assert rows[0]["bet_on"] == "Chicago Bulls"                       # ranked by conversion
    assert all(r["venue"] == "kalshi" for r in rows)


def test_scanner_skips_games_outside_the_window():
    from sportsbot.bot.bonus_hedge import Scanner
    assert Scanner(recorder=_FakeRecorder(), clock=lambda: 5000.0).candidates(100, hours=1) == []


def test_a_hand_placed_polymarket_us_hedge_is_charged_the_app_taker_rate():
    """Hedges are placed in the app: Polymarket US's app/web tier-1 taker
    coefficient is 0.11 (the API's flat 0.0695 does not apply)."""
    from sportsbot.bot.bonus_hedge import venue_fee
    assert venue_fee("us")(0.5, 100.0) == pytest.approx(0.11 * 100 * 0.25)
    h = hedge(100, 4.0, 0.74, venue_fee("us"))
    assert h.fee == pytest.approx(round(0.11 * 300 * 0.74 * 0.26, 2))
