import ast
from pathlib import Path

import pytest

from sportsbot.signals import updown_core as u

W = 1766637000 - 1766637000 % 900


def vals(minutes, ways, end=W):
    """Boundary values whose windows go the given ways, the last one ending at ``end``."""
    v, x, step = {}, 100.0, minutes * 60
    v[end - step * len(ways)] = x
    for i, w in enumerate(ways):
        x += 1 if w == "up" else -1
        v[end - step * (len(ways) - 1 - i)] = x
    return v


def q(bid=0.49, ask=0.50, at=W + 1, bq=100, aq=70):
    return {"at": at, "bid": bid, "ask": ask, "bid_qty": bq, "ask_qty": aq}


def test_slugs_are_the_venues():
    t = 1798166700                                                  # 2026-12-25T02:45Z
    assert u.slug("btc", 5, t) == "cpc-btc-updown-5m-2026-12-25-0245z"
    assert u.slug("eth", 15, t) == "cpceth-eth-updown-15m-2026-12-25-0245z"


def test_run_counts_back_a_tie_is_up_and_a_gap_ends_it():
    assert u.run_before(vals(5, ["down", "up", "up", "up"]), 5, W) == (3, "up")
    v = vals(5, ["up", "up", "up"]); v[W] = v[W - 300]
    assert u.run_before(v, 5, W) == (3, "up")
    del v[W - 600]
    assert u.run_before(v, 5, W) == (1, "up")
    assert u.run_before({}, 5, W) == (0, None)


@pytest.mark.parametrize("m", [5, 15])
def test_the_bid_goes_on_the_other_side_at_that_sides_touch(m):
    d = u.decide("btc", m, W, W + 2, vals(m, ["up"] * 3), q())
    assert (d["action"], d["side"], d["price"], d["queue"]) == ("order", "down", 0.50, 70.0)
    d = u.decide("btc", m, W, W + 2, vals(m, ["down"] * 4), q())
    assert (d["side"], d["price"], d["queue"], d["run"]) == ("up", 0.49, 100.0, 4)
    assert d["cancel_at"] == W + (40 if m == 5 else 120)


def test_nothing_is_ordered_on_a_short_run_a_stale_a_wide_or_an_early_quote():
    three = vals(5, ["up"] * 3)
    assert u.decide("btc", 5, W, W + 2, vals(5, ["down", "up", "up"]), q())["why"] == "no run"
    assert u.decide("btc", 5, W, W + 9, three, q(at=W + 1))["why"] == "quote is not live"
    assert u.decide("btc", 5, W, W + 1, three, q(at=W - 1))["why"] == "quote is not live"      # the book before the open
    assert u.decide("btc", 5, W, W + 2, three, q(0.46, 0.50))["why"] == "crossed or wide book"
    assert u.decide("btc", 5, W, W + 2, three, None)["action"] == "wait"
    assert u.decide("btc", 5, W, W + 31, three, q(at=W + 30))["action"] == "skip"
    late = {k: x for k, x in three.items() if k != W}
    assert u.decide("btc", 5, W, W + 2, late, q())["action"] == "wait"                          # result not out yet


def test_the_cap_is_the_measured_share_less_a_cent():
    down3 = lambda m: vals(m, ["down"] * 3)
    assert not u.decide("btc", 5, W, W + 2, down3(5), q(0.50, 0.51))["over_cap"]
    assert u.decide("btc", 5, W, W + 2, down3(5), q(0.51, 0.52))["over_cap"]
    assert not u.decide("btc", 15, W, W + 2, down3(15), q(0.52, 0.53))["over_cap"]
    assert u.decide("btc", 15, W, W + 2, down3(15), q(0.53, 0.54))["over_cap"]


def test_the_queue_goes_first_and_our_own_side_never_fills_us():
    o = {"side": "down", "price": 0.50, "queue": 70.0, "placed": W + 2, "cancel_at": W + 40}
    at = lambda *p: u.fill_time(o, p, True)
    assert at((W + 5, 0.50, 70, "up")) == ("unfilled", None)
    assert at((W + 5, 0.50, 70, "up"), (W + 9, 0.50, 1, "up")) == ("filled", W + 9)
    assert at((W + 5, 0.51, 1, "up")) == ("filled", W + 5)            # traded beyond us
    assert at((W + 5, 0.49, 999, "up")) == ("unfilled", None)         # Up cheaper is Down dearer: not our price
    assert at((W + 5, 0.51, 999, "down")) == ("unfilled", None)
    assert at((W + 1, 0.51, 9, "up"), (W + 41, 0.51, 9, "up")) == ("unfilled", None)
    assert u.fill_time(o, [(W + 5, 0.51, 1, "up")], False) == ("no_tape", None)


def test_marks_and_results_are_on_our_side():
    o = {"side": "down", "price": 0.50, "minutes": 5, "start": W, "over_cap": False}
    g = u.grade(o, W + 9, 0.46, False)
    assert round(g["mark_c"], 6) == 4 and g["settled_c"] == 50
    assert u.grade(o, W + 9, None, True) == {**g, "mark_c": None, "settled_c": -50}


def test_one_read_at_the_minimum_and_only_counts_before_it():
    row = lambda i, m, s, over=False: {"minutes": 5, "cluster": i // 2, "at": i, "over_cap": over, "mark_c": m, "settled_c": s}
    good = [row(i, 1.0 + (i % 5), 50 if i % 9 else -49) for i in range(600)]
    assert u.verdict(good[:599], 5) == {"state": "collecting", "fills": 599, "needed": 600}
    assert u.verdict(good, 5)["pass"] is True
    assert u.verdict(good + [row(1000 + i, -50, -50) for i in range(600)], 5) == u.verdict(good, 5)     # read once
    assert u.verdict([row(i, 3, 3, True) for i in range(900)], 5)["fills"] == 0
    assert u.verdict([row(i, 2.0 + i % 3 if i < 300 else -1.0 + i % 2 * 0.1, 5) for i in range(600)], 5)["pass"] is False
    assert u.verdict([row(i, None if i < 40 else 3, 3) for i in range(600)], 5)["state"] == "void"


def test_a_shared_window_gets_one_order():
    assert u.route((0.50, 900), (0.49, 5000)) == "pmus"
    assert u.route((0.50, 900), (0.50, 100)) == "pmus"
    assert u.route((0.50, 100), (0.50, 100)) == "kalshi"
    assert u.route(None, (0.5, 1)) == "pmus" and u.route((0.5, 1), None) == "kalshi" and u.route(None, None) is None


def test_the_file_can_reach_nothing():
    mods = {n.module if isinstance(n, ast.ImportFrom) else a.name for n in ast.walk(ast.parse(Path(u.__file__).read_text()))
            if isinstance(n, (ast.Import, ast.ImportFrom)) for a in n.names}
    assert mods == {"__future__", "math", "collections", "datetime", "typing"}


def test_the_file_is_the_registered_one():
    """T-1068 and T-1069 name this hash. A changed rule is a new registration, never an edit here."""
    import hashlib
    assert hashlib.sha256(Path(u.__file__).read_bytes()).hexdigest() == \
        "12216bd5d0d5f1cc4f334da83e0ccd19c1fa333d2a593ed37763e875542c0776"
