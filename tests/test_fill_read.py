"""The registered read of a live maker test (mandel/live/fill_read.py): the arithmetic, and the rules of T-967's
amendments 3 and 3a. Every row here is made up; no account data."""

import csv
import io
import json
import math

from sportsbot.sleeves import fill_read as F

BASE = 1797900300 - 1797900300 % 900          # a window boundary on 2026-12-22


def _row(i, fill=True, px=0.50, m60=0.52, result=1, n=2, close=None, streak=3, fee=0.0, side="no", market=None, m5=None, m300=None):
    """One live order of the registered arm, in its own window unless `close` is given. Mids are of the side bought."""
    close = BASE + 900 * (i + 1) if close is None else close
    r = dict(order_id=f"o{i:04d}", mode="live", arm="T-967", status="filled" if fill else "done",
             market=market or f"KXBTC15M-{i}", window_close=close, side=side, limit_price=px, order_time=close - 890,
             result=result, streak=streak)
    if fill:
        r.update(venue_fill_time=close - 880 + (i % 7) * 0.1, fill_size=n, fill_price=px, fee_usd=fee, mid_frame="side_bought",
                 mid_5s=px if m5 is None else m5, offset_5s=5.0, mid_60s=m60, offset_60s=60.0,
                 mid_300s=({1: 0.9, 0: 0.1}.get(result, m60) if m300 is None else m300), offset_300s=300.0)
    return r


def _good(n=150, **kw):
    return [_row(i, m60=0.55 + 0.01 * (i % 2), result=i % 2, **kw) for i in range(n)]


# ---------------------------------------------------------------------------------------------- the arithmetic

def test_clustered_mean_matches_a_hand_computation():
    got = F.clustered_mean([("A", 2, 2.0), ("A", 1, -1.0), ("B", 1, 4.0)])
    mean = (2 * 2.0 + 1 * -1.0 + 1 * 4.0) / 4
    var = 2 / 1 * ((3.0 - mean * 3.0) ** 2 + (4.0 - mean * 1.0) ** 2) / 4 ** 2
    assert math.isclose(got["mean"], mean) and math.isclose(got["se"], math.sqrt(var)) and got["clusters"] == 2
    assert math.isclose(got["t"], mean / math.sqrt(var))


def test_one_cluster_has_no_standard_error():
    got = F.clustered_mean([("A", 1, 1.0)] * 20)
    assert got["mean"] == 1.0 and got["se"] is None and got["t"] is None


def test_no_verdict_before_the_registered_count():
    out = F.read(_good(149))
    assert out["stage"] == "interim" and out["verdict"] is None and "frozen" not in out
    assert out["all"]["filled_orders"] == 149 and "149 of 150" in out["note"]


def test_the_interim_output_has_no_test_statistic():
    out = F.read([_row(i, m60=0.55 + 0.01 * (i % 2), streak=3 + i % 3) for i in range(40)])
    text = json.dumps(out)
    assert out["stage"] == "interim" and '"t"' not in text and '"se"' not in text and "win_rate" not in out
    assert out["all"]["markout_60s_c"]["mean"] == 5.5 and out["all"]["clusters"] == 40 and set(out["by_streak"]) == {"3", "4", "5+"}
    assert out["all"]["contracts"] == 80 and out["all"]["realised_usd"] == 40.0


def test_the_read_passes_and_everything_registered_is_inside_one_frozen_block():
    good = [_row(i, m60=0.52 + 0.01 * (i % 3), result=i % 2, px=0.48, streak=3 + (i % 3)) for i in range(150)]
    out = F.read(good)
    assert out["stage"] == "final" and out["verdict"] == "PASS"
    first = out["first"]
    assert first["markout_60s_c"]["mean"] > 0 and first["markout_60s_c"]["t"] >= 2.0 and first["markout_60s_c"]["clusters"] == 150
    assert set(first["by_streak"]) == {"3", "4", "5+"} and first["fill_share"]["share"] == 1.0 and first["win_rate"]["filled_n"] == 150
    assert "markout_5s_c" in first and "markout_300s_c" in first and first["settle_profit_c"]["floor_ok"]
    assert "t" not in json.dumps(first["by_streak"]) or '"t"' not in json.dumps(first["by_streak"])
    # 300 disastrous fills afterwards leave every registered number where it was
    bad = [_row(200 + i, m60=0.10, result=0, px=0.48, streak=3 + (i % 3)) for i in range(300)]
    again = F.read(good + bad)
    assert again["verdict"] == "PASS" and again["first"] == out["first"] and again["frozen"] == out["frozen"]
    assert again["after_the_read"]["filled_orders"] == 300 and "all" not in again
    assert len(out["frozen"]["order_ids"]) == 150 and len(out["frozen"]["hash"]) == 64


