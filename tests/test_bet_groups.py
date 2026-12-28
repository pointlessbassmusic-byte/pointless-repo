"""The live coin bets split in two for the report (sleeves/bet_groups.py), and the combined streak paper count."""
import ast
import inspect

import pytest

from sportsbot.signals import updown_combo as combo
from sportsbot.signals import updown_core as core
from sportsbot.sleeves import bet_groups as bg
from sportsbot.sleeves.base import SleeveStore
from sportsbot.sleeves.crypto15 import ticker_for

W = bg.COUNT_FROM + 900 * 40


def bet(s, series, w, arm, pnl=1.0, way="yes", gap=None, minute=None):
    m = ticker_for(series, w + 900)
    raw = {"series": series, "window_open": w, "window_close": w + 900, "arm": arm, "direction": way}
    s.put_order(client_id=m, ts=w, mode="live", market=m, grp=series, side="yes", purpose="entry", price=0.5, size=2.0, filled=2.0,
                status="filled", raw={**raw, "gap": gap, "minute": minute})
    s.update_position(s.open_position("live", m, "yes", 2.0, 0.5, 1.0, w, series, raw), closed=w + 900, pnl=pnl)


def coinbase(px, w):
    """Newest first, [open time, low, high, open, close, volume]; `px`: the price at w-900, -600, -300 and w."""
    return [[w - 300 * (3 - k), 0, 0, p, p, 1.0] for k, p in enumerate(px)][::-1]


def kalshi(w, yes):
    q = lambda v: {"close_dollars": f"{v:.4f}"}                                    # noqa: E731
    return {"markets": [{"market_ticker": ticker_for(c, w + 900), "candlesticks": [
        {"end_period_ts": w + 60 * m, "yes_bid": q(v - 0.01), "yes_ask": q(v + 0.01)} for m in (1, 2, 3)]} for c, v in yes.items()]}


def test_a_streak_is_steady_only_when_all_three_five_minute_windows_went_its_way(tmp_path):
    s = SleeveStore(str(tmp_path / "s.sqlite"))
    bet(s, "KXBTC15M", W, "t967")
    bet(s, "KXZEC15M", W, "wide15", way="no")
    bet(s, "KXETH15M", W, "lean")                                                  # neither kind
    px = {"BTC": (100, 101, 102, 103), "ZEC": (50, 49, 49.5, 48)}
    asked = []

    def get(url, params):
        coin = url.split("/")[-2][:-4]
        asked.append((coin, params["start"] <= W - 900, params["end"] >= W))
        return coinbase(px[coin], W)
    rows, db = bg.bets(s), str(tmp_path / "g.sqlite")
    assert [b["kind"] for b in rows] == ["streak", "streak"]
    assert bg.split(rows, bg.seen(db))["unlabelled"] == 2                           # nothing read yet: never guessed
    bg.label(rows, db, get, sleep=lambda _: None)
    r = bg.split(rows, bg.seen(db))
    assert r["steady streak"]["since"] == {"won": 1, "finished": 1, "pnl": 1.0, "cents_a_contract": 50.0}
    assert r["choppy streak"]["since"]["finished"] == 1 and r["unlabelled"] == 0
    assert sorted(asked) == [("BTC", True, True), ("ZEC", True, True)]
    bg.label(rows, db, get, sleep=lambda _: None)
    assert len(asked) == 2                                                         # a label is read once


@pytest.mark.parametrize("gap,others,want", [
    (0.31, None, "no streak, big gap or 2+ coins"),                                # needs no read at all
    (0.22, {"KXZEC15M": 0.75}, "no streak, big gap or 2+ coins"),
    (0.22, {"KXZEC15M": 0.55}, "no streak, small gap alone"),
    (0.22, {"KXZEC15M": 0.25}, "no streak, small gap alone"),                      # far away, on the other side
    (-0.22, {"KXZEC15M": 0.25}, "no streak, big gap or 2+ coins")])
def test_a_gap_bet_is_strong_when_the_gap_is_big_or_another_coin_went_the_same_way(tmp_path, gap, others, want):
    s, db = SleeveStore(str(tmp_path / "s.sqlite")), str(tmp_path / "g.sqlite")
    bet(s, "KXBNB15M", W, "breakaway", gap=gap, minute=2)
    yes = {"KXBTC15M": 0.5, "KXETH15M": 0.5, "KXSOL15M": 0.5, "KXBNB15M": 0.5 + gap, **(others or {})}

    def get(url, params):
        assert others is not None and "candlesticks" in url
        return kalshi(W, yes)
    rows = bg.bets(s)
    bg.label(rows, db, get, sleep=lambda _: None)
    assert bg.split(rows, bg.seen(db))[want]["since"]["finished"] == 1


def test_a_refused_read_costs_no_try_and_a_missing_price_is_given_up_after_three(tmp_path):
    s, db, n = SleeveStore(str(tmp_path / "s.sqlite")), str(tmp_path / "g.sqlite"), [0]
    bet(s, "KXBTC15M", W, "t967")
    rows = bg.bets(s)

    def refused(url, params):
        n[0] += 1
        raise OSError("429")
    for _ in range(5):
        bg.label(rows, db, refused, sleep=lambda _: None)
    assert n[0] == 5

    def empty(url, params):
        n[0] += 1
        return []
    for _ in range(5):
        bg.label(rows, db, empty, sleep=lambda _: None)
    assert n[0] == 8 and bg.split(rows, bg.seen(db))["unlabelled"] == 1


