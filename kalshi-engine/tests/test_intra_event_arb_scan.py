"""Offline tests for the intra-event no-arbitrage scanner (hand-built books)."""
import sqlite3

import pytest

from src.intra_event_arb_scan import (
    Book, analyse, basket_no, basket_yes, book_from_listing, ceil_cent, classify,
    connect, ladder_pairs, parse_book, rescan, scan_event, taker_fee, underlying_key, walk,
)


def ranged_markets():
    return [
        {"ticker": "T-LO", "strike_type": "less", "cap_strike": 47},
        {"ticker": "T-B47", "strike_type": "between", "floor_strike": 47, "cap_strike": 48},
        {"ticker": "T-B49", "strike_type": "between", "floor_strike": 49, "cap_strike": 50},
        {"ticker": "T-HI", "strike_type": "greater", "floor_strike": 50},
    ]


def yes_ask_book(ask, size=100, yes_bid=None, bid_size=100):
    """Book whose YES ask is `ask` (via a NO bid at 1 - ask)."""
    b = Book(no_bids=[(round(1 - ask, 6), size)])
    if yes_bid is not None:
        b.yes_bids = [(yes_bid, bid_size)]
    return b


# ------------------------------------------------------------ price frame
def test_yes_ask_is_one_minus_best_no_bid():
    b = parse_book({"orderbook_fp": {
        "yes_dollars": [["0.1000", "5.00"], ["0.3000", "7.50"]],
        "no_dollars": [["0.6000", "3.00"], ["0.6500", "4.00"]],
    }})
    assert b.yes_bid == (0.30, 7.5)                 # best = highest, last in the ascending feed
    assert b.yes_ask == (0.35, 4.0)                 # 1 - 0.65, size at the NO bid
    assert b.no_ask == (0.70, 7.5)                  # 1 - 0.30, size at the YES bid
    assert b.asks("yes") == [(0.35, 4.0), (0.40, 3.0)]


def test_parse_book_drops_bad_levels_and_empty_sides():
    b = parse_book({"orderbook_fp": {"yes_dollars": [["0.0000", "5"], ["0.20", "0"]], "no_dollars": []}})
    assert b.yes_bid is None and b.yes_ask is None and b.no_ask is None


def test_listing_book_conversion():
    m = {"yes_bid_dollars": "0.4100", "yes_bid_size_fp": "12.00",
         "yes_ask_dollars": "0.4400", "yes_ask_size_fp": "3.50"}
    b = book_from_listing(m)
    assert b.yes_ask == (0.44, 3.5) and b.yes_bid == (0.41, 12.0)


# ------------------------------------------------------------ fees
def test_fee_is_ceiled_per_order():
    assert taker_fee(0.5, 1) == 0.02                # 0.0175 -> 0.02
    assert taker_fee(0.2, 1) == 0.02                # 0.0112 -> 0.02
    assert taker_fee(0.5, 100) == 1.75              # exact, FP noise must not add a cent
    assert ceil_cent(1.7500000000000002) == 1.75
    assert taker_fee(0.5, 0) == 0.0


def test_n_legs_pay_n_ceilings():
    # four buckets at 0.24 ask, 1 contract: gross 0.04, each leg's fee 0.0128 -> 0.02
    ms = ranged_markets()
    books = {m["ticker"]: yes_ask_book(0.24, size=1) for m in ms}
    o = basket_yes(ms, books)
    assert o.q == 1
    assert o.gross_per_set == pytest.approx(0.04)
    assert o.fees == pytest.approx(0.08)            # 4 x 0.02, not ceil(4 x 0.0128) = 0.06
    assert o.net == pytest.approx(-0.04)


# ------------------------------------------------------------ (a-YES)
def test_exhaustive_ladder_yes_basket_profit_at_min_size():
    ms = ranged_markets()
    asks = {"T-LO": 0.10, "T-B47": 0.30, "T-B49": 0.30, "T-HI": 0.20}       # sum 0.90
    sizes = {"T-LO": 50, "T-B47": 20.7, "T-B49": 80, "T-HI": 60}
    books = {t: yes_ask_book(a, sizes[t]) for t, a in asks.items()}
    assert classify({"mutually_exclusive": True}, ms)["exhaustive"] is True
    o = basket_yes(ms, books)
    assert o.q == 20                                 # floor of the smallest leg
    fees = (taker_fee(0.10, 20) + taker_fee(0.30, 20) * 2 + taker_fee(0.20, 20))
    assert o.fees == pytest.approx(fees)
    assert o.net == pytest.approx(20 * 0.10 - fees)
    opps = {x.kind: x for x in scan_event({"mutually_exclusive": True}, ms, books)}
    assert "a_yes" in opps