def test_a_positive_markout_fails_when_settlement_loses_more_than_a_cent():
    rows = [_row(i, m60=0.53 + 0.01 * (i % 2), result=(1 if i % 5 == 0 else 0), px=0.50, m300=(0.9 if i % 5 == 0 else 0.1)) for i in range(150)]
    out = F.read(rows)
    assert out["first"]["markout_60s_c"]["t"] >= 2.0 and out["first"]["settle_profit_c"]["per_contract"]["mean"] < -1.0
    assert out["verdict"] == "FAIL"


def test_both_settlement_means_must_clear_the_floor():
    # cheap fills hold more contracts and win; dear fills lose: per contract passes, per order does not
    rows = []
    for i in range(150):
        if i % 2:
            rows.append(_row(i, px=0.40, n=2.5, m60=0.45, result=(1 if i % 50 < 22 else 0)))
        else:
            rows.append(_row(i, px=0.60, n=1.66, m60=0.65, result=(1 if i % 50 < 26 else 0)))
    for r in rows:
        r["mid_300s"] = 0.9 if r["result"] else 0.1
    s = F.read(rows)["first"]["settle_profit_c"]
    assert s["per_contract"]["mean"] >= -1.0 and s["per_order"]["mean"] < -1.0 and not s["floor_ok"]
    assert F.read(rows)["verdict"] == "FAIL"


def test_fee_and_size_enter_settlement_profit(tmp_path):
    rows = [_row(i, px=0.40, n=4, fee=0.02, result=1, m60=0.45 + 0.01 * (i % 2)) for i in range(150)]
    for r in rows:
        r["mid_300s"] = 0.9
    for r in rows[:10]:                           # ten losers, so that the frame check has both groups to compare
        r["result"], r["mid_300s"] = 0, 0.1
    p = tmp_path / "rows.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    out = F.read(F.load(str(p)))
    per = (140 * (0.60 - 0.005) + 10 * (-0.40 - 0.005)) / 150 * 100
    assert math.isclose(out["first"]["settle_profit_c"]["per_contract"]["mean"], round(per, 3))
    assert out["realised_usd"] == round(140 * (4 * 0.60 - 0.02) + 10 * (4 * -0.40 - 0.02), 2)


# ------------------------------------------------------------------------------------- decision on unrounded values

def test_a_t_of_1_996_is_not_2():
    def rows_for(b):
        return [_row(i, px=0.50, m60=0.50 + (0.02 if i < 100 else b), result=i % 2, m300=(0.9 if i % 2 else 0.1)) for i in range(150)]

    def raw_t(rows):
        return F.clustered_mean((r["window_close"], r["fill_size"], r["mid_60s"] - r["fill_price"]) for r in rows)["t"]

    lo, hi = -0.03, -0.02
    for _ in range(80):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if raw_t(rows_for(mid)) < 1.9975 else (lo, mid)
    rows = rows_for(lo)
    assert 1.995 < raw_t(rows) < 2.0
    out = F.read(rows)
    assert out["first"]["markout_60s_c"]["t"] == 2.0 and out["verdict"] == "FAIL"


def test_settlement_of_minus_1_0004c_is_below_the_floor_and_exactly_minus_1c_is_not():
    rows = [dict(r, fill_price=0.500004, limit_price=0.500004) for r in _good(fee=0.02)]      # 75 wins of 150, 1c of fee a contract
    assert F.read(rows)["first"]["settle_profit_c"]["per_contract"]["mean"] == -1.0 and F.read(rows)["verdict"] == "FAIL"
    assert F.read(_good(fee=0.02))["verdict"] == "PASS"


# ---------------------------------------------------------------------------------------- spelling, and its limits

def test_times_in_any_spelling_and_nothing_else():
    assert F._epoch(1797901230) == 1797901230.0 and F._epoch("1797901230.5") == 1797901230.5
    assert F._epoch(1797901230500) == 1797901230.5                       # milliseconds, by magnitude
    assert F._epoch("2026-12-22T01:00:00Z") == F._epoch("2026-12-22T01:00:00.0000000+00:00") == F._epoch("2026-12-21T20:00:00-05:00")
    assert F._epoch("2026-12-22T01:00:00") == F._epoch("2026-12-22T01:00:00Z")
    assert F._epoch("soon") is None and F._epoch(20261222) is None and F._epoch(1797901230500000) is None and F._epoch(True) is None


