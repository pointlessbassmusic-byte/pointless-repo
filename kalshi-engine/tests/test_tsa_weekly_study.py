"""TSA weekly study: a day's figure is never used before it is posted (by the
rule or, later, by the archive), the model reads first prints, the quote is
the candle that ended before the decision, and the fee and taker rule follow
the pre-registration (docs/TSA_WEEKLY_PREREG_2026-12-21.md)."""
from datetime import date, datetime, timedelta, timezone

from src.tsa_weekly_study import (
    TSAData, WeeklyModel, DailyModel, et_date, et_ts, federal_holidays, horizon_time, marginal_fee,
    order_fee, parse_page, quote, rule_time, score, snapshot_record, strike_of, trades, verdict,
    weekly_forecast)


def _utc(*a):
    return datetime(*a, tzinfo=timezone.utc).timestamp()


def test_eastern_time_handles_dst_without_tzdata():
    assert et_ts(date(2026, 12, 18), 9) == _utc(2026, 12, 18, 14)       # EST
    assert et_ts(date(2026, 7, 10), 9) == _utc(2026, 7, 10, 13)         # EDT
    assert et_date(_utc(2026, 12, 21, 4, 59)) == date(2026, 12, 20)      # Sunday 23:59 ET
    assert et_date(_utc(2026, 12, 21, 5, 0)) == date(2026, 12, 21)


def test_posting_rule_is_next_non_holiday_weekday_at_nine():
    assert rule_time(date(2026, 12, 14)) == et_ts(date(2026, 12, 15), 9)   # Mon -> Tue
    assert rule_time(date(2026, 12, 17)) == et_ts(date(2026, 12, 18), 9)   # Thu -> Fri
    for d in (date(2026, 12, 18), date(2026, 12, 19), date(2026, 12, 20)):  # Fri/Sat/Sun -> Mon
        assert rule_time(d) == et_ts(date(2026, 12, 21), 9)
    assert date(2026, 11, 26) in federal_holidays(2026)                    # Thanksgiving
    assert date(2026, 12, 25) in federal_holidays(2026)
    assert rule_time(date(2026, 12, 24)) == et_ts(date(2026, 12, 28), 9)   # Christmas Friday skipped


def test_parse_page_reads_both_layouts():
    new = ('<table><tr><th>Date</th><th>Numbers</th></tr><tr><td class="c">12/17/2026</td>'
           '<td class="c">2,580,921</td></tr><tr><td>12/16/2026</td><td>2,200,528</td></tr></table>')
    assert parse_page(new) == {date(2026, 12, 17): 2580921, date(2026, 12, 16): 2200528}
    old = ('<tr><td headers="view-field-today-date-table-column">1/18/2021  </td>'
           '<td headers="view-field-2021-throughput-table-column">878,048 </td>'
           '<td headers="view-field-2020-throughput-table-column">2,298,616 </td></tr>'
           '<tr><td headers="view-field-today-date-table-column">1/19/2021  </td>'
           '<td headers="view-field-2021-throughput-table-column">  </td>'
           '<td headers="view-field-2020-throughput-table-column">2,000,000 </td></tr>')
    assert parse_page(old) == {date(2021, 1, 18): 878048}                 # the empty 2021 cell is unposted


def _final(start, end, base=2_000_000):
    out, d = {}, start
    while d <= end:
        out[d] = base + 1000 * d.weekday()
        d += timedelta(days=1)
    return out


def _snap(ts, vals):
    html = "".join(f"<tr><td>{d.month}/{d.day}/{d.year}</td><td>{v:,}</td></tr>" for d, v in vals.items())
    return snapshot_record(ts, html)


def test_a_day_is_unused_before_its_posting_time_and_first_prints_win():
    final = _final(date(2025, 1, 1), date(2026, 12, 20))
    # last year flat, this year 10% up; first prints 1% under the later revision
    for d in list(final):
        if d.year == 2026:
            final[d] = int(final[d] * 1.10)
    first = {d: int(v * 0.99) for d, v in final.items() if d.year == 2026}
    snaps = []
    for day in range(1, 21):                       # one snapshot each evening, showing what the rule posted
        ts = et_ts(date(2026, 12, day), 20)
        snaps.append(_snap(ts, {d: v for d, v in first.items() if rule_time(d) <= ts and d >= date(2026, 11, 1)}))
    tsa = TSAData(final, [s for s in snaps if s])
    thu = date(2026, 12, 17)
    assert tsa.v1[thu] == first[thu]
    # one second before Friday 09:00 ET Thursday is unknown; at 09:00 it is known
    assert not tsa.posted(thu, rule_time(thu) - 1)
    assert tsa.posted(thu, rule_time(thu))
    sunday = date(2026, 12, 20)
    f_thu = weekly_forecast(tsa, sunday, horizon_time(sunday, "H3"))
    f_fri = weekly_forecast(tsa, sunday, horizon_time(sunday, "H4"))
    f_sun = weekly_forecast(tsa, sunday, et_ts(sunday, 21, 59))
    assert f_thu[1] == 3 and f_fri[1] == 4 and f_sun[1] == 4       # weekend posts wait for Monday
    # changing Thursday's number cannot move the Thursday-morning forecast, only Friday's
    tsa2 = TSAData(final, [s for s in snaps if s])
    tsa2.v1[thu] += 700_000
    assert weekly_forecast(tsa2, sunday, horizon_time(sunday, "H3")) == f_thu
    # (+100k through the day itself, more through the YoY ratio applied to Fri-Sun)
    assert weekly_forecast(tsa2, sunday, horizon_time(sunday, "H4"))[0] > f_fri[0] + 100_000