def test_missing_bucket_ask_means_no_basket():
    ms = ranged_markets()
    books = {m["ticker"]: yes_ask_book(0.2) for m in ms}
    books["T-HI"] = Book()
    assert basket_yes(ms, books) is None


def test_non_exhaustive_events_do_not_count_for_yes_basket():
    # ladder missing its upper tail: if the value lands above 50 every YES pays 0
    ms = ranged_markets()[:3]
    cls = classify({"mutually_exclusive": True}, ms)
    assert cls["exhaustive"] is False and "tail" in cls["reason"]
    books = {m["ticker"]: yes_ask_book(0.20) for m in ms}          # sum 0.60: looks like +0.40
    kinds = {o.kind for o in scan_event({"mutually_exclusive": True}, ms, books)}
    assert "a_yes" not in kinds
    # gap between buckets (47-48 then 51-52) is also not exhaustive
    gap = [ranged_markets()[0], ranged_markets()[1],
           {"ticker": "G", "strike_type": "between", "floor_strike": 51, "cap_strike": 52},
           {"ticker": "H", "strike_type": "greater", "floor_strike": 52}]
    assert classify({"mutually_exclusive": True}, gap)["exhaustive"] is False
    # a "who will be X" list with no catch-all is not exhaustive
    named = [{"ticker": f"N{i}", "strike_type": "custom", "yes_sub_title": n}
             for i, n in enumerate(["Alice", "Bob", "Carol"])]
    assert classify({"mutually_exclusive": True}, named)["exhaustive"] is None
    nb = {m["ticker"]: yes_ask_book(0.25) for m in named}
    assert "a_yes" not in {o.kind for o in scan_event({"mutually_exclusive": True}, named, nb)}
    # ...unless an explicit catch-all is listed
    named.append({"ticker": "N3", "strike_type": "custom", "yes_sub_title": "Someone else"})
    assert classify({"mutually_exclusive": True}, named)["exhaustive"] == "likely"


def test_not_mutually_exclusive_gets_no_basket():
    ms = [{"ticker": f"M{i}", "strike_type": "custom", "yes_sub_title": str(i)} for i in range(3)]
    books = {m["ticker"]: yes_ask_book(0.2, yes_bid=0.6) for m in ms}
    kinds = {o.kind for o in scan_event({"mutually_exclusive": False}, ms, books)}
    assert not kinds & {"a_yes", "a_no"}


# ------------------------------------------------------------ (a-NO)
def test_no_basket_on_subset_needs_only_exclusivity():
    # named list, NOT exhaustive: two candidates bid 0.55 and 0.50 -> NO on both
    # costs 0.45 + 0.50 = 0.95 and pays >= 1.
    ms = [{"ticker": "A", "strike_type": "custom", "yes_sub_title": "Alice"},
          {"ticker": "B", "strike_type": "custom", "yes_sub_title": "Bob"},
          {"ticker": "C", "strike_type": "custom", "yes_sub_title": "Carol"}]
    books = {"A": Book(yes_bids=[(0.55, 30)]), "B": Book(yes_bids=[(0.50, 40)]),
             "C": Book(yes_bids=[(0.01, 2)])}
    o = basket_no(ms, books)
    assert {t for t, _, _ in o.legs} == {"A", "B"}   # adding C (2 contracts) would cap Q at 2
    assert o.q == 30
    assert o.gross_per_set == pytest.approx(0.05)
    fees = taker_fee(0.45, 30) + taker_fee(0.50, 30)
    assert o.net == pytest.approx(30 * 0.05 - fees)
    assert o.net > 0


# ------------------------------------------------------------ (b)
def test_monotone_ladder_pair():
    ms = [{"ticker": "X100", "strike_type": "greater", "floor_strike": 100},
          {"ticker": "X110", "strike_type": "greater", "floor_strike": 110},
          {"ticker": "X120", "strike_type": "greater", "floor_strike": 120}]
    books = {
        "X100": Book(yes_bids=[(0.58, 10)], no_bids=[(0.40, 25)]),   # YES ask 0.60
        "X110": Book(yes_bids=[(0.66, 12)], no_bids=[(0.30, 5)]),    # YES bid 0.66 > 0.60: violation
        "X120": Book(yes_bids=[(0.20, 50)], no_bids=[(0.78, 50)]),
    }
    o = ladder_pairs(ms, books)
    assert [(t, s) for t, s, _ in o.legs] == [("X100", "yes"), ("X110", "no")]
    assert o.q == 12
    assert o.gross_per_set == pytest.approx(0.06)    # 1 - 0.60 - 0.34
    assert o.net == pytest.approx(12 * 0.06 - taker_fee(0.60, 12) - taker_fee(0.34, 12))
    assert ladder_pairs(ms, books, tickers_only=True) == {"X100", "X110"}