def test_one_window_spelled_five_ways_is_one_cluster():
    close = BASE + 900
    iso = F._epoch(close)
    from datetime import datetime, timezone
    z = datetime.fromtimestamp(iso, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    spellings = [close, float(close), str(close), z, z.replace("Z", "+00:00")]
    rows = [_row(i, close=close, market=f"KX{c}15M-A") for i, c in enumerate("ABCDE")]
    for r, s in zip(rows, spellings):
        r["window_close"] = s
    assert F.read(rows)["all"]["clusters"] == 1


def _three_coins_fifty_windows(close_key="window_close"):
    rows = []
    for w in range(50):
        m60 = 0.555 if w % 2 == 0 else 0.465
        for k, coin in enumerate(("BTC", "ETH", "SOL")):
            r = _row(w * 3 + k, market=f"KX{coin}15M-{w}", close=BASE + 900 * (w + 1), m60=m60, result=w % 2, px=0.50,
                     m300=(0.9 if w % 2 else 0.1))
            r[close_key] = r.pop("window_close")
            rows.append(r)
    return rows


def test_a_row_without_window_close_blocks_the_verdict_instead_of_clustering_by_ticker():
    right = F.read(_three_coins_fifty_windows())
    assert right["first"]["markout_60s_c"]["clusters"] == 50 and right["first"]["markout_60s_c"]["t"] < 2.0 and right["verdict"] == "FAIL"
    wrong = F.read(_three_coins_fifty_windows(close_key="close_time"))
    assert wrong["verdict"] is None and wrong["blocks"]["filled_orders_that_cannot_be_ordered"] == 150


def test_a_close_that_is_not_on_a_quarter_hour_is_not_a_close():
    rows = _good()
    rows[3]["window_close"] = rows[3]["venue_fill_time"]
    out = F.read(rows)
    assert out["verdict"] is None and out["unreadable_fills"]["window_close_unreadable"] == 1


def test_the_producers_own_shape_is_read_through_the_column_map(tmp_path):
    rows = []
    for i in range(150):
        close = BASE + 900 * (i + 1)
        side = "no" if i % 2 else "yes"
        won = i % 4 < 2
        yes300 = (0.9 if won else 0.1) if side == "yes" else (0.1 if won else 0.9)
        book = [dict(t_rel=k + 0.02, yes_bid=0.50, no_bid=0.48) for k in (4, 5, 6)]
        book += [dict(t_rel=60.3, yes_bid=(0.54 if side == "yes" else 0.42), no_bid=(0.44 if side == "yes" else 0.56))]
        book += [dict(t_rel=299.6, yes_bid=round(yes300 - 0.01, 2), no_bid=round(1 - yes300 - 0.01, 2))]
        rows.append(dict(client_id=f"c15-l-KXBTC15M-{i}", ts=close - 890.5, mode="live", arm="T-967", market=f"KXBTC15M-{i}", grp="KXBTC15M",
                         side=side, purpose="entry", price=0.50, size=2.0, filled=2.0, fill_price=0.50, fee=0.0, status="filled",
                         order_id=f"v{i:04d}", poll_interval_s=1.0, seen_gap_s=1.0, marks=book,
                         raw=json.dumps({"window_close": close, "streak": 3 + i % 2, "direction": "yes",
                                         "fills": [{"t": close - 880.25, "size": 1.0}, {"t": close - 879.2, "size": 1.0}]}),
                         position={"opened": close - 880.25, "how": "settled " + (side if won else ("yes" if side == "no" else "no")),
                                   "raw": {"fee": 0.0}}))
    p = tmp_path / "orders.json"
    p.write_text(json.dumps(rows, indent=1))
    out = F.read(F.load(str(p)))
    assert out["verdict"] == "PASS" and out["blocks"] == {}
    assert out["first"]["markout_60s_c"]["mean"] == 6.0 and out["first"]["contracts"] == 300 and out["first"]["win_rate"]["filled"] == round(76 / 150, 4)
    assert out["first"]["fill_times_from_the_venue"] == 0


def test_a_csv_with_text_booleans_and_a_bom_reads_the_same(tmp_path):
    rows = [dict(r, result=bool(r["result"]), exclude="False") for r in _good()]
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=list(rows[0]))
    w.writeheader()
    w.writerows(rows)
    p = tmp_path / "rows.csv"
    p.write_text(buf.getvalue(), encoding="utf-8-sig")
    out = F.read(F.load(str(p)))
    assert out["verdict"] == "PASS" and out["excluded"]["orders"] == 0 and out["first"] == F.read(_good())["first"]


def test_a_line_that_cannot_be_read_is_counted_and_blocks(tmp_path):
    p = tmp_path / "rows.jsonl"
    p.write_text("\n".join(json.dumps(r) for r in _good())[:-25])
    out = F.read(F.load(str(p)))
    assert out["verdict"] is None and out["not_orders"]["unplaced_rows"] == {"line_not_readable": 1}


# ------------------------------------------------------------------------------------------- which rows are orders

def test_paper_rows_and_other_arms_are_in_no_registered_number():
    live = _good(100)
    paper = [dict(_row(200 + i), mode="paper") for i in range(50)]
    wide = [dict(_row(300 + i), arm="wide") for i in range(50)]
    out = F.read(live + paper + wide)
    assert out["stage"] == "interim" and out["orders"]["filled"] == 100
    assert out["not_orders"]["paper_rows"] == 50 and out["not_orders"]["other_arm_rows"] == {"wide": 50} and out["blocks"] == {}


def test_a_row_with_no_readable_mode_or_arm_blocks_the_verdict():
    for key in ("mode", "arm"):
        rows = _good(151)
        del rows[150][key]
        out = F.read(rows)
        assert out["verdict"] is None and out["blocks"] == {f"{key}_unreadable": 1}


