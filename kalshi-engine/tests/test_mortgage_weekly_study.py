"""Mortgage weekly study: no reference value is used before its publication
time, the model only sees prior PMMS weeks, the book is the candle ENDED by
the decision, and the taker fee is what Kalshi charges on a 1-lot order."""
from datetime import date, timedelta

from src.mortgage_weekly_study import (
    Reference, decision_times, delta_x, et_to_ts, fee_charged, fee_marginal, forecast, map_release,
    model_prob, next_business_day, quote, release_instant, results_agree, score, survey_window, trades,
    ts_to_et,
    usable_from,
)


def test_et_clock_handles_dst():
    assert ts_to_et(et_to_ts(date(2026, 7, 16), 12.0)) == (date(2026, 7, 16), 12.0)
    assert ts_to_et(et_to_ts(date(2026, 12, 17), 12.0)) == (date(2026, 12, 17), 12.0)
    # 12:00 ET is 16:00Z in July (EDT) and 17:00Z in December (EST)
    assert et_to_ts(date(2026, 7, 16), 12.0) % 86400 == 16 * 3600
    assert et_to_ts(date(2026, 12, 17), 12.0) % 86400 == 17 * 3600


def test_publication_waits_for_the_next_business_day():
    # Friday's value: Monday; Wednesday before Thanksgiving: Friday; Christmas Eve: the 28th
    assert next_business_day(date(2026, 12, 18)) == date(2026, 12, 21)
    assert next_business_day(date(2026, 11, 25)) == date(2026, 11, 27)
    assert next_business_day(date(2026, 12, 24)) == date(2026, 12, 28)
    assert usable_from(date(2026, 12, 16), 9.0) == et_to_ts(date(2026, 12, 17), 9.0)


def test_no_reference_value_before_its_publication():
    obs = {date(2026, 12, 14): 7.00, date(2026, 12, 15): 7.10, date(2026, 12, 16): 7.30}
    ref = Reference(obs, 9.0)
    window = survey_window(date(2026, 12, 17))
    assert window == [date(2026, 12, 14), date(2026, 12, 15), date(2026, 12, 16)]
    thu_0859 = et_to_ts(date(2026, 12, 17), 8.99)
    thu_0900 = et_to_ts(date(2026, 12, 17), 9.0)
    # Wednesday's 7.30 is invisible a minute before 09:00 Thursday
    assert ref.window_mean(window, thu_0859) == 7.05
    assert abs(ref.window_mean(window, thu_0900) - 7.1333333) < 1e-6
    # Monday morning of the window: nothing in it is out yet -> latest published value
    ref2 = Reference({date(2026, 12, 11): 6.9, **obs}, 9.0)
    assert ref2.window_mean(window, et_to_ts(date(2026, 12, 14), 12.0)) is None
    assert ref2.latest(et_to_ts(date(2026, 12, 14), 12.0)) == 6.9
    assert ref2.latest(et_to_ts(date(2026, 12, 14), 8.0)) is None   # Friday's is out Monday 09:00


def test_future_reference_and_pmms_values_cannot_move_a_forecast():
    start = date(2023, 1, 5)
    releases = [start + timedelta(weeks=i) for i in range(70)]
    pmms = {d: 6.0 + 0.01 * (i % 7) for i, d in enumerate(releases)}
    daily = {}
    d = releases[0] - timedelta(days=10)
    while d <= releases[-1] + timedelta(days=10):
        if d.weekday() < 5:
            daily[d] = 6.0 + 0.003 * ((d.toordinal() * 7) % 11)
        d += timedelta(days=1)
    rd = releases[60]
    at, _ = decision_times(rd, release_instant(rd) + 3600)
    base = forecast(pmms, Reference(daily, 9.0), rd, at)
    assert base is not None
    # the Wednesday before release is out at 09:00 Thursday; T is 11:00 -> used.
    # Thursday's own value and everything later is not.
    later_daily = dict(daily)
    for k in daily:
        if k >= rd:
            later_daily[k] = 99.0
    later_pmms = dict(pmms)
    for k in pmms:
        if k >= rd:
            later_pmms[k] = 99.0 if k > rd else pmms[k]
    assert forecast(later_pmms, Reference(later_daily, 9.0), rd, at) == base
    # this week's PMMS itself is never an input (only its predecessors)
    bumped = dict(pmms)
    bumped[rd] = 42.0
    assert forecast(bumped, Reference(daily, 9.0), rd, at) == base