def test_less_ladder_direction_reversed():
    ms = [{"ticker": "L100", "strike_type": "less", "cap_strike": 100},
          {"ticker": "L110", "strike_type": "less", "cap_strike": 110}]
    # P(below 100) must be <= P(below 110): a YES bid of 0.70 on L100 above a
    # YES ask of 0.60 on L110 is the violation -> YES L110, NO L100
    books = {"L100": Book(yes_bids=[(0.70, 10)], no_bids=[(0.25, 10)]),
             "L110": Book(yes_bids=[(0.55, 10)], no_bids=[(0.40, 10)])}
    o = ladder_pairs(ms, books)
    assert [(t, s) for t, s, _ in o.legs] == [("L110", "yes"), ("L100", "no")]
    assert o.gross_per_set == pytest.approx(0.10)


def test_consistent_ladder_has_no_positive_pair():
    ms = [{"ticker": "X1", "strike_type": "greater", "floor_strike": 1},
          {"ticker": "X2", "strike_type": "greater", "floor_strike": 2}]
    books = {"X1": Book(yes_bids=[(0.60, 10)], no_bids=[(0.38, 10)]),
             "X2": Book(yes_bids=[(0.40, 10)], no_bids=[(0.58, 10)])}
    assert ladder_pairs(ms, books).gross_per_set < 0


# ------------------------------------------------------------ depth walk
def test_walk_stops_when_marginal_set_loses():
    # leg 1: 10 @ 0.40 then 10 @ 0.55; leg 2: 30 @ 0.50. payoff 1/set.
    q, net = walk([[(0.40, 10), (0.55, 10)], [(0.50, 30)]], 1.0)
    assert q == 10
    assert net == pytest.approx(10 * 0.10 - ceil_cent(0.07 * 10 * 0.4 * 0.6) - ceil_cent(0.07 * 10 * 0.25))


# ------------------------------------------------------------ bar counting
def _db(tmp_path):
    db = connect(str(tmp_path / "s.sqlite"))
    for pid in (1, 2, 3, 4, 5):
        db.execute("INSERT INTO passes(id, complete) VALUES (?, 1)", (pid,))
    return db


def _opp(db, pid, et, net, kind="a_yes", okey="a_yes"):
    db.execute("INSERT INTO opps VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
               (pid, et, "book", kind, okey, "[]", 10, 10.0, 0.1, 0.1, net, 0, 0.0, 0.0))
    db.execute("INSERT OR IGNORE INTO events(pass_id, event_ticker, series) VALUES (?,?,?)",
               (pid, et, et.split("-")[0]))


def test_persistence_needs_two_consecutive_passes(tmp_path):
    db = _db(tmp_path)
    _opp(db, 1, "S1-E", 0.9)
    _opp(db, 3, "S1-E", 0.9)            # not consecutive
    _opp(db, 2, "S2-E", 0.9)
    _opp(db, 3, "S2-E", 0.6)            # consecutive
    _opp(db, 4, "S3-E", 0.4)
    _opp(db, 5, "S3-E", 0.4)            # under $0.50
    res = analyse(db)
    assert set(res["persistent_events"]) == {"S2-E"}
    assert res["verdict"] == "FAIL"


def test_pass_needs_ten_events_three_series_and_hand_check(tmp_path):
    db = _db(tmp_path)
    for i in range(12):
        et = f"S{i % 4}-E{i}"
        _opp(db, 1, et, 1.0)
        _opp(db, 2, et, 1.0)
    assert analyse(db)["verdict"] == "PASS"
    excluded = {f"S{i % 4}-E{i}" for i in range(3)}
    assert analyse(db, excluded)["verdict"] == "INCONCLUSIVE"       # 9 left after the hand check
    assert analyse(db, {f"S{i % 4}-E{i}" for i in range(10)})["verdict"] == "FAIL"


def test_too_few_passes_is_inconclusive(tmp_path):
    db = connect(str(tmp_path / "t.sqlite"))
    db.execute("INSERT INTO passes(id, complete) VALUES (1, 1)")
    assert analyse(db)["verdict"] == "INCONCLUSIVE"
    assert isinstance(db, sqlite3.Connection)


