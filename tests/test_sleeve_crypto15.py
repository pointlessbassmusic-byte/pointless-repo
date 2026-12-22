"""Kalshi 15-minute crypto streak sleeve (T-967) and the shared sleeve guards."""
import os

import pytest

from sportsbot.core.types import Order, OrderStatus, Side
from sportsbot.sleeves.base import Guard, SleeveStore, clustered_mean
from sportsbot.sleeves.crypto15 import (WINDOW_S, Crypto15Sleeve, markout, report, streak, ticker_for)

W = 1_797_900_300 - 1_797_900_300 % WINDOW_S      # a window open, 2026-12-22
SER = "KXBTC15M"


class FakeKalshi:
    def __init__(self, history: str = "nnn", book=None):
        """`history`: results of the windows that closed at ..., W-900, W (oldest first)."""
        self.markets, self.books, self.placed, self.canceled, self.tape = {}, {}, [], [], []
        self.venue_orders, self.venue_positions, self.calls = {}, {}, []
        for i, r in enumerate(reversed(history)):
            close = W - i * WINDOW_S
            self.add(SER, close, "finalized", {"y": "yes", "n": "no"}[r])
        self.add(SER, W + WINDOW_S, "active", None)
        self.books[ticker_for(SER, W + WINDOW_S)] = book or {"yes_bid": 0.48, "yes_bid_size": 900.0,
                                                               "no_bid": 0.50, "no_bid_size": 700.0}
        self.reject = False

    def add(self, series, close, status, result):
        t = ticker_for(series, close)
        self.markets[t] = {"ticker": t, "open_ts": close - WINDOW_S, "close_ts": close, "status": status,
                           "result": result}

    def settled(self, series, limit=12):
        self.calls.append("settled")
        return [m for m in self.markets.values() if m["status"] == "finalized" and m["ticker"].startswith(series)]

    def market(self, ticker):
        return self.markets.get(ticker)

    def result(self, ticker):
        m = self.markets.get(ticker)
        return m["result"] if m and m["status"] == "finalized" else None

    def book(self, ticker):
        return dict(self.books[ticker])

    def fee_type(self, series):
        return "quadratic"

    def trades(self, ticker, since, until):
        return list(self.tape)

    def place(self, ticker, side, price, size, expires_ts, client_id):
        self.placed.append(dict(ticker=ticker, side=side, price=price, size=size, expires=expires_ts, cid=client_id))
        if self.reject:
            return Order(client_id=client_id, market_id=ticker, status=OrderStatus.REJECTED, raw={"error": "post only cross"})
        oid = f"o{len(self.placed)}"
        self.venue_orders[oid] = Order(order_id=oid, client_id=client_id, market_id=ticker, size=size, price=price,
                                       side=Side.YES if side == "yes" else Side.NO, status=OrderStatus.OPEN)
        return self.venue_orders[oid].model_copy()

    def order(self, order_id):
        o = self.venue_orders.get(order_id)
        return o.model_copy() if o else None

    def cancel(self, order_id):
        self.canceled.append(order_id)
        o = self.venue_orders[order_id]
        if o.status in (OrderStatus.OPEN, OrderStatus.PARTIAL):
            o.status = OrderStatus.CANCELED
        return True

    def positions(self):
        return dict(self.venue_positions)

    def fill(self, order_id, qty):
        o = self.venue_orders[order_id]
        o.filled = qty
        o.status = OrderStatus.FILLED if qty >= o.size - 1e-9 else OrderStatus.PARTIAL


def live_guard(store, stop=50.0, name="crypto15"):
    g = Guard(name, store, "paper", stop)
    g.armed, g.mode, g.armed_reason = True, "live", "test"
    return g


def make(tmp_path, venue, live=True, **cfg):
    store = SleeveStore(str(tmp_path / "data" / "sleeve_crypto15.sqlite"))
    conf = {"series": [SER], "stake_usd": 1.0, "stop_usd": 50.0, **cfg}
    guard = live_guard(store, conf["stop_usd"]) if live else None
    return Crypto15Sleeve(conf, store, venue, guard), store


def decisions(store):
    return [r["data"]["action"] for r in store.logs("decision")]


# ------------------------------------------------------------------ pure parts
def test_ticker_names_the_close_in_eastern_time():
    assert ticker_for("KXBTC15M", 1797918300) == "KXBTC15M-26DEC220045-45"      # 05:45Z = 00:45 ET
    assert ticker_for("KXBTC15M", 1797914700) == "KXBTC15M-26DEC212345-45"      # 04:45Z = 23:45 ET the day before
    assert ticker_for("KXETH15M", 1797919200) == "KXETH15M-26DEC220100-00"