def test_an_order_that_appears_in_several_rows_is_one_order():
    rows = []
    for i in range(75):
        first = dict(_row(i, m60=0.55), result="", status="resting")
        rows += [first, dict(first, result=1, status="filled"), dict(first, result=1, status="filled")]
    out = F.read(rows)
    assert out["orders"]["accepted"] == 75 and out["all"]["filled_orders"] == 75 and out["stage"] == "interim"
    assert out["all"]["settled_orders"] == 75 and out["blocks"] == {}


def test_a_resting_snapshot_followed_by_the_filled_one_keeps_the_fill_and_its_marks():
    rows = []
    for r in _good():
        rows += [dict(_row(int(r["order_id"][1:]), fill=False), status="resting", result=""), r]
    out = F.read(rows)
    assert out["verdict"] == "PASS" and out["first"] == F.read(_good())["first"] and out["orders"]["accepted"] == 150


def test_a_cumulative_fill_is_the_last_value_not_the_sum_and_empty_ids_never_merge():
    a = dict(_row(1), fill_size=1.0)
    b = dict(_row(1), fill_size=2.08)
    r1 = dict(_row(2, fill=False), order_id=None, status="rejected")
    r2 = dict(_row(3, fill=False), order_id="", status="rejected")
    out = F.read([a, b, r1, r2])
    assert out["all"]["contracts"] == 2.08 and out["orders"]["accepted"] == 1 and out["orders"]["rejected"] == 2


def test_two_rows_of_one_order_that_disagree_block_the_verdict():
    rows = _good()
    rows.append(dict(rows[5], fill_price=0.45, limit_price=0.45))
    out = F.read(rows)
    assert out["verdict"] is None and out["unreadable_fills"]["rows_conflict"] == 1


def test_an_excluded_row_is_not_an_order_and_not_a_fill():
    good = _good(149)
    bug = dict(_row(500, m60=0.10, result=0), exclude=True, exclude_reason="restart_duplicate")
    out = F.read(good + [bug])
    assert out["orders"]["accepted"] == 149 and out["all"]["filled_orders"] == 149 and out["stage"] == "interim"
    assert out["excluded"] == dict(orders=1, filled_orders=1, by_reason={"restart_duplicate": 1}, contracts=2, realised_usd=-1.0)
    assert out["realised_usd_with_excluded"] == round(out["realised_usd"] - 1.0, 2)
    text = dict(bug, exclude="False", exclude_reason="")
    assert F.read(good + [text])["orders"]["filled"] == 150
    for bad in (dict(bug, exclude_reason="looked bad"), dict(bug, exclude="maybe")):
        assert F.read(good + [bad])["blocks"]


def test_a_second_filled_order_on_one_market_blocks_until_it_is_flagged():
    rows = _good()
    twin = dict(_row(7, m60=0.56, result=1), order_id="twin")
    out = F.read(rows + [twin])
    assert out["verdict"] is None and out["blocks"]["second_position_unflagged"] == 1
    flagged = dict(twin, exclude="true", exclude_reason="second_position")
    assert F.read(rows + [flagged])["verdict"] == "PASS"


def test_unfilled_rejected_and_resting_orders_and_the_fill_share():
    rows = _good() + [_row(200 + i, fill=False, result=1, close=BASE + 900 * (i + 1), market=f"KXETH15M-{i}") for i in range(30)]
    rows += [dict(_row(300, fill=False), status="rejected", order_id=None), dict(_row(301, fill=False), status="resting")]
    late = dict(_row(400, fill=False, result=0))
    late["order_time"] = BASE + 900 * 500
    out = F.read(rows + [late])
    assert out["orders"] == dict(accepted=182, filled=150, ended=181, resting=1, rejected=1)
    assert out["first"]["fill_share"] == dict(filled=150, ended_orders=180, share=round(150 / 180, 4))
    assert out["first"]["win_rate"]["unfilled"] == 1.0 and out["first"]["win_rate"]["unfilled_n"] == 30


def test_a_filled_row_the_scorer_cannot_read_is_not_an_unfilled_order():
    rows = _good(5)
    b1 = _row(6, result=0)
    b1["fill_size"] = ""
    b2 = _row(7, result=0)
    b2["fill_price"] = "52c"
    out = F.read(rows + [b1, b2])
    assert out["orders"]["filled"] == 7 and out["unreadable_fills"] == {"fill_size_unreadable": 1, "fill_price_unreadable": 1}
    assert out["all"]["filled_orders"] == 5 and out["blocks"]


# ------------------------------------------------------------------------------------------------ units and frame

def _blocked(rows, reason):
    out = F.read(rows)
    return out["verdict"] is None and reason in out["blocks"]


def test_values_in_the_wrong_unit_are_refused_not_converted():
    assert _blocked([_row(i, px=0.50, m60=52 + (i % 2), result=i % 2) for i in range(150)], "mark_unreadable")
    assert _blocked([dict(r, result=(0.5 if i % 2 else 2)) for i, r in enumerate(_good())], "result_unreadable")
    assert _blocked([dict(r, fill_price=50, limit_price=50) for r in _good()], "fill_price_unreadable")
    assert _blocked([dict(r, fee_usd=2) for r in _good()], "fee_out_of_range")
    assert _blocked([dict(r, limit_price=0.48, fill_price=0.52) for r in _good()], "fill_above_limit")


