"""Weekly gas study: the AAA model only sees figures published before the
decision, quotes come from candles that ENDED by the decision, and the taker
rule and per-order ceil fee follow the pre-registration."""
from datetime import date, datetime, timedelta, timezone

from src.gas_weekly_study import (aaa_model, eia_model, fee_marginal, fee_order, known_through,
                                  parse_fred, prob_above, quote_at, rows_weekly, score, target_date,
                                  trades, verdict)


def _ts(y, mo, d, h, mi=0):
    return datetime(y, mo, d, h, mi, tzinfo=timezone.utc).timestamp()


def _values(n, start=date(2026, 4, 1), step=0.01):
    return {start + timedelta(days=i): 4.0 + step * i for i in range(n)}


def test_target_date_parses_every_ticker_shape():
    assert target_date("KXAAAGASW-26DEC14") == date(2026, 12, 14)
    assert target_date("KXAAAGASW-26MAR16TH") == date(2026, 3, 16)
    assert target_date("GAS-22JUN13") == date(2022, 6, 13)
    assert target_date("AAAGASD-23SEP18-US") == date(2023, 9, 18)
    assert target_date("junk") is None


def test_known_through_is_conservative_eastern_standard_noon():
    # close Mon 2026-12-14 04:59Z; close - 2 h = Sun 21:59 EST -> Sunday known
    close = _ts(2026, 12, 14, 4, 59)
    assert known_through(close - 2 * 3600) == date(2026, 12, 13)
    assert known_through(close - 74 * 3600) == date(2026, 12, 10)    # Thursday
    assert known_through(close - 122 * 3600) == date(2026, 12, 8)    # Tuesday
    # 16:00Z = 11:00 EST: today's figure not yet counted
    assert known_through(_ts(2026, 12, 10, 16)) == date(2026, 12, 9)
    assert known_through(_ts(2026, 12, 10, 17)) == date(2026, 12, 10)
    # summer close 03:59Z (EDT): close - 2 h still lands on Sunday
    assert known_through(_ts(2026, 6, 15, 3, 59) - 2 * 3600) == date(2026, 6, 14)


def test_aaa_model_uses_only_values_through_last_and_scales_drift():
    v = _values(60)
    last = date(2026, 5, 20)
    prev, mu, sigma = aaa_model(v, last, 4)
    assert prev == v[last] and abs(mu - 0.04) < 1e-12 and sigma == 0.002
    # a value after `last` cannot move the forecast
    v2 = dict(v)
    v2[last + timedelta(days=1)] = 9.0
    v2[last + timedelta(days=3)] = 0.5
    assert aaa_model(v2, last, 4) == (prev, mu, sigma)
    # zero-drift variant
    assert aaa_model(v, last, 4, drift=False)[1] == 0.0
    # too little history: first drift at day 5, residual base needs day 5 -> 20 residuals at day 5+h+19
    assert aaa_model(v, date(2026, 4, 1) + timedelta(days=5 + 6 + 18), 6) is None
    assert aaa_model(v, date(2026, 4, 1) + timedelta(days=5 + 6 + 19), 6) is not None
    assert aaa_model(v, date(2026, 7, 30), 1) is None          # last not in data


def test_aaa_model_sigma_is_the_h_day_residual_sd():
    import random
    rnd = random.Random(1)
    v, x = {}, 4.0
    for i in range(120):
        x += rnd.gauss(0, 0.02)
        v[date(2026, 1, 1) + timedelta(days=i)] = x
    _, _, s1 = aaa_model(v, date(2026, 4, 30), 1)
    _, _, s6 = aaa_model(v, date(2026, 4, 30), 6)
    assert s6 > 1.5 * s1


def test_prob_above_is_centred():
    assert abs(prob_above(4.04, 4.04, 0.01) - 0.5) < 1e-12
    assert prob_above(4.00, 4.04, 0.01) > 0.99


def test_quote_uses_only_candles_ended_by_the_decision():
    c = [{"end_period_ts": 1000, "yes_bid": {"close_dollars": "0.40"}, "yes_ask": {"close_dollars": "0.45"}},
         {"end_period_ts": 4600, "yes_bid": {"close_dollars": "0.50"}, "yes_ask": {"close_dollars": "0.55"}}]
    assert quote_at(c, 4600) == (0.50, 0.55)
    assert quote_at(c, 4599) == (0.40, 0.45)       # never the candle that ends after tau
    assert quote_at(c, 4000) == (0.40, 0.45)
    assert quote_at(c, 9000) == (None, None)       # stale beyond an hour