def test_streak_counts_contiguous_same_results_ending_at_the_last_close():
    rows = [{"close_ts": W - i * WINDOW_S, "result": r} for i, r in enumerate(["no", "no", "no", "yes", "no"])]
    assert streak(rows, W) == (3, "no")
    assert streak(rows[1:], W) == (0, None)                       # the last window is not published yet
    gap = [rows[0], rows[2]]                                      # a missing window ends the run
    assert streak(gap, W) == (1, "no")


def test_clustered_mean_treats_one_window_as_one_observation():
    out = clustered_mean([(1, 0.02, 2.0), (1, 0.02, 2.0), (2, -0.01, 1.0)])
    assert out["n"] == 3 and out["clusters"] == 2 and out["mean"] == pytest.approx(0.014)
    assert clustered_mean([]) is None and clustered_mean([(1, 0.5)])["se"] is None


def test_stake_and_streak_are_held_to_the_registered_range(tmp_path):
    for bad in (0.5, 3.01, 10):
        with pytest.raises(ValueError):
            make(tmp_path, FakeKalshi(), stake_usd=bad)
    with pytest.raises(ValueError):
        make(tmp_path, FakeKalshi(), min_streak=2)


# ------------------------------------------------------------------ the rule
def test_three_same_settlements_post_one_bid_on_the_reversal_side_at_the_best_bid(tmp_path):
    v = FakeKalshi("ynnn")
    s, store = make(tmp_path, v)
    s.step(W + 6)
    assert len(v.placed) == 1
    o = v.placed[0]
    assert o["side"] == "yes" and o["price"] == 0.48             # three "no" -> bid on YES, at its best bid
    assert o["size"] == 2.08 and o["size"] * o["price"] <= 1.0   # floor($1 / 0.48), never above the stake
    assert o["expires"] == W + 120 and o["ticker"] == ticker_for(SER, W + WINDOW_S)
    s.step(W + 8)
    s.step(W + 30)
    assert len(v.placed) == 1 and decisions(store) == ["order"]  # one order per window
    up = FakeKalshi("yyyy")
    s2, _ = make(tmp_path / "b", up)
    s2.step(W + 6)
    assert up.placed[0]["side"] == "no" and up.placed[0]["price"] == 0.50


def test_no_order_without_a_streak_of_three(tmp_path):
    v = FakeKalshi("nnyn n".replace(" ", ""))                     # ... yes, no, no -> streak 2
    s, store = make(tmp_path, v)
    s.step(W + 6)
    assert v.placed == [] and decisions(store) == ["no_streak"]


def test_waits_for_the_settlement_then_gives_up_at_the_deadline(tmp_path):
    v = FakeKalshi("nnn")
    last = ticker_for(SER, W)
    v.markets[last].update(status="closed", result=None)          # closed, result not published
    s, store = make(tmp_path, v)
    s.step(W + 3)
    s.step(W + 5)
    assert v.placed == [] and decisions(store) == []              # undecided: asks again
    v.markets[last].update(status="finalized", result="no")
    s.step(W + 9)
    assert len(v.placed) == 1
    late = FakeKalshi("nnn")
    late.markets[last].update(status="closed", result=None)
    s2, store2 = make(tmp_path / "late", late)
    s2.step(W + 60)
    late.markets[last].update(status="finalized", result="no")
    s2.step(W + 115)                                              # past latest_entry_s: could not rest
    assert late.placed == []


def test_mechanical_refusals_no_bid_crossed_book_rejected(tmp_path):
    v = FakeKalshi("nnn", book={"yes_bid": None, "yes_bid_size": None, "no_bid": 0.5, "no_bid_size": 10.0})
    s, store = make(tmp_path / "a", v)
    s.step(W + 6)
    assert v.placed == [] and decisions(store) == ["no_bid"]
    v = FakeKalshi("nnn", book={"yes_bid": 0.52, "yes_bid_size": 5.0, "no_bid": 0.5, "no_bid_size": 10.0})
    s, store = make(tmp_path / "b", v)
    s.step(W + 6)
    assert v.placed == [] and decisions(store) == ["crossed_book"]
    v = FakeKalshi("nnn")
    v.reject = True
    s, store = make(tmp_path / "c", v)
    s.step(W + 6)
    s.step(W + 9)
    assert len(v.placed) == 1 and decisions(store) == ["rejected"] and store.positions("live") == []