def test_a_whole_cent_fee_on_a_tiny_fill_is_accepted():
    rows = _good()
    rows[0].update(fill_size=0.01, fee_usd=0.01, result=1)
    assert F.read(rows)["blocks"] == {}


def test_a_missing_fee_is_never_zero():
    rows = _good()
    for r in rows:
        r["fee"] = r.pop("fee_usd")                 # the producer's order column, which it never updates
    assert _blocked(rows, "fee_unreadable")
    assert _blocked([dict(r, fee_usd="$0.01") for r in _good()], "fee_unreadable")
    both = [dict(r, fee_usd=0.0, position={"raw": {"fee": 0.01}}) for r in _good()]
    assert _blocked(both, "fee_unreadable")


def test_a_venue_result_string_is_not_read_as_unsettled_for_ever():
    rows = [dict(r, result=("yes" if i % 2 else "no")) for i, r in enumerate(_good())]
    assert _blocked(rows, "result_unreadable")
    named = [dict(r, result="", market_result=("no" if i % 2 else "yes")) for i, r in enumerate(_good())]
    assert F.read(named)["first"] == F.read(_good())["first"]
    assert _blocked([dict(r, market_result="yes") for r in _good()], "result_unreadable")


def test_a_yes_frame_mid_on_no_purchases_is_caught_not_scored():
    def rows(frame_right):
        out = []
        for i in range(150):
            no_mid_60 = 0.45 if i % 3 else 0.47
            won = 1 if i % 2 else 0
            no_300 = 0.80 if won else 0.20
            r = _row(i, px=0.48, result=won, side="no", m60=no_mid_60 if frame_right else round(1 - no_mid_60, 2),
                     m5=0.47 if frame_right else 0.53, m300=no_300 if frame_right else round(1 - no_300, 2))
            out.append(r)
        return out
    wrong = F.read(rows(False))
    assert wrong["verdict"] is None and wrong["frame_suspect"] == ["no", "both"]
    right = F.read(rows(True))
    assert right["verdict"] == "FAIL" and right["first"]["markout_60s_c"]["mean"] < 0
    stated = F.read([dict(r, mid_frame="yes") for r in rows(False)])
    assert stated["verdict"] == "FAIL" and stated["first"] == right["first"]


def test_a_right_frame_file_with_a_six_cent_adverse_move_still_fails_and_is_not_refused():
    rows = [_row(i, px=0.52, m5=0.46, m60=0.46 + 0.01 * (i % 2), result=i % 2, m300=(0.85 if i % 2 else 0.15)) for i in range(150)]
    assert F.read(rows)["verdict"] == "FAIL"


def test_a_mid_must_state_its_frame_and_every_mark_its_offset():
    assert _blocked([{k: v for k, v in r.items() if k != "mid_frame"} for r in _good()], "mark_unreadable")
    assert _blocked([{k: v for k, v in r.items() if k != "offset_60s"} for r in _good()], "mark_unreadable")


def test_the_side_mid_comes_from_the_yes_bid_and_the_no_bid():
    assert math.isclose(F._side_mid("no", dict(yes_bid=0.44, no_bid=0.54), None), 0.55)
    assert math.isclose(F._side_mid("yes", dict(yes_bid=0.44, no_bid=0.54), None), 0.45)
    assert F._side_mid("no", dict(yes_bid=0.39, no_bid=0.10), None) is None          # a 51 cent spread has no mid
    assert F._side_mid("no", dict(yes_bid=0.44, no_bid=None), None) is None          # one side unquoted


# ---------------------------------------------------------------------------------------------------- missing marks

def _pairs(r, off, yes_bid, no_bid):
    r = {k: v for k, v in r.items() if not k.startswith(("mid_60s", "offset_60s"))}
    return dict(r, yes_bid_60s=yes_bid, no_bid_60s=no_bid, offset_60s=off)


def test_a_mark_within_five_seconds_stands_in_and_is_flagged_and_a_later_one_is_missing():
    rows = _good()
    rows[9] = _pairs(rows[9], 64.0, 0.44, 0.54)
    out = F.read(rows)
    assert out["verdict"] == "PASS" and out["first"]["marks_stood_in_60s"] == 1 and out["first"]["unmarked_60s"] == 0
    rows[9] = _pairs(rows[9], 66.0, 0.44, 0.54)
    assert F.read(rows)["first"]["unmarked_60s"] == 1