def test_fee_is_ceiled_per_order_and_marginal_is_not():
    assert fee_order(0.50) == 0.02                 # 0.0175 -> 2c
    assert fee_order(0.20) == 0.02                 # 0.0112 -> 2c
    assert fee_order(0.97) == 0.01                 # 0.0020 -> 1c
    assert fee_order(0.50, 100) == 1.75
    assert abs(fee_marginal(0.50) - 0.0175) < 1e-12


def test_taker_rule_nets_the_ceil_fee():
    rs = [("E1", date(2026, 5, 4), "H1", 1.0, 0.80, 0.60, 0.70),   # YES at 0.70
          ("E1", date(2026, 5, 4), "H4", 0.0, 0.20, 0.30, 0.40),   # NO at 0.70
          ("E2", date(2026, 5, 11), "H6", 1.0, 0.52, 0.48, 0.50)]  # no edge
    t = trades(rs)
    assert [round(x[3], 6) for x in t] == [round(1 - 0.70 - 0.02, 6)] * 2
    s = score(rs)
    assert s["trades"] == 2 and s["rows"] == 3 and s["events"] == 2
    assert verdict(s).startswith("INCONCLUSIVE")


def _q(end, b, a):
    return [{"end_period_ts": end, "yes_bid": {"close_dollars": b}, "yes_ask": {"close_dollars": a}}]


def test_rows_weekly_horizons_and_no_lookahead():
    v = _values(80)
    T = date(2026, 6, 15)                      # a Monday
    close = _ts(2026, 6, 15, 3, 59)
    ev = {"event_ticker": "KXAAAGASW-26JUN15", "close": close, "markets": [
        {"strike": v[T] - 0.005, "type": "greater", "result": "yes",
         "candles": _q(close - 2 * 3600 - 60, "0.60", "0.65") + _q(close - 74 * 3600, "0.50", "0.55")
         + _q(close - 122 * 3600, "0.40", "0.45")},
        {"strike": v[T] + 1.0, "type": "greater", "result": "no", "candles": _q(close - 7200, "0.00", "0.01")}]}
    r = rows_weekly([ev], v)
    assert sorted(x[2] for x in r) == ["H1", "H4", "H6"]
    asks = {x[2]: x[6] for x in r}
    assert asks == {"H1": 0.65, "H4": 0.55, "H6": 0.45}
    # model centre for H6 is Tuesday's value + 6 days of drift
    h6 = [x for x in r if x[2] == "H6"][0]
    assert abs(h6[4] - prob_above(v[T] - 0.005, v[T - timedelta(days=6)] + 0.06, 0.002)) < 1e-12
    # corrupting the target and later values cannot change any probability
    v2 = dict(v)
    for d in list(v2):
        if d >= T - timedelta(days=0):
            v2[d] = 0.0
    assert [x[4] for x in rows_weekly([ev], v2)] == [x[4] for x in r]


def test_eia_model_uses_released_weeks_only():
    s = {date(2026, 1, 5) + timedelta(weeks=i): 3.0 + 0.01 * i for i in range(30)}
    D = date(2026, 1, 5) + timedelta(weeks=25)
    prev, mu, sigma = eia_model(s, D)
    assert prev == s[D - timedelta(days=7)] and abs(mu - 0.01) < 1e-12 and sigma == 0.002
    s2 = dict(s)
    s2[D] = 99.0
    assert eia_model(s2, D) == (prev, mu, sigma)
    s3 = {d: x for d, x in s.items() if d != D - timedelta(days=7)}
    assert eia_model(s3, D) is None            # last week not released / missing


def test_parse_fred():
    txt = "observation_date,GASALLCOVW\n2023-09-18,3.811\n2023-09-25,.\n"
    assert parse_fred(txt) == {date(2023, 9, 18): 3.811}


def test_holiday_tuesday_event_never_sees_its_own_monday_survey():
    from src.gas_weekly_study import eia_model
    s = {date(2021, 8, 2) + timedelta(weeks=i): 3.0 + 0.01 * i for i in range(12)}
    # GAS-21OCT12 (Tuesday ticker): the Oct 11 survey it settles on is dated before it
    assert eia_model(s, date(2021, 10, 12)) is None


def test_strike_ticker_and_rules_must_agree_on_untyped_markets():
    from src.gas_weekly_study import _strike
    rule = 'gasoline "All Grades - Conventional Areas" according to the EIA is strictly greater than $%s on'
    assert _strike({"ticker": "GAS-21AUG30-A3.15", "rules_primary": rule % "3.15"}) == 3.15
    assert _strike({"ticker": "GAS-21AUG30-A3.11", "rules_primary": rule % "3.15"}) is None
    assert _strike({"ticker": "KXAAAGASW-26DEC14-3.2200", "floor_strike": 3.22, "strike_type": "greater"}) == 3.22