def test_unfilled_order_is_cancelled_at_two_minutes(tmp_path):
    v = FakeKalshi("nnn")
    s, store = make(tmp_path, v)
    s.step(W + 6)
    s.step(W + 60)
    assert v.canceled == []
    s.step(W + 120)
    assert v.canceled == ["o1"]
    assert store.orders("live")[0]["status"] == "done" and store.positions("live") == []
    s.step(W + 125)
    assert v.canceled == ["o1"]                                   # cancelled once


def test_fill_is_booked_logged_each_second_and_held_to_settlement(tmp_path):
    v = FakeKalshi("nnn")
    s, store = make(tmp_path, v)
    s.step(W + 6)
    v.fill("o1", 2.08)
    s.step(W + 20)
    pos = store.positions("live", open_only=True)
    assert len(pos) == 1 and pos[0]["side"] == "yes" and pos[0]["size"] == 2.08
    assert pos[0]["cost"] == pytest.approx(2.08 * 0.48)
    v.books[pos[0]["market"]] = {"yes_bid": 0.50, "yes_bid_size": 1.0, "no_bid": 0.48, "no_bid_size": 1.0}
    for t in range(21, 20 + 330):
        s.step(W + t)
    books = store.logs("book")
    assert 298 <= len(books) <= 301                               # one a second for five minutes, then it stops
    assert v.canceled == []                                       # a filled order is not cancelled
    assert markout(store, pos[0]) == pytest.approx(0.51 - 0.48)   # our side's mid 60 s later, minus the price paid
    s.step(W + 600)
    assert len(store.positions("live", open_only=True)) == 1      # held: nothing sells it
    close = W + WINDOW_S
    v.markets[pos[0]["market"]].update(status="finalized", result="yes")
    s.step(close + 5)
    done = store.positions("live")[0]
    assert done["closed"] and done["pnl"] == pytest.approx(2.08 * (1 - 0.48)) and done["how"] == "settled yes"
    rep = report(store, "live", 50.0)
    assert rep["fills"] == 1 and rep["settled"] == 1 and rep["markout60_per_contract"]["mean"] == pytest.approx(0.03)


def test_partial_fill_then_cancel_books_only_what_filled(tmp_path):
    v = FakeKalshi("nnn")
    s, store = make(tmp_path, v)
    s.step(W + 6)
    v.fill("o1", 1.0)
    s.step(W + 30)
    v.fill("o1", 1.5)                                             # more arrives before the deadline
    s.step(W + 121)
    pos = store.positions("live")[0]
    assert pos["size"] == 1.5 and v.canceled == ["o1"] and store.orders("live")[0]["status"] == "done"
    v.markets[pos["market"]].update(status="finalized", result="no")
    s.step(W + WINDOW_S + 5)
    assert store.positions("live")[0]["pnl"] == pytest.approx(-1.5 * 0.48)


def test_unreadable_order_is_never_guessed(tmp_path):
    v = FakeKalshi("nnn")
    s, store = make(tmp_path, v)
    s.step(W + 6)
    real = v.order
    v.order = lambda oid: None
    s.step(W + 121)
    assert store.orders("live")[0]["status"] == "resting"         # cancelled at the venue, fate unknown: still open
    v.fill("o1", 2.08)
    v.order = real
    s.step(W + 123)
    assert store.positions("live")[0]["size"] == 2.08             # the fill that raced the cancel is booked


# ------------------------------------------------------------------ guards
def test_paper_sends_nothing_and_fills_only_on_a_strict_through_print(tmp_path):
    v = FakeKalshi("nnn")
    s, store = make(tmp_path, v, live=False)
    assert s.mode == "paper"
    s.step(W + 6)
    assert v.placed == [] and len(store.orders("paper")) == 1
    v.tape = [{"yes_price": 0.48, "size": 50.0, "taker": "no"}]   # at our price: not through
    s.step(W + 121)
    assert store.orders("paper")[0]["status"] == "done" and store.positions("paper") == []
    v2 = FakeKalshi("nnn")
    s2, store2 = make(tmp_path / "b", v2, live=False)
    s2.step(W + 6)
    v2.tape = [{"yes_price": 0.47, "size": 50.0, "taker": "no"}]  # sold through our bid
    s2.step(W + 121)
    assert store2.orders("paper")[0]["status"] == "filled" and len(store2.positions("paper")) == 1
    assert v2.placed == [] and v2.canceled == []