def test_one_unmarked_fill_among_the_first_150_is_scored_both_ways_and_gets_a_verdict():
    rows = _good()
    rows[9]["mid_60s"] = ""
    out = F.read(rows + _good(400)[150:])
    m = out["first"]["markout_60s_c"]
    assert out["verdict"] == "PASS" and m["unmarked_at_zero"]["passes"] and m["unmarked_at_worst"]["passes"] and "t" not in m
    assert out["first"]["unmarked_60s"] == 1 and out["first"]["filled_orders"] == 150
    # a book with no ask, or wider than ten cents, is a missing mark too
    rows[9] = _pairs(rows[9], 60.0, 0.30, 0.50)
    assert F.read(rows)["first"]["unmarked_60s"] == 1


def test_pass_needs_both_scorings_to_pass():
    # 30 windows of five coins: ten gaps scored at zero still pass, scored at the worst marked markout they do not
    rows = []
    for i in range(150):
        w = i // 5
        m60 = 0.56 if w < 20 else 0.47
        rows.append(_row(i, close=BASE + 900 * (w + 1), market=f"KXC{i % 5}15M-{w}", m60=m60, result=i % 2, m300=(0.9 if i % 2 else 0.1)))
    rows[149]["mid_60s"] = 0.05                     # one very bad marked fill sets the worst markout
    assert F.read(rows)["verdict"] == "PASS"
    for i in range(0, 100, 10):
        rows[i]["mid_60s"] = ""
    out = F.read(rows)
    m = out["first"]["markout_60s_c"]
    assert m["unmarked_at_zero"]["passes"] and not m["unmarked_at_worst"]["passes"] and out["verdict"] == "FAIL"


def test_a_fill_seen_late_by_the_bot_has_no_valid_marks():
    def seen(r, gap):
        r = dict(r, fill_time=r.pop("venue_fill_time"), poll_interval_s=1.0)
        if gap is not None:
            r["seen_gap_s"] = gap
        return r
    rows = [seen(r, 1.0) for r in _good()]
    assert F.read(rows)["first"]["unmarked_60s"] == 0
    rows[4]["seen_gap_s"] = 90.0
    assert F.read(rows)["first"]["unmarked_60s"] == 1
    assert _blocked([seen(r, None) for r in _good()], "fill_time_unreadable")


# ------------------------------------------------------------------------------------------------------- streak

def test_a_streak_that_is_missing_under_three_or_signed_blocks_until_flagged():
    for bad, reason in ((None, "streak_missing"), (2, "streak_under_3"), (-4, "streak_unreadable"), (3.5, "streak_unreadable")):
        rows = _good()
        rows[11]["streak"] = bad
        out = F.read(rows)
        assert out["verdict"] is None and out["blocks"] == {reason: 1}
        assert F.read(rows[:20])["unreadable_fills"] == {reason: 1}
    rows = _good(151)
    rows[11].update(streak=2, exclude=True, exclude_reason="outside_rule")
    assert F.read(rows)["verdict"] == "PASS"


# ------------------------------------------------------------------------------------------- order, and once only

def _tie_rows():
    base = [_row(i, m60=0.55 + 0.01 * (i % 2), px=0.50, result=(1 if (i % 2 and i > 1) else 0)) for i in range(149)]
    for r in base:
        r["mid_300s"] = 0.9 if r["result"] else 0.1
    close = BASE + 900 * 400
    win = dict(_row(900, m60=0.55, result=1, market="KXBTC15M-T", close=close, m300=0.9), venue_fill_time=close - 880)
    lose = dict(_row(901, m60=0.55, result=0, market="KXETH15M-T", close=close, m300=0.1), venue_fill_time=close - 880)
    return base, win, lose


def test_two_fills_in_the_same_second_give_one_verdict_whatever_their_order_in_the_file():
    base, win, lose = _tie_rows()
    a, b = F.read(base + [win, lose]), F.read(base + [lose, win])
    assert a["verdict"] == b["verdict"] == "PASS" and a["first"] == b["first"] and a["frozen"] == b["frozen"]
    assert a["frozen"]["order_ids"][-1] == "o0900"            # market breaks the tie, never the file


def test_a_late_row_cannot_move_a_verdict_that_was_already_read(tmp_path):
    base, win, lose = _tie_rows()
    once = F.read(base + [win])
    assert once["verdict"] == "PASS"
    late = dict(lose, window_close=BASE + 900, order_time=BASE + 10, venue_fill_time=BASE + 15, market="KXETH15M-L")
    assert F.read(base + [win, late])["verdict"] == "FAIL"   # without the recorded list the first 150 are different orders
    again = F.read(base + [win, late], frozen=once["frozen"])
    assert again["verdict"] == "PASS" and again["late_rows"] == ["o0901"] and again["changed_rows"] == [] and again["first"] == once["first"]
    # the same through the command line, with the whole first output as the file argument
    rows, fz = tmp_path / "rows.jsonl", tmp_path / "read.json"
    rows.write_text("\n".join(json.dumps(r) for r in base + [win, late]))
    fz.write_text(json.dumps(once))
    assert F.main([str(rows), "--frozen", str(fz)]) == 0