def test_archive_can_delay_a_posting_but_never_advance_it():
    final = _final(date(2025, 1, 1), date(2026, 12, 20))
    d = date(2026, 12, 15)
    shown_late = {x: final[x] for x in final if date(2026, 12, 1) <= x <= d}
    lacking = {x: final[x] for x in final if date(2026, 12, 1) <= x < d}
    t_miss = et_ts(date(2026, 12, 16), 15)          # after the 09:00 rule, still not posted
    t_show = et_ts(date(2026, 12, 17), 1)
    tsa = TSAData(final, [_snap(t_miss, lacking), _snap(t_show, shown_late)])
    assert tsa.avail[d] == t_show and tsa.delayed >= 1
    assert not tsa.posted(d, et_ts(date(2026, 12, 16), 16))
    early = TSAData(final, [_snap(et_ts(date(2026, 12, 15), 22), shown_late)])
    assert early.avail[d] == rule_time(d) and early.early >= 1   # seen early: still the rule time


def test_kalshi_determination_delays_but_never_advances():
    final = _final(date(2025, 1, 1), date(2026, 12, 20))
    d = date(2026, 10, 12)
    late = et_ts(date(2026, 10, 13), 21, 46)
    tsa = TSAData(final, [], {d: late, date(2026, 10, 14): et_ts(date(2026, 10, 15), 8)})
    assert tsa.avail[d] == late and not tsa.posted(d, horizon_time(date(2026, 10, 18), "H1"))
    assert tsa.avail[date(2026, 10, 14)] == rule_time(date(2026, 10, 14))   # earlier: the rule stands
    assert horizon_time(date(2026, 12, 20), "H4") == et_ts(date(2026, 12, 18), 12)


def test_sigma_uses_only_weeks_that_ended_before_the_week_began():
    final = _final(date(2024, 1, 1), date(2026, 12, 20))
    tsa = TSAData(final, [])
    m = WeeklyModel(tsa)
    sunday = date(2026, 12, 20)
    base = m.sigma(sunday, "H4")
    m._resid[(sunday, "H4")] = 0.5                  # this week's own error must not enter
    m._resid[(sunday + timedelta(days=7), "H4")] = 0.5
    assert m.sigma(sunday, "H4") == base
    m._resid[(sunday - timedelta(days=7), "H4")] = 0.5
    assert m.sigma(sunday, "H4") > base


def test_daily_model_refuses_a_posted_day():
    final = _final(date(2024, 1, 1), date(2026, 12, 20))
    dm = DailyModel(TSAData(final, []))
    d = date(2026, 12, 15)
    try:
        dm.forecast(d, rule_time(d))
    except AssertionError:
        pass
    else:
        raise AssertionError("a posted day reached the daily model")


def test_quote_takes_the_candle_that_ended_before_the_decision_within_an_hour():
    c = [{"end_period_ts": 1000, "yes_bid": {"close_dollars": "0.40"}, "yes_ask": {"close_dollars": "0.45"}},
         {"end_period_ts": 4000, "yes_bid": {"close_dollars": "0.50"}, "yes_ask": {"close_dollars": "0.55"}},
         {"end_period_ts": 4300, "yes_bid": {"close_dollars": "0.90"}, "yes_ask": {"close_dollars": "0.95"}}]
    assert quote(c, 4200) == (0.50, 0.55)            # the 4300 candle has not ended yet
    assert quote(c, 9000) == (0.90, 0.95)            # no candle = no change: the last quote stands
    assert quote(c, 9000, tol=3600) == (None, None)
    assert quote(c, 900) == (None, None)             # nothing had ended yet
    assert quote([{"end_period_ts": 10, "yes_bid": {"close_dollars": "0.00"},
                   "yes_ask": {"close_dollars": "0.05"}}], 10) == (None, 0.05)


def test_fee_is_ceiled_to_the_cent_per_order():
    assert order_fee(0.50) == 0.02                   # 0.0175 -> 0.02
    assert order_fee(0.20) == 0.02                   # 0.0112 -> 0.02
    assert order_fee(0.05) == 0.01                   # 0.003325 -> 0.01
    assert order_fee(0.50, contracts=100) == 1.75
    assert abs(marginal_fee(0.50) - 0.0175) < 1e-12


def test_taker_rule_and_verdict():
    d = date(2026, 5, 3)
    rs = [("E1", d, "H4", 4, 1.0, 0.80, 0.60, 0.70),   # YES edge 0.10 -> buy at 0.70
          ("E1", d, "H4", 4, 0.0, 0.20, 0.30, 0.40),   # NO at 0.70 vs model 0.80 -> buy NO
          ("E2", d, "H4", 4, 1.0, 0.52, 0.48, 0.50)]   # no edge
    t = trades(rs)
    assert [round(x[2], 6) for x in t] == [round(1 - 0.70 - 0.02, 6)] * 2
    s = score(rs)
    assert s["trades"] == 2 and s["rows"] == 3
    assert verdict(s).startswith("INCONCLUSIVE")


def test_strike_parsing():
    assert strike_of({"floor_strike": 2400000}) == 2400000.0
    assert strike_of({"rules_primary": "If weekly average TSA airport screenings are above 2.1 million for"}) == 2.1e6
    assert strike_of({"rules_primary": "are above 2,041,682 for the week ending"}) == 2041682.0