def test_kill_switch_file_blocks_new_orders(tmp_path):
    v = FakeKalshi("nnn")
    s, store = make(tmp_path, v)
    open(os.path.join(tmp_path, "data", "KILL_SWITCH"), "w").close()
    s.step(W + 6)
    assert v.placed == [] and decisions(store) == ["blocked"]


def test_permanent_stop_latches_at_the_loss_limit_and_never_clears(tmp_path):
    v = FakeKalshi("nnn")
    s, store = make(tmp_path, v, stop_usd=2.0)
    for i in range(2):                                            # two settled losers: -$2
        pid = store.open_position("live", f"T{i}", "yes", 2.0, 0.5, 1.0, W - 5000, raw={"window_close": W - 4000})
        store.update_position(pid, closed=W - 3000, proceeds=0.0, pnl=-1.0, how="settled no")
    s.step(W + 6)
    assert v.placed == [] and decisions(store) == ["blocked"]
    assert s.guard.stopped()["realised_loss"] == 2.0
    pid = store.open_position("live", "T9", "yes", 2.0, 0.5, 1.0, W, raw={})
    store.update_position(pid, closed=W + 1, proceeds=11.0, pnl=10.0, how="settled yes")
    assert s.guard.blocked().startswith("permanent stop")         # winning later does not reopen it


def test_budget_never_lets_open_risk_pass_the_stop(tmp_path):
    v = FakeKalshi("nnn")
    s, store = make(tmp_path, v, stop_usd=1.5)
    pid = store.open_position("live", "T0", "yes", 2.0, 0.5, 1.0, W - 5000, raw={"window_close": W + 9999})
    assert pid and not s.guard.room(0.99) and s.guard.room(0.5)
    s.step(W + 6)
    assert v.placed == [] and decisions(store) == ["no_room"]


def test_venue_position_the_book_lacks_blocks_entries_after_two_checks(tmp_path):
    v = FakeKalshi("nnnn")
    s, store = make(tmp_path, v)
    v.venue_positions = {f"{SER}-26DEC229999-99": 3.0}
    s._reconcile(W - 200)
    assert s.guard.mismatch is None                               # once could be a fill in flight
    s._reconcile(W - 100)
    assert "venue +3.00 book +0.00" in s.guard.mismatch
    s.step(W + 6)
    assert v.placed == [] and decisions(store) == ["blocked"]
    v.venue_positions = {}
    s._reconcile(W + 200)
    assert s.guard.mismatch is None


def test_not_armed_means_paper_whatever_the_config_says(tmp_path, monkeypatch):
    monkeypatch.delenv("SPORTSBOT_LIVE", raising=False)
    monkeypatch.delenv("SPORTSBOT_LIVE_COMMIT", raising=False)
    store = SleeveStore(str(tmp_path / "s.sqlite"))
    assert Guard("x", store, "live", 50.0).mode == "paper"
    monkeypatch.setenv("SPORTSBOT_LIVE", "1")
    assert Guard("x", store, "live", 50.0).mode == "paper"        # no commit pin: golive_sleeve.sh only
    from sportsbot.bot import livegate
    monkeypatch.setenv("SPORTSBOT_LIVE_COMMIT", "abc123")
    monkeypatch.setattr(livegate, "checkout_head", lambda repo=None: "abc123")
    assert Guard("x", store, "live", 50.0).mode == "live"
    assert Guard("x", store, "paper", 50.0).mode == "paper"
    monkeypatch.setattr(livegate, "checkout_head", lambda repo=None: "def456")
    assert Guard("x", store, "live", 50.0).mode == "paper"        # the daily pull moved the code: paper


def test_restart_resumes_a_resting_order_and_keeps_one_order_per_window(tmp_path):
    v = FakeKalshi("nnn")
    s, store = make(tmp_path, v)
    s.step(W + 6)
    s2 = Crypto15Sleeve(s.cfg, store, v, live_guard(store))       # the process restarted
    s2.step(W + 30)
    assert len(v.placed) == 1
    v.fill("o1", 2.08)
    s2.step(W + 121)
    assert store.positions("live")[0]["size"] == 2.08


def test_a_window_the_sleeve_missed_is_refilled_from_the_venue_list(tmp_path):
    v = FakeKalshi("nnnn")
    s, store = make(tmp_path, v)
    s._results[SER] = {W - 3 * WINDOW_S: "no", W - 2 * WINDOW_S: "no"}    # W - 900 was never read
    s.step(W + 6)
    assert len(v.placed) == 1 and v.placed[0]["side"] == "yes"            # the streak of 4 is still seen
    assert store.logs("decision")[0]["data"]["streak"] == 4