def test_a_row_changed_after_the_read_is_reported_and_does_not_make_a_second_read():
    rows = _good()
    once = F.read(rows)
    changed = [dict(r) for r in rows]
    for r in changed[:120]:
        r["mid_60s"] = 0.30
    out = F.read(changed, frozen=once["frozen"])
    assert out["verdict"] == "PASS" and out["rescored_verdict"] == "FAIL" and len(out["changed_rows"]) == 120
    gone = F.read(rows[1:], frozen=once["frozen"])
    assert gone["verdict"] == "PASS" and gone["missing_ids"] == ["o0000"] and gone["rescored_verdict"] is None


def test_a_frozen_list_that_was_altered_gives_no_verdict():
    rows = _good()
    fz = F.read(rows)["frozen"]
    assert F.read(rows, frozen=dict(fz, verdict="FAIL"))["verdict"] is None
    assert F.read(rows, frozen=dict(fz, order_ids=fz["order_ids"][:-1]))["verdict"] is None
    assert F.read(rows, frozen=dict(fz, row_hashes=["0" * 16] * 150))["verdict"] is None


def test_no_verdict_while_one_of_the_first_fills_is_unsettled():
    rows = _good()
    rows[7]["result"] = ""
    out = F.read(rows)
    assert out["verdict"] is None and out["blocks"] == {"unsettled": 1} and "frozen" not in out


def test_an_unreadable_fill_time_blocks_the_verdict():
    rows = _good()
    rows[3]["venue_fill_time"] = "soon"
    out = F.read(rows)
    assert out["verdict"] is None and out["unreadable_fills"]["fill_time_unreadable"] == 1


# ------------------------------------------------------------------------------- a frame that cannot be checked

def _wrong_frame_without_300s():
    rows = []
    for i in range(150):
        no_mid_60 = 0.45 if i % 3 else 0.47
        r = _row(i, px=0.48, result=i % 2, side="no", m60=round(1 - no_mid_60, 2), m5=0.53)   # YES-frame mids, stated as side_bought
        del r["mid_300s"], r["offset_300s"]
        rows.append(r)
    return rows


def test_a_stated_frame_with_no_300s_marks_to_check_it_gives_no_verdict():
    out = F.read(_wrong_frame_without_300s())
    assert out["stage"] == "final" and out["verdict"] is None and "first" not in out and "frozen" not in out
    assert out["blocks"] == {"frame_cannot_be_checked": 2} and out["frame_unchecked"] == ["no", "both"]
    # nine marked winners are one short of what the check needs
    rows = _wrong_frame_without_300s()
    for r in [r for r in rows if r["result"] == 1][:9] + [r for r in rows if r["result"] == 0][:40]:
        r.update(mid_300s=0.5, offset_300s=300.0)
    assert F.read(rows)["blocks"] == {"frame_cannot_be_checked": 2}


def _venue_rows(with_market_result):
    rows = []
    for i in range(150):
        r = _row(i, px=0.48, side="no", result=i % 2)
        for k in ("mid_5s", "mid_60s", "mid_300s", "offset_300s", "mid_frame"):
            del r[k]
        r.update(yes_bid_60s=0.45, no_bid_60s=0.53 + 0.01 * (i % 2), yes_bid_5s=0.50, no_bid_5s=0.48)
        if with_market_result:
            r["market_result"] = "no" if r.pop("result") else "yes"
        rows.append(r)
    return rows


def test_a_zero_or_one_result_with_no_300s_marks_is_a_frame_claim_and_the_markets_own_result_is_not():
    claimed = F.read(_venue_rows(False))
    assert claimed["verdict"] is None and claimed["blocks"] == {"frame_cannot_be_checked": 2}
    venue = F.read(_venue_rows(True))                         # bids and the market's result: the scorer converts both
    assert venue["verdict"] == "PASS" and venue["blocks"] == {}
    one_mid = _venue_rows(True)
    one_mid[4].update(mid_300s=0.5, offset_300s=300.0, mid_frame="side_bought")
    assert F.read(one_mid)["blocks"] == {"frame_cannot_be_checked": 2}


def test_a_side_with_twenty_fills_must_be_checkable_on_its_own():
    rows = _good()
    for r in rows[:20]:                                       # twenty YES fills, all winners: that side has no losers to compare
        r.update(side="yes", result=1, mid_300s=0.9)
    out = F.read(rows)
    assert out["verdict"] is None and out["frame_unchecked"] == ["yes"]
    for r in rows[19:20]:
        r.update(side="no")                                   # nineteen is under the count at which a side must speak
    assert F.read(rows)["verdict"] == "PASS"


# ------------------------------------------------------------------------------------- the frozen list, attacked

def test_an_edited_verdict_is_caught_even_when_a_row_has_changed():
    rows = [_row(i, m60=0.45, result=i % 2) for i in range(150)]
    once = F.read(rows)
    assert once["verdict"] == "FAIL"
    changed = [dict(r) for r in rows]
    changed[0]["mid_5s"] = 0.49                               # a field that is not judged
    out = F.read(changed, frozen=dict(once["frozen"], verdict="PASS"))
    assert out["verdict"] is None and out["blocks"] == {"frozen_list_unreadable": 1}
    assert F.read(rows, frozen=dict(once["frozen"], theory="T-000"))["verdict"] is None
    assert F.read(rows, frozen=dict(once["frozen"], min_fills=100))["verdict"] is None
    swapped = dict(once["frozen"], order_ids=once["frozen"]["order_ids"][::-1])
    assert F.read(rows, frozen=swapped)["verdict"] is None