def rows_for(n, good, bad):
    out, known = [], {}
    for i in range(n):
        w = W + 900 * i
        for c, path, v in (("KXBTC15M", ["yes"] * 3, good), ("KXETH15M", ["yes", "no", "yes"], bad)):
            out.append({"kind": "streak", "series": c, "w": w, "way": "yes", "gap": None, "minute": None, "pnl": v + (0.4 if (i // (1 if c == "KXBTC15M" else 2)) % 2 else -0.4), "size": 1.0})
            known[f"path:{c}:{w}"] = path
    return out, known


def test_the_split_is_judged_once_on_the_same_bets_for_ever():
    rows, known = rows_for(bg.JUDGE_AT - 1, 0.2, 0.0)
    assert bg.judge(rows, known, "streak") == {"state": "collecting", "smaller_group": 799, "needed": 800}
    rows, known = rows_for(bg.JUDGE_AT, 0.2, 0.0)
    r = bg.judge(rows, known, "streak")
    assert r["state"] == "read" and r["holds"] and r["difference_c"] == 20.0 and r["bets"] == [800, 800]
    later, known2 = rows_for(bg.JUDGE_AT + 300, 0.2, 0.0)
    for b in later[1600:]:
        b["pnl"] = -9.0
    assert bg.judge(later, known2, "streak") == r
    rows, known = rows_for(bg.JUDGE_AT, 0.0, 0.2)
    assert not bg.judge(rows, known, "streak")["holds"]
    old = [{**b, "w": b["w"] - 900 * 10 ** 5} for b in rows]
    assert bg.judge(old, known, "streak")["smaller_group"] == 0                     # bets from before the registration never count


def test_no_bot_reads_the_groups_and_the_groups_cannot_trade():
    from sportsbot.sleeves import coins_us, crypto15, run
    assert not any("bet_groups" in inspect.getsource(m) or "updown_combo" in inspect.getsource(m) for m in (coins_us, crypto15, run))
    names = {n.attr for m in (bg, combo) for n in ast.walk(ast.parse(inspect.getsource(m))) if isinstance(n, ast.Attribute)}
    assert not names & {"place", "place_order", "cancel", "post", "put", "delete", "set_kv", "put_order"}


# ------------------------------------------------- the 5-minute streak inside a 15-minute streak
S0 = combo.COUNT_FROM + 7200 - combo.COUNT_FROM % 900


def order(i=0, **k):
    return {"minutes": 5, "placed": S0 + 300 * i, "start": S0 + 300 * i, "side": "up", "price": 0.55, "over_cap": True, "run_15m": 3, "way_15m": "down",
            "state": "graded", "graded": {"mark_c": 2.0 + (i % 5 - 2), "settled_c": 45.0 if i % 5 < 3 else -55.0, "cluster": i, "at": S0 + 300 * i}, **k}


def test_the_tag_reads_only_finished_fifteen_minute_windows():
    v = {S0 - 900 * k: 100.0 + k for k in range(5)}                                # falling through every finished window
    v[S0 + 300], v[S0 + 600] = 500.0, 600.0                                        # the running one says nothing yet
    for s in (S0, S0 + 300, S0 + 600):
        assert combo.tag(v, s) == {"run_15m": 4, "way_15m": "down"}


def test_only_a_bid_against_both_streaks_counts_whatever_it_costs():
    assert combo.ours(order())
    for bad in ({"run_15m": 2}, {"way_15m": "up"}, {"minutes": 15}, {"placed": combo.COUNT_FROM - 1}):
        assert not combo.ours(order(**bad))
    old = order()
    del old["run_15m"], old["way_15m"]
    assert not combo.ours(old)                                                     # an order from before the tag


def test_the_combined_test_shows_counts_until_it_is_due_and_is_read_under_both_answers():
    from sportsbot.signals import updown_paper as up
    few = [order(i) for i in range(combo.NEED - 1)]
    c = up.combo_counts(few)
    assert c["state"] == "collecting" and c["fills"] == combo.NEED - 1 and combo.read(few, c) is None and "mark" not in str(c)
    full = [order(i) for i in range(combo.NEED)]
    r = combo.read(full, up.combo_counts(full))
    assert r["pass"] and r["they_cannot"]["settled"]["mean_c"] == pytest.approx(5.0)
    lose = {"mark_c": -30.0, "settled_c": -55.0}
    two = [order(i, state="two_ways_graded", ways={}, graded_ways={"a": {**lose, "cluster": i, "at": 0}, "b": None}) for i in range(150)]
    full += [order(1000 + i) for i in range(150)]
    r = combo.read(full + two, up.combo_counts(full + two))
    assert r["they_cannot"]["pass"] and not r["blank_trades_can_fill_us"]["pass"] and not r["pass"]
    assert core.MIN_FILLS[5] == combo.NEED