def test_delta_x_uses_current_and_prior_windows():
    releases = [date(2026, 12, 10), date(2026, 12, 17)]
    obs = {date(2026, 12, 7): 7.0, date(2026, 12, 8): 7.0, date(2026, 12, 9): 7.0,
           date(2026, 12, 14): 7.2, date(2026, 12, 15): 7.4, date(2026, 12, 16): 9.9}
    ref = Reference(obs, 9.0)
    at = et_to_ts(date(2026, 12, 16), 12.0)            # Wednesday noon: Mon + Tue out
    assert abs(delta_x(ref, releases, 1, at) - 0.3) < 1e-12


def test_release_time_and_decision_cap():
    assert ts_to_et(release_instant(date(2022, 12, 8)))[1] == 10.0
    assert ts_to_et(release_instant(date(2022, 12, 15)))[1] == 12.0
    rd = date(2021, 8, 5)
    close = et_to_ts(date(2021, 8, 4), 20.0)             # closed Wednesday evening
    t1, t2 = decision_times(rd, close)
    assert t1 == close and t2 == close - 86400
    assert map_release(close, [date(2021, 7, 29), rd, date(2021, 8, 12)]) == rd


def test_quote_takes_the_latest_candle_ended_by_the_decision():
    c = [{"end_period_ts": 1000, "yes_bid": {"close_dollars": "0.40"}, "yes_ask": {"close_dollars": "0.45"}},
         {"end_period_ts": 4600, "yes_bid": {"close_dollars": "0.50"}, "yes_ask": {"close_dollars": "0.55"}}]
    assert quote(c, 4000) == (0.40, 0.45)                # the 4600 candle has not ended
    assert quote(c, 4600) == (0.50, 0.55)
    assert quote(c, 4600 + 6 * 3600 + 1) == (None, None)  # older than 6 h
    c0 = [{"end_period_ts": 1000, "yes_bid": {"close_dollars": "0.00"}, "yes_ask": {"close_dollars": "0.02"}}]
    assert quote(c0, 1000) == (None, 0.02)               # no bid: one-sided


def test_model_prob_counts_a_print_at_the_strike_as_no():
    assert model_prob(7.10, 7.10, 0.05) < 0.5            # PMMS 7.10 does not settle "above 7.10"
    assert abs(model_prob(7.10, 7.105, 0.05) - 0.5) < 1e-12


def test_fee_is_ceiled_to_the_cent_per_one_contract_order():
    assert fee_charged(0.50) == 0.02                     # 0.0175 -> 0.02
    assert fee_charged(0.10) == 0.01                     # 0.0063 -> 0.01
    assert fee_charged(0.82) == 0.02 and fee_charged(0.83) == 0.01
    assert abs(fee_marginal(0.50) - 0.0175) < 1e-12


def test_taker_rule_and_net():
    d = date(2023, 5, 4)
    rs = [("E1", d, 1.0, 0.80, 0.60, 0.70),     # YES at 0.70: net 1 - 0.70 - 0.02
          ("E1", d, 0.0, 0.20, 0.30, 0.40),     # NO at 0.70: net 1 - 0.70 - 0.02
          ("E2", d, 1.0, 0.52, 0.48, 0.50)]     # no edge
    t = trades(rs)
    assert [round(x[2], 6) for x in t] == [0.28, 0.28]
    s = score(rs)
    assert s["trades"] == 2 and s["rows"] == 3 and s["events"] == 2


def test_results_agree_with_the_fred_print():
    ms = [{"ticker": "KX30YMORTW-26DEC17-T7.14", "result": "yes"},
          {"ticker": "KX30YMORTW-26DEC17-T7.15", "result": "no"}]
    assert results_agree(ms, 7.15)
    assert not results_agree(ms, 7.14)