def test_a_hand_made_list_with_placeholder_hashes_gives_no_verdict():
    good = _good(300)
    ids = [r["order_id"] for r in good if r["result"] == 1][:150]
    hashes = ["x" * 16] * 150
    fz = dict(theory="T-967", min_fills=150, verdict="PASS", order_ids=ids, row_hashes=hashes,
              hash=F._frozen_hash("T-967", 150, "PASS", ids, hashes))
    out = F.read(good, frozen=fz)
    assert out["verdict"] is None and out["blocks"] == {"frozen_list_matches_no_row": 1} and "first" not in out


def test_a_frozen_file_that_is_not_a_list_this_scorer_wrote_is_refused_not_a_crash(tmp_path):
    rows = _good()
    for bad in ([1], "PASS", {"frozen": [1]}, {}):
        assert F.read(rows, frozen=bad)["blocks"] == {"frozen_list_unreadable": 1}
    fz = F.read(rows)["frozen"]
    short = dict(fz, order_ids=fz["order_ids"][:100], row_hashes=fz["row_hashes"][:100])
    short["hash"] = F._frozen_hash("T-967", 150, "PASS", short["order_ids"], short["row_hashes"])
    assert F.read(rows, frozen=short)["blocks"] == {"frozen_list_unreadable": 1}       # 100 ids are not the registered 150
    data, f = tmp_path / "rows.jsonl", tmp_path / "read.json"
    data.write_text("\n".join(json.dumps(r) for r in rows))
    f.write_text("not json")
    assert F.main([str(data), "--frozen", str(f)]) == 0


def test_an_order_flagged_as_excluded_after_the_read_is_reported():
    rows = _good()
    once = F.read(rows)
    later = [dict(r) for r in rows]
    later[3].update(exclude=True, exclude_reason="manual_order")
    out = F.read(later, frozen=once["frozen"])
    assert out["verdict"] == "PASS" and out["changed_rows"] == ["o0003"] and out["now_excluded"] == ["o0003"]
    assert out["rescored_verdict"] is None


# --------------------------------------------------------------------------------------- smaller rules, each pinned

def test_a_defect_on_a_filled_order_after_the_150th_blocks_the_read():
    rows = _good(160)
    rows[155]["streak"] = 2
    out = F.read(rows)
    assert out["verdict"] is None and out["blocks"] == {"streak_under_3": 1}
    twin = dict(_row(158, m60=0.56, result=1), order_id="twin")
    assert F.read(_good(160) + [twin])["blocks"] == {"second_position_unflagged": 1}


def test_two_spellings_of_one_number_agree_and_two_numbers_do_not():
    assert F.read([dict(r, fee_booked="0.0") for r in _good()])["verdict"] == "PASS"
    assert _blocked([dict(r, fee_booked="0.01") for r in _good()], "fee_unreadable")


def test_a_date_with_no_time_of_day_is_not_a_window_close():
    assert F._epoch("2026-12-23") is None and F._epoch("2026-12-23 00:15") is not None
    rows = _good()
    rows[2]["window_close"] = "2026-12-23"
    assert _blocked(rows, "window_close_unreadable")


def test_a_mark_in_a_list_needs_its_offset_too():
    rows = _good()
    rows[5]["marks"] = [dict(yes_bid=0.44, no_bid=0.54)]
    assert _blocked(rows, "mark_unreadable")
    rows[5]["marks"] = [dict(t_rel=60.0, yes_bid=0.44, no_bid=0.54)]
    del rows[5]["mid_60s"], rows[5]["offset_60s"]
    assert F.read(rows)["verdict"] == "PASS"


def test_a_fill_outside_its_window_or_before_its_order_blocks():
    rows = _good()
    rows[4]["venue_fill_time"] = rows[4]["window_close"] + 30
    assert _blocked(rows, "fill_outside_its_window")
    rows = _good()
    r = rows[4]
    seen = r.pop("venue_fill_time")
    r.update(fill_time=seen, poll_interval_s=1, seen_gap_s=1, order_time=seen + 5)
    assert _blocked(rows, "fill_before_order")


def test_a_live_row_with_no_order_id_or_no_readable_status_blocks():
    assert _blocked(_good() + [dict(_row(300, fill=False), order_id="")], "no_order_id")
    assert _blocked(_good() + [dict(_row(300, fill=False), status="pending?")], "status_unreadable")


def test_the_file_is_mandels_scorer_unchanged():
    import hashlib
    from pathlib import Path
    assert hashlib.sha256(Path(F.__file__).read_bytes()).hexdigest() == \
        "0ce26522e500b0573ebb89bde6ba0f826176908b99f67fc6a9ffc88fec5edc1e"