def test_ladder_pairs_only_within_one_underlying():
    # a spread event lists both teams' "wins by more than X" ladders; NE by 4
    # and KC by 6 are different underlyings, so a high KC bid vs a low NE ask
    # is NOT a violation (both can be NO).
    ms = [{"ticker": "S-NE4", "strike_type": "greater", "floor_strike": 4.5,
           "rules_primary": "If New England wins by more than 4.5 points, then the market resolves to Yes."},
          {"ticker": "S-KC6", "strike_type": "greater", "floor_strike": 6.5,
           "rules_primary": "If Kansas City wins by more than 6.5 points, then the market resolves to Yes."},
          {"ticker": "S-NE7", "strike_type": "greater", "floor_strike": 7.5,
           "rules_primary": "If New England wins by more than 7.5 points, then the market resolves to Yes."}]
    books = {"S-NE4": Book(yes_bids=[(0.20, 10)], no_bids=[(0.78, 10)]),     # NE4 YES ask 0.22
             "S-KC6": Book(yes_bids=[(0.60, 10)], no_bids=[(0.38, 10)]),     # KC6 YES bid 0.60
             "S-NE7": Book(yes_bids=[(0.10, 10)], no_bids=[(0.88, 10)])}
    o = ladder_pairs(ms, books)
    assert {t for t, _, _ in o.legs} == {"S-NE4", "S-NE7"}
    assert o.gross_per_set < 0
    assert ladder_pairs(ms, books, tickers_only=True) == set()


def test_exactly_n_buckets_mislabelled_less_are_not_ladder_strikes():
    # KXSTARSHIPSPACE-26 lists "exactly N" buckets with strike_type 'less' and
    # floor = cap = N; they are buckets, not "below N" strikes.
    ms = [{"ticker": "S-2", "strike_type": "less", "cap_strike": 2},
          {"ticker": "S-2.0", "strike_type": "less", "floor_strike": 2, "cap_strike": 2},
          {"ticker": "S-3.0", "strike_type": "less", "floor_strike": 3, "cap_strike": 3},
          {"ticker": "S-3", "strike_type": "greater", "floor_strike": 3}]
    books = {m["ticker"]: Book(yes_bids=[(0.40, 10)], no_bids=[(0.95, 10)]) for m in ms}  # asks 0.05
    assert ladder_pairs(ms, books) is None
    cls = classify({"mutually_exclusive": True}, ms)
    assert cls["kind"] == "ranged" and cls["exhaustive"] is True


def test_underlying_key_keeps_dates_blanks_own_strike():
    a = {"strike_type": "less_or_equal", "cap_strike": 4909.9,
         "rules_primary": "If the US has 4909.9 million metric tonnes of CO2 emissions or fewer in a year by 2025"}
    b = {"strike_type": "less_or_equal", "cap_strike": 3317.5,
         "rules_primary": "If the US has 3317.5 million metric tonnes of CO2 emissions or fewer in a year by 2030"}
    assert underlying_key(a) != underlying_key(b)
    c = {"strike_type": "greater", "floor_strike": 100000,
         "rules_primary": "If the price of BTC is above $100,000 at 5pm EST on Dec 22, 2026"}
    d = {"strike_type": "greater", "floor_strike": 101000,
         "rules_primary": "If the price of BTC is above $101,000 at 5pm EST on Dec 22, 2026"}
    assert underlying_key(c) == underlying_key(d)


def test_rescan_rebuilds_book_opps(tmp_path):
    db = connect(str(tmp_path / "r.sqlite"))
    db.execute("INSERT INTO passes(id, complete) VALUES (1, 1)")
    db.execute("INSERT INTO events(pass_id, event_ticker, series, mutually_exclusive) VALUES (1, 'E', 'S', 1)")
    for t, st, lo, hi in (("E-LO", "less", None, 47), ("E-HI", "greater", 47, None)):
        db.execute("INSERT INTO markets VALUES (1,'E',?,?,?,?,?,?,?,?,?)",
                   (t, st, lo, hi, t, "", "", "If x then Yes.", ""))
        db.execute("INSERT INTO books VALUES (1, ?, 0, ?, ?)", (t, "[[0.40, 50]]", "[[0.55, 50]]"))
    assert rescan(db) >= 1
    row = db.execute("SELECT q, gross FROM opps WHERE kind='a_yes'").fetchone()
    assert row[0] == 50 and row[1] == pytest.approx(0.10)       # asks 0.45 + 0.45
