"""Kalshi 15-minute crypto streak sleeve (T-967) and the shared sleeve guards."""
import os

import pytest

from sportsbot.core.types import Order, OrderStatus, Side
from sportsbot.sleeves.base import Guard, SleeveStore, clustered_mean
from sportsbot.sleeves.crypto15 import (COINS, DEFAULT_SERIES, PAPER_COINS, WINDOW_S, Crypto15Sleeve, KalshiCryptoVenue, NotUpDown,
                                        event_for, markout, report, streak, ticker_for)

W = 1_797_900_300 - 1_797_900_300 % WINDOW_S      # a window open, 2026-12-22
SER = "KXBTC15M"


class FakeKalshi:
    def __init__(self, history: str = "nnn", book=None):
        """`history`: results of the windows that closed at ..., W-900, W (oldest first)."""
        self.markets, self.books, self.placed, self.canceled, self.tape = {}, {}, [], [], []
        self.venue_orders, self.venue_positions, self.calls, self.not_updown = {}, {}, [], set()
        self.not_listed_yet, self.list_down = {W}, False
        for i, r in enumerate(reversed(history)):
            close = W - i * WINDOW_S
            self.add(SER, close, "finalized", {"y": "yes", "n": "no"}[r])
        self.add(SER, W + WINDOW_S, "active", None)
        self.books[ticker_for(SER, W + WINDOW_S)] = book or {"yes_bid": 0.48, "yes_bid_size": 900.0,
                                                               "no_bid": 0.50, "no_bid_size": 700.0}
        self.reject = False

    def add(self, series, close, status, result, suffix=None, lag=None):
        t = ticker_for(series, close) if suffix is None else f"{event_for(series, close)}-{suffix}"
        self.markets[t] = {"ticker": t, "open_ts": close - WINDOW_S, "close_ts": close, "status": status,
                           "result": result, "lag_s": lag}

    def settled(self, series, limit=12):
        """The venue's list, as a read early in a window finds it: without the window that just closed."""
        self.calls.append("settled")
        if self.list_down:
            raise RuntimeError("list read failed")
        return [dict(m) for m in self.markets.values() if m["status"] == "finalized"
                and m["ticker"].startswith(series) and m["close_ts"] not in self.not_listed_yet]

    def market(self, ticker):
        return self.markets.get(ticker)

    def window(self, series, close_ts):
        """Found by event, as the venue does: whatever the ticker's last part is."""
        self.calls.append(("window", series, close_ts))
        if series in self.not_updown:
            raise NotUpDown(f"{series}: 5 market(s)")
        return next((dict(m) for m in self.markets.values()
                     if m["ticker"].startswith(series + "-") and m["close_ts"] == close_ts), None)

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

    def find(self, ticker, client_id):
        return next((o.model_copy() for o in self.venue_orders.values() if o.client_id == client_id), None)

    def fill_time(self, order_id):
        return getattr(self, 'filled_at', None)

    def cancel(self, order_id, ticker):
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
    assert 298 <= len(books) <= 316                               # one a second for five minutes, then it stops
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
    store.put_order(client_id="x", ts=W, mode="live", market=f"{SER}-26DEC229999-99", grp=SER, side="yes",
                    purpose="entry", price=0.4, size=1, status="rejected")        # a market this book did trade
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


# ------------------------------------------------ every 15-minute market (operator, 2026-12-22)
def test_the_list_is_every_price_up_down_series_and_none_of_the_other_products():
    assert len(DEFAULT_SERIES) == len(set(DEFAULT_SERIES)) == 50
    for must in ("KXBTC15M", "KXGOLD15M", "KXWTI15M", "KXEURUSD15M", "KXINX15M", "KX10YRRATE15M"):
        assert must in DEFAULT_SERIES
    for never in ("KXCRYPTOLEAD15M", "KXCRYPTOCOMP15M", "KXKPOWMID15M", "KXGBPUSD15MTEST"):
        assert never not in DEFAULT_SERIES
    import yaml
    cfg = yaml.safe_load(open("config/sleeve_crypto15.yaml"))
    other = yaml.safe_load(open("config/sleeve_other15.yaml"))
    assert tuple(cfg["series"]) == COINS and set(PAPER_COINS) == {"KXXRP15M", "KXDOGE15M"} and cfg["stake_usd"] == 1.0 and cfg["stop_usd"] == 250.0
    both = list(cfg["series"]) + list(other["series"])
    assert len(both) == len(set(both)) and set(both) == set(DEFAULT_SERIES)                # every market, in exactly one
    assert other["mode"] == "paper" and other["record_only"] is True and other["db"] != cfg["db"]


# ------------------------------------------------ coins live, everything else on paper (operator, 2026-12-23)
def test_no_market_but_a_coin_can_take_a_real_order(tmp_path):
    for i, bad in enumerate(({"series": [SER, "KXGOLD15M"]}, {"series": ["KXEURUSD15M"]}, {"record_only": True})):
        with pytest.raises(ValueError, match="paper only"):
            make(tmp_path / str(i), fx_venue("nnn"), **bad)
    v = fx_venue("nnn")                                           # and at the order itself, should a list ever change
    s, store = make(tmp_path / "x", v)
    s.series = ("KXEURUSD15M",)
    s.step(W + 20)
    assert v.placed == [] and decisions(store) == ["paper_only"] and store.orders("live") == []


def test_the_paper_record_of_the_other_markets_is_never_ended_by_a_loss_limit(tmp_path):
    v = fx_venue("nnn")
    s, store = make(tmp_path, v, live=False, series=["KXEURUSD15M"], record_only=True, wide_stake_usd=0.99)
    pid = store.open_position("paper", "KXEURUSD15M-X", "no", 200, 0.5, 100.0, W - 2000, grp="KXEURUSD15M", raw={"arm": "wide15"})
    store.update_position(pid, closed=W - 1000, proceeds=0.0, pnl=-100.0, how="settle")
    s.step(W + 20)
    assert v.placed == [] and [o["price"] for o in store.orders("paper")] == [0.40] and s.name == "other15"


def test_a_bet_still_open_in_a_market_now_on_paper_is_not_a_mismatch(tmp_path):
    v = FakeKalshi("nnn")
    s, store = make(tmp_path, v)
    store.put_order(client_id="old", ts=W, mode="live", market="KXGOLD15M-X", grp="KXGOLD15M", side="yes", purpose="entry", price=0.5,
                    size=2.0, filled=2.0, fill_price=0.5, fee=0.0, status="filled", order_id="o9", raw={})
    store.open_position("live", "KXGOLD15M-X", "yes", 2.0, 0.5, 1.0, W, grp="KXGOLD15M", raw={"window_close": W + 9000})
    v.venue_positions = {"KXGOLD15M-X": 2.0}
    s._reconcile(W + 200)
    s._reconcile(W + 270)
    assert s.guard.mismatch is None


def test_event_ticker_is_the_series_and_the_eastern_close():
    assert event_for("KXEURUSD15M", 1797927300) == "KXEURUSD15M-26DEC220315"     # 08:15Z = 03:15 ET
    assert event_for("KXBTC15M", 1797914700) == "KXBTC15M-26DEC212345"           # 04:45Z = 23:45 ET the day before
    assert ticker_for("KXBTC15M", 1797927300).startswith(event_for("KXBTC15M", 1797927300) + "-")


def fx_venue(history="nnn"):
    """A currency pair: Kalshi ends its market tickers in -30 whatever the minute."""
    v = FakeKalshi(history)
    v.markets.clear()
    for i, r in enumerate(reversed(history)):
        v.add("KXEURUSD15M", W - i * WINDOW_S, "finalized", {"y": "yes", "n": "no"}[r], suffix="30")
    v.add("KXEURUSD15M", W + WINDOW_S, "active", None, suffix="30")
    v.books[f"{event_for('KXEURUSD15M', W + WINDOW_S)}-30"] = {"yes_bid": 0.40, "yes_bid_size": 50.0,
                                                               "no_bid": 0.58, "no_bid_size": 70.0}
    return v


def test_a_window_is_found_by_its_event_whatever_the_ticker_ends_in(tmp_path):
    v = fx_venue("nnn")
    s, store = make(tmp_path, v, live=False, series=["KXEURUSD15M"])
    s.step(W + 20)
    (o,) = store.orders("paper")
    assert o["market"] == f"{event_for('KXEURUSD15M', W + WINDOW_S)}-30" and v.placed == []
    assert o["side"] == "yes" and o["price"] == 0.40 and o["size"] == 2.47        # $0.99: not a registered coin
    assert o["raw"]["s_into_window"] == 20.0


def test_a_window_is_first_asked_for_just_after_its_series_usually_settles(tmp_path):
    """Asking sooner parks the unsettled answer in the venue's edge cache for 5 s (the first live
    order went out 10 s into its window); asking every series at once was refused 79 times in one
    window of the paper run. The venue stamps each settlement: that is the schedule."""
    v = FakeKalshi("nnn")
    for m in v.markets.values():
        m["lag_s"] = 19.4 if m["close_ts"] == W - WINDOW_S else 18.9       # a commodity: readable ~19 s after the close
    s, store = make(tmp_path, v)
    s.step(W + 0.5)
    assert v.calls == []                                          # nothing in a window's first second
    s.step(W + 1)
    assert v.calls == ["settled"]                                 # the windows before, and how long each took
    for t in (5, 10, 19.6):
        s.step(W + t)
    assert v.calls == ["settled"] and v.placed == []              # 19.4 + 0.3: not before
    s.step(W + 19.8)
    assert ("window", SER, W) in v.calls and len(v.placed) == 1
    assert store.get_kv("settle_lags")[SER] == [18.9, 19.4, 18.9] and v.calls.count("settled") == 1
    s2 = Crypto15Sleeve(s.cfg, store, FakeKalshi("nnn"), live_guard(store))
    assert s2._ask_at(SER) == pytest.approx(19.7)                 # and a restart keeps what was learned
    fresh = FakeKalshi("nnn")                                     # no stamps to learn from: the configured floor
    s3, _ = make(tmp_path / "fresh", fresh)
    s3.step(W + 4.9)
    assert ("window", SER, W) not in fresh.calls
    s3.step(W + 5.0)
    assert ("window", SER, W) in fresh.calls and len(fresh.placed) == 1


def test_a_failed_history_read_is_not_a_streak_of_one(tmp_path):
    """Three in a row with the list unreadable must wait for the list, never decide 'no streak'."""
    v = FakeKalshi("nnn")
    v.list_down = True
    s, store = make(tmp_path, v)
    for t in (5, 6, 7):
        s.step(W + t)
    assert decisions(store) == [] and v.placed == []
    v.list_down = False
    s.step(W + 20)                                                # still inside the list read's 20 s spacing
    assert v.placed == []
    s.step(W + 26)
    assert len(v.placed) == 1 and decisions(store) == ["order"]
    start = FakeKalshi("n")                                       # a session's first window: the list reads, and is short
    s2, store2 = make(tmp_path / "start", start)
    s2.step(W + 20)
    assert decisions(store2) == ["no_streak"]


def test_refused_reads_back_off_and_are_counted_once_a_window(tmp_path):
    v = FakeKalshi("nnn")
    real = v.window
    refuse = {"on": True}

    def window(series, close_ts):
        if refuse["on"]:
            v.calls.append(("refused", series, close_ts))
            raise _http(429)
        return real(series, close_ts)
    v.window = window
    s, store = make(tmp_path, v)
    for t in (5, 6, 7, 8.1, 9, 11.2):
        s.step(W + t)
    assert [c[0] for c in v.calls if c != "settled"] == ["refused", "refused", "refused"]   # 5, 8.1, 11.2: three s apart
    assert store.logs("error") == [] and store.logs("refused") == []
    refuse["on"] = False
    s.step(W + 15)
    assert len(v.placed) == 1
    s.step(W + WINDOW_S + 2)
    row = store.logs("refused")[0]["data"]
    assert row["reads_refused"] == 3 and len(store.logs("refused")) == 1
    rep = report(store, "live", 50.0)
    assert rep["reads_refused_last_hour"] == 0                   # that window is hours old on the real clock
    assert rep["by_arm"] == {"t967": {"orders": 1, "filled_orders": 0, "realised_pnl": 0.0}}
    assert store.orders("live")[0]["raw"]["arm"] == "t967"


def test_a_series_with_no_market_is_asked_once_a_window_and_wakes_when_one_appears(tmp_path):
    v = FakeKalshi("nnn")
    s, store = make(tmp_path, v, series=[SER, "KXTON15M"])
    for t in (5, 6, 7, 30, 100):
        s.step(W + t)
    asked = [c for c in v.calls if c[0] == "window" and c[1] == "KXTON15M"]
    assert len(asked) == 1 and len(v.placed) == 1                # one read, and the running series still trades
    assert store.get_kv("series_idle") == ["KXTON15M"]
    assert [r["data"]["state"] for r in store.logs("series")] == ["no market on the venue"]
    s.step(W + 200)
    assert len([c for c in v.calls if c[1:2] == ("KXTON15M",)]) == 1      # not in the first five minutes
    s.step(W + 301)
    s.step(W + 400)
    assert len([c for c in v.calls if c[1:2] == ("KXTON15M",)]) == 2      # once a window
    v.add("KXTON15M", W + 2 * WINDOW_S, "active", None)       # Kalshi starts running it
    s.step(W + WINDOW_S + 301)
    assert store.get_kv("series_idle") == []
    assert [r["data"]["state"] for r in store.logs("series")][-1] == "running"
    s2 = Crypto15Sleeve({**s.cfg, "series": [SER, "KXTON15M"]}, store, v, live_guard(store))
    assert s2._idle == set()                                     # and a restart remembers which are idle


def test_idle_series_stay_idle_across_a_restart(tmp_path):
    v = FakeKalshi("nnn")
    s, store = make(tmp_path, v, series=[SER, "KXTON15M"])
    s.step(W + 5)
    s2 = Crypto15Sleeve(s.cfg, store, v, live_guard(store))
    assert s2._idle == {"KXTON15M"}
    n = len(v.calls)
    s2.step(W + 30)
    assert not [c for c in v.calls[n:] if c[1:2] == ("KXTON15M",)]         # no read at the open after a restart


def test_a_series_that_is_not_one_up_down_market_is_skipped_and_said(tmp_path):
    v = FakeKalshi("nnn")
    v.not_updown.add("KXBCH15M")
    s, store = make(tmp_path, v, series=["KXBCH15M", SER])
    for t in (5, 6, 7):
        s.step(W + t)
    assert len(v.placed) == 1 and v.placed[0]["ticker"].startswith(SER)
    assert len([c for c in v.calls if c[1:2] == ("KXBCH15M",)]) == 1   # asked once, then left alone
    assert store.logs("series")[0]["data"]["state"].startswith("not an Up/Down window")


def test_session_end_no_next_window_is_recorded_and_the_series_goes_idle(tmp_path):
    v = FakeKalshi("nnn")
    v.markets.pop(ticker_for(SER, W + WINDOW_S))                 # the streak is there, the next window is not
    s, store = make(tmp_path, v)
    s.step(W + 20)
    s.step(W + 21)
    assert v.placed == [] and decisions(store) == ["no_market"] and store.get_kv("series_idle") == [SER]


def test_a_window_asked_in_time_and_never_answered_is_counted_as_missed(tmp_path):
    v = FakeKalshi("nnn")
    v.markets[ticker_for(SER, W)].update(status="closed", result=None)
    s, store = make(tmp_path, v)
    s.step(W + 60)
    s.step(W + 115)
    s.step(W + 116)
    assert decisions(store) == ["no_result_in_time"] and v.placed == []
    late = FakeKalshi("nnn")                                      # a process that starts mid-window missed nothing
    s2, store2 = make(tmp_path / "late", late)
    s2.step(W + 400)
    assert decisions(store2) == []
    slow = FakeKalshi("nnn")                                      # the streak was read, the new market never opened
    slow.markets[ticker_for(SER, W + WINDOW_S)].update(status="initialized")
    s3, store3 = make(tmp_path / "slow", slow)
    s3.step(W + 30)
    s3.step(W + 111)
    assert decisions(store3) == ["market_not_open_in_time"] and slow.placed == []
    rep = report(store3, "live", 50.0)
    assert rep["last_hour"] == {"windows_judged": 1, "orders": 0, "missed": 1}


class FakeReader:
    """Stands in for KalshiClient: answers by path, counts signed reads."""
    api_key_id, private_key_path, base = "kid", "/k.pem", "https://prod"

    def __init__(self, answers):
        self.answers, self.seen = answers, []

    def _request_once(self, method, path, params=None, json_body=None, auth=False):
        self.seen.append((path, auth))
        a = self.answers[path.split("/trade-api/v2", 1)[1]]
        a = a.pop(0) if isinstance(a, list) else a
        if isinstance(a, Exception):
            raise a
        return a


def _http(status):
    import httpx

    from sportsbot.exchanges.kalshi import KalshiClientError
    req = httpx.Request("GET", "https://prod/x")
    resp = httpx.Response(status, request=req)
    return (httpx.HTTPStatusError("rate limited", request=req, response=resp) if status == 429
            else KalshiClientError(f"kalshi {status}", request=req, response=resp))


def _mk(ticker, close, **kw):
    from sportsbot.sleeves.base import iso
    return {"ticker": ticker, "open_time": iso(close - WINDOW_S), "close_time": iso(close), "status": "active",
            "result": "", "market_type": "binary", "strike_type": "greater_or_equal", **kw}


def test_venue_window_accepts_one_binary_market_on_the_grid_and_nothing_else():
    ev = f"/events/{event_for('KXEURUSD15M', W)}"
    one = {"event": {}, "markets": [_mk(f"{event_for('KXEURUSD15M', W)}-30", W, status="finalized", result="yes")]}
    v = KalshiCryptoVenue(trader=FakeReader({}), reader=FakeReader({ev: one}))
    row = v.window("KXEURUSD15M", W)
    assert row["ticker"].endswith("-30") and row["result"] == "yes" and row["open_ts"] == W - WINDOW_S
    race = {"markets": [_mk(f"{event_for('KXCRYPTOLEAD15M', W)}-{c}", W) for c in ("BTC", "ETH", "SOL")]}
    odd = {"markets": [_mk(f"{event_for('KXKPOWMID15M', W)}-UD", W, open_time="2026-12-22T00:01:31Z")]}
    other = {"markets": [_mk("KXGBPUSD15MTEST-26DEC220315-30", W)]}
    for series, answer in (("KXCRYPTOLEAD15M", race), ("KXKPOWMID15M", odd), ("KXGBPUSD15M", other)):
        v = KalshiCryptoVenue(trader=FakeReader({}), reader=FakeReader({f"/events/{event_for(series, W)}": answer}))
        with pytest.raises(NotUpDown):
            v.window(series, W)
    gone = KalshiCryptoVenue(trader=FakeReader({}), reader=FakeReader({f"/events/{event_for('KXADA15M', W)}": _http(404)}))
    assert gone.window("KXADA15M", W) is None


def test_a_read_the_shared_address_budget_refuses_is_sent_once_signed():
    ev = f"/events/{event_for(SER, W)}"
    ok = {"markets": [_mk(ticker_for(SER, W), W)]}
    r = FakeReader({ev: [_http(429), ok]})
    v = KalshiCryptoVenue(trader=FakeReader({}), reader=r)
    assert v.window(SER, W)["ticker"] == ticker_for(SER, W)
    assert [a for _, a in r.seen] == [False, True] and v.signed_reads == 1
    demo = FakeReader({})
    demo.base = "https://demo"                                    # keys for another exchange: never signed
    r2 = FakeReader({ev: [_http(429), ok]})
    v2 = KalshiCryptoVenue(trader=demo, reader=r2)
    import httpx
    with pytest.raises(httpx.HTTPStatusError):
        v2.window(SER, W)
    assert [a for _, a in r2.seen] == [False]
    r3 = FakeReader({ev: [_http(429), ok]})
    r3.api_key_id = None                                          # paper, no keys
    with pytest.raises(httpx.HTTPStatusError):
        KalshiCryptoVenue(trader=FakeReader({}), reader=r3).window(SER, W)


def test_hourly_read_names_15_minute_series_the_test_does_not_trade(tmp_path):
    v = FakeKalshi("nnn")
    v.fifteen_minute_series = lambda: [{"ticker": SER, "title": "BTC 15 min"},
                                       {"ticker": "KXNEW15M", "title": "New 15 min"}]
    s, store = make(tmp_path, v)
    s._coverage(W + 60)                                           # never in a window's first minutes
    assert store.get_kv("venue_15m") is None
    s._coverage(W + 400)
    assert [x["ticker"] for x in store.get_kv("venue_15m")["not_traded"]] == ["KXNEW15M"]
    assert len(store.logs("coverage")) == 1
    s._coverage(W + 500)
    assert len(store.logs("coverage")) == 1                       # hourly, and a row only when the list changes
    assert report(store, "live", 50.0)["on_kalshi_not_traded"] == ["KXNEW15M (New 15 min)"]


def test_every_window_gets_an_order_and_one_with_no_run_of_three_gets_the_minimum(tmp_path):
    v = FakeKalshi("yny")                                         # a run of one "yes"
    s, store = make(tmp_path, v, explore_stake_usd=0.50)
    s.step(W + 20)
    assert len(v.placed) == 1 and v.placed[0]["side"] == "no" and v.placed[0]["size"] == 1.0    # $0.50 at 0.50
    assert store.orders("live")[0]["raw"]["arm"] == "explore" and decisions(store) == ["order"]
    v2 = FakeKalshi("nnn")                                        # the registered run keeps the registered size and arm
    s2, store2 = make(tmp_path / "b", v2, explore_stake_usd=0.10)
    s2.step(W + 20)
    assert v2.placed[0]["size"] == 2.08 and store2.orders("live")[0]["raw"]["arm"] == "t967"
    with pytest.raises(ValueError):
        make(tmp_path / "c", FakeKalshi("nnn"), explore_stake_usd=1.0)
    import yaml
    assert yaml_cfg()["explore_stake_usd"] == 0.0                 # with real money the breakaway rule took its place
    assert yaml.safe_load(open("config/sleeve_other15.yaml"))["explore_stake_usd"] == 0.50


def test_the_wider_arms_have_their_own_stop_and_never_end_the_registered_test(tmp_path):
    v = FakeKalshi("yny")
    s, store = make(tmp_path, v, explore_stake_usd=0.10, wide_stop_usd=20.0)
    pid = store.open_position("live", "KXGOLD15M-X", "no", 40, 0.5, 20.0, W - 2000, grp="KXGOLD15M", raw={"arm": "wide15"})
    store.update_position(pid, closed=W - 1000, proceeds=0.0, pnl=-20.0, how="settle")
    s.step(W + 20)
    assert v.placed == [] and decisions(store) == ["wide_stopped"] and store.get_kv("wide_stopped:live")
    v2 = FakeKalshi("nnn")                                        # the registered arm still trades on the same book
    s2 = Crypto15Sleeve(s.cfg, store, v2, live_guard(store))
    store.set_kv(f"decided:{SER}", 0)
    s2.step(W + 20)
    assert len(v2.placed) == 1 and store.orders("live")[-1]["raw"]["arm"] == "t967"
    assert yaml_cfg()["wide_stop_usd"] == 85.0                    # $17 at the fresh start, $34, then this on 2026-12-28


def yaml_cfg():
    import yaml
    return yaml.safe_load(open("config/sleeve_crypto15.yaml"))


# ------------------------------------------------ audit fixes of 2026-12-22
def test_a_lost_answer_keeps_the_order_counted_and_finds_it_by_client_id(tmp_path):
    v = FakeKalshi("nnn")
    real = v.place

    def lost(*a, **k):
        real(*a, **k)                                             # it reached the venue; the answer did not come back
        return Order(client_id=a[-1], market_id=a[0], status=OrderStatus.REJECTED,
                     raw={"error": "timed out", "unknown": True})
    v.place = lost
    s, store = make(tmp_path, v)
    s.step(W + 20)
    o = store.orders("live")[0]
    assert decisions(store) == ["unconfirmed"] and o["status"] == "resting" and not o["order_id"]
    assert store.resting_cost("live") > 0.9                       # held against the $50 stop
    v.fill("o1", o["size"])
    v.filled_at = W + 20.4
    s.step(W + 23)
    pos = store.positions("live")[0]
    assert store.orders("live")[0]["status"] == "filled" and pos["opened"] == W + 20.4       # the venue's fill time
    assert len(v.placed) == 1


def test_a_lost_answer_with_no_order_at_the_venue_is_closed_only_after_it_would_have_expired(tmp_path):
    v = FakeKalshi("nnn")
    v.place = lambda *a, **k: Order(status=OrderStatus.REJECTED, raw={"error": "x", "unknown": True})
    s, store = make(tmp_path, v)
    s.step(W + 20)
    s.step(W + 170)
    assert store.orders("live")[0]["status"] == "resting"
    s.step(W + 185)
    assert store.orders("live")[0]["status"] == "rejected" and v.canceled == []


def test_kalshi_client_tells_refused_from_unknown():
    import httpx

    from sportsbot.exchanges.kalshi import KalshiClient
    req = httpx.Request("POST", "https://x")

    def err(code, text=""):
        return httpx.HTTPStatusError("e", request=req, response=httpx.Response(code, text=text, request=req))
    unk = KalshiClient._create_unknown
    assert unk(httpx.ReadTimeout("t", request=req)) and unk(err(503)) and unk(err(408))
    assert unk(err(409, "order_already_exists"))
    assert not any(unk(err(c)) for c in (400, 403, 404, 409, 410, 429)) and not unk(RuntimeError("no key"))
    import json
    assert unk(json.JSONDecodeError("x", "", 0))                  # answered, unreadable: the order may exist


def test_a_late_increment_after_settlement_books_only_the_increment(tmp_path):
    v = FakeKalshi("nnn")
    s, store = make(tmp_path, v)
    s.step(W + 20)
    rec = store.orders("live")[0]
    s._book_fill(rec, 1.0, W + 30)
    store.update_position(store.positions("live")[0]["id"], closed=W + 900, proceeds=1.0, pnl=0.5, how="x")
    s._book_fill(rec, 1.5, W + 910)
    assert [p["size"] for p in store.positions("live")] == [1.0, 0.5]


def test_the_two_minute_cancel_and_the_stop_are_not_config_choices(tmp_path):
    for i, bad in enumerate(({"cancel_after_s": 300}, {"latest_entry_s": 200}, {"stop_usd": 251.0},
                             {"wide_stop_usd": 86.0}, {"window_usd": 101.0}, {"window_usd": 0}, {"series": ["KXCRYPTOLEAD15M"]})):
        with pytest.raises(ValueError):
            make(tmp_path / str(i), FakeKalshi("nnn"), **bad)


def test_a_refused_key_pauses_new_orders(tmp_path):
    v = FakeKalshi("nnn")
    v.place = lambda *a, **k: Order(status=OrderStatus.REJECTED,
                                    raw={"error": "401", "unknown": False, "http_status": 401})
    s, store = make(tmp_path, v)
    s.step(W + 20)
    assert decisions(store) == ["rejected"] and "refused the key" in s.guard.blocked()
    s.guard.key_refused_at -= 901
    assert s.guard.blocked() is None
    s.guard.note_answer({"http_status": 400})
    assert s.guard.blocked() is None


def test_the_clock_is_judged_when_the_order_is_sent(tmp_path, monkeypatch):
    v = FakeKalshi("nnn")
    s, store = make(tmp_path, v)
    s._real_clock = True
    monkeypatch.setattr("sportsbot.sleeves.crypto15.time.time", lambda: W + 112.0)     # the reads were slow
    s._entry(SER, W + 109)
    assert v.placed == [] and decisions(store) == ["too_late_to_rest"]


def test_a_kalshi_fill_and_its_position_are_written_together(tmp_path, monkeypatch):
    v = FakeKalshi("nnn")
    s, store = make(tmp_path, v)
    s.step(W + 20)

    def crash(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(store, "open_position", crash)
    with pytest.raises(KeyboardInterrupt):
        s._book_fill(store.orders("live")[0], 1.0, W + 25)
    assert SleeveStore(store.path).orders("live")[0]["filled"] == 0.0     # so the next poll books it again


def test_each_open_fill_is_priced_every_minute_for_the_exit_study_and_nothing_is_sent(tmp_path):
    v = FakeKalshi("nnn")
    s, store = make(tmp_path, v, series=[SER, "KXETH15M"])
    s.step(W + 20)
    v.fill("o1", store.orders("live")[0]["size"])
    s.step(W + 22)
    placed = len(v.placed)
    eth = ticker_for("KXETH15M", W + WINDOW_S)
    v.books[eth] = {"yes_bid": 0.60, "yes_bid_size": 5.0, "no_bid": 0.38, "no_bid_size": 5.0}
    for t in range(60, 900, 20):
        s.step(W + t)
    rows = [r["data"] for r in store.logs("minute")]
    assert [r["minute"] for r in rows] == list(range(2, 14))      # once each, minutes 2 to 13
    r = rows[0]
    assert (r["side"], r["bid"], r["ask"], r["bid_size"]) == ("yes", 0.48, 0.5, 900.0) and r["arm"] == "t967"
    assert r["peers_yes_mid"] == {SER: 0.49, "KXETH15M": 0.61}
    assert len(v.placed) == placed == 1 and store.positions("live")[0]["closed"] is None

    def down(ticker):
        raise RuntimeError("unread")
    v.book = down
    s._minute.clear()
    s._log_minutes(W + 400)                                       # an unread book costs a row, nothing else
    assert len(store.logs("minute")) == 12


# ------------------------------------------------ the small bets, $0.50 to $0.99 by their own record
def _ev(n, mean, lo, windows=100, pnl=1.0):
    return {"n": n, "windows": windows, "mean": mean, "lo": lo, "pnl": pnl}


def test_small_bets_follow_the_run_length_then_their_own_record():
    from sportsbot.sleeves.crypto15 import confidence_size

    def size(run, ev):
        return confidence_size(run, ev, 0.50, 0.99)[0]
    assert size(1, _ev(0, None, None)) == 0.50 and size(2, _ev(99, 0.05, 0.02)) == 0.50
    assert size(1, _ev(100, 0.02, 0.001)) == 0.75 and size(2, _ev(300, 0.02, 0.001)) == 0.99
    assert size(2, _ev(300, 0.02, 0.001, windows=30)) == 0.75     # 300 fills in 30 windows are not 300 observations
    assert size(2, _ev(300, 0.02, -0.001)) == 0.50                # positive, not proven
    assert size(2, _ev(300, 0.02, 0.001, pnl=-0.5)) == 0.50       # and never raised while the group is losing money
    assert size(2, _ev(100, -0.001, -0.02)) == 0.50               # a losing group goes to the least


def test_the_order_uses_the_confidence_size_and_reads_the_groups_own_fills(tmp_path):
    v = FakeKalshi("ynn")                                         # a run of two
    s, store = make(tmp_path, v, explore_stake_usd=0.50, explore_max_usd=0.99)
    s.step(W + 20)
    assert v.placed[0]["size"] == pytest.approx(1.04) and store.orders("live")[0]["raw"]["arm"] == "explore"   # $0.50 at 0.48
    s2, store2 = make(tmp_path / "b", FakeKalshi("nny"), series=[SER, "KXNEAR15M"], explore_stake_usd=0.50,
                      explore_max_usd=0.99)
    for i in range(120):                                          # 120 fills in 60 windows, each 3c or 5c better at 60 s
        close, t = W - 900 * (i // 2), W - 900 * (i // 2) - 800
        mk = f"M{i}"
        store2.open_position("live", mk, "yes", 0.2, 0.50, 0.10, t, grp="KXNEAR15M",
                             raw={"arm": "explore", "streak": 1, "window_close": close})
        up = 0.03 if i % 4 < 2 else 0.05
        store2.log("book", market=mk, ts=t + 61, yes_bid=0.50 + up, no_bid=0.50 - up)
    size, why, ev = s2.explore_size(1, W + 400)
    assert (size, ev["n"], ev["windows"]) == (0.75, 120, 60) and ev["mean"] == pytest.approx(0.04)
    assert s2.explore_size(2, W + 400)[0] == 0.50                 # the other group has no record of its own
    s2.step(W + 401)
    assert report(store2, "live", 50.0)["small_bet_size"]["run_of_1"]["usd"] == 0.75


def test_small_bets_are_capped_at_99_cents_and_the_registered_order_is_untouched(tmp_path):
    for i, bad in enumerate(({"explore_stake_usd": 0.5, "explore_max_usd": 1.0}, {"explore_stake_usd": 1.0},
                             {"wide_stake_usd": 1.0}, {"wide_stake_usd": 0.0})):
        with pytest.raises(ValueError):
            make(tmp_path / str(i), FakeKalshi("nnn"), **bad)
    v = FakeKalshi("nnn")
    s, _ = make(tmp_path / "ok", v, explore_stake_usd=0.50, explore_max_usd=0.99)
    s.step(W + 20)
    assert v.placed[0]["size"] == 2.08
    assert yaml_cfg()["wide_stake_usd"] == 0.99 and yaml_cfg()["stake_usd"] == 1.0


def test_a_kalshi_bet_placed_by_hand_pauses_nothing_and_is_never_bet_on_top_of(tmp_path):
    v = FakeKalshi("nnn")
    s, store = make(tmp_path, v)
    v.venue_positions = {ticker_for(SER, W + WINDOW_S): -3.16}    # the operator is already in this window
    s._reconcile(W + 2)
    s._reconcile(W + 64)
    assert s.guard.mismatch is None and s.guard.blocked() is None
    s.step(W + 70)
    assert v.placed == [] and decisions(store) == ["held_by_hand"]


# ------------------------------------------------ cash sits on each exchange index
def test_a_short_cash_index_is_said_before_the_next_window_and_never_as_an_amount(tmp_path):
    v = FakeKalshi("nnn")
    v.add("KXNEAR15M", W, "finalized", "no")
    v.add("KXNEAR15M", W + WINDOW_S, "active", None)
    v.books[ticker_for("KXNEAR15M", W + WINDOW_S)] = {"yes_bid": 0.4, "yes_bid_size": 5.0, "no_bid": 0.58,
                                                                "no_bid_size": 5.0}
    for m in v.markets.values():
        m["index"] = 2 if m["ticker"].startswith(SER) else 0
    cash = {0: 40.0, 2: 0.37}
    v.cash_by_index = lambda: dict(cash)
    s, store = make(tmp_path, v, series=[SER, "KXNEAR15M"], explore_stake_usd=0.50)
    s.step(W + 20)
    s.step(W + 100)
    assert store.get_kv("cash_by_index") is None                  # not in the open's rush
    s.step(W + 430)
    out = report(store, "live", 50.0)["cash_by_exchange_index"]
    assert out["2"].startswith("LOW") and out["0"].startswith("enough") and "0.37" not in str(out)
    assert len(store.logs("cash_low")) == 1
    cash[2] = 35.0
    s.step(W + WINDOW_S + 430)
    assert report(store, "live", 50.0)["cash_by_exchange_index"]["2"].startswith("enough")
    assert len(store.logs("cash_low")) == 1


def test_cash_is_read_per_index_from_the_breakdown():
    class T(FakeReader):
        def _request_once(self, method, path, params=None, json_body=None, auth=False):
            assert auth and path.endswith("/portfolio/balance")
            return {"balance": 4600, "balance_breakdown": [{"exchange_index": 0, "balance": "45.6300"},
                                                           {"exchange_index": 2, "balance": "0.3700"}]}
    v = KalshiCryptoVenue(trader=T({}), reader=FakeReader({}))
    assert v.cash_by_index() == {0: 45.63, 2: 0.37}


# ------------------------------------------------ found in the live export of 2026-12-22 11:40Z
def test_the_operators_own_orders_in_a_market_we_trade_pause_nothing(tmp_path):
    v = FakeKalshi("nnn")
    s, store = make(tmp_path, v)
    s.step(W + 20)
    t = store.orders("live")[0]["market"]
    v.fill("o1", 2.08)                                            # all of it: a resting order is not compared
    s.step(W + 25)
    fills = {"o1": 2.08, "by-hand": 1.7}
    v.net_by_order = lambda ticker: dict(fills)
    v.venue_positions = {t: 3.78}
    for i in (200, 270, 340):
        s._reconcile(W + i)
    assert s.guard.mismatch is None and len(store.logs("by_hand")) == 1
    v.venue_positions = {t: 4.0}                                  # 0.3 that no order explains
    s._reconcile(W + 410)
    s._reconcile(W + 480)
    assert t in s.guard.mismatch
    v.venue_positions = {t: 3.78}
    s._reconcile(W + 550)
    assert s.guard.mismatch is None

    def down(ticker):
        raise RuntimeError("unread")
    v.net_by_order = down                                         # unread fills explain nothing
    s._reconcile(W + 620)
    s._reconcile(W + 690)
    assert t in s.guard.mismatch


def test_fills_are_summed_by_order_from_the_outcome_side():
    class T(FakeReader):
        def _request_once(self, method, path, params=None, json_body=None, auth=False):
            assert auth and path.endswith("/portfolio/fills") and params["ticker"] == "M"
            if "cursor" not in params:
                return {"fills": [{"order_id": "a", "outcome_side": "yes", "count_fp": "1.50"},
                                  {"order_id": "b", "outcome_side": "no", "count_fp": "2.00"}], "cursor": "n"}
            return {"fills": [{"order_id": "a", "outcome_side": "yes", "count_fp": "0.50"}]}
    assert KalshiCryptoVenue(trader=T({}), reader=FakeReader({})).net_by_order("M") == {"a": 2.0, "b": -2.0}


def test_the_running_loop_reads_the_small_bets_record_again(tmp_path):
    """Live, the record stood at 35 fills for an hour while more than 100 were made."""
    v = FakeKalshi("nny")
    s, store = make(tmp_path, v, series=[SER, "KXNEAR15M"], explore_stake_usd=0.50, explore_max_usd=0.99)
    s.step(W + 20)                                                # an order asks: no record yet
    assert s._conf[1][2]["n"] == 0
    for i in range(120):
        close, t = W - 900 * (i // 2), W - 900 * (i // 2) - 800
        store.open_position("live", f"M{i}", "yes", 0.2, 0.50, 0.10, t, grp="KXNEAR15M",
                            raw={"arm": "explore", "streak": 1, "window_close": close})
        up = 0.03 if i % 4 < 2 else 0.05
        store.log("book", market=f"M{i}", ts=t + 61, yes_bid=0.50 + up, no_bid=0.50 - up)
    s.step(W + 100)
    assert s._conf[1][2]["n"] == 0                                # not in the open's rush
    s.step(W + 620)
    assert s._conf[1][0] == 0.75 and store.get_kv("explore_size")["run_of_1"]["n"] == 120


# ------------------------------------------------ over $1 only on BTC, ETH and SOL (operator, 2026-12-22)
def test_only_the_registered_coins_get_the_full_size(tmp_path):
    v = FakeKalshi("nnn")
    for i in range(3):
        v.add("KXNEAR15M", W - i * WINDOW_S, "finalized", "no")
    v.add("KXNEAR15M", W + WINDOW_S, "active", None)
    v.books[ticker_for("KXNEAR15M", W + WINDOW_S)] = {"yes_bid": 0.48, "yes_bid_size": 9.0, "no_bid": 0.50,
                                                      "no_bid_size": 9.0}
    s, store = make(tmp_path, v, series=[SER, "KXNEAR15M"], stake_usd=1.15, wide_stake_usd=0.99)
    s.step(W + 20)
    cost = {o["grp"]: o["size"] * o["price"] for o in store.orders("live")}
    assert cost == {SER: pytest.approx(1.15, abs=0.01), "KXNEAR15M": pytest.approx(0.99, abs=0.01)}
    assert [o["raw"]["arm"] for o in store.orders("live")] == ["t967", "wide15"]
    s2, _ = make(tmp_path / "b", FakeKalshi("nnn"), stake_usd=3.0)          # capped even without the key
    assert s2._full_stake("KXNEAR15M") == 0.99 and s2._full_stake("KXETH15M") == 3.0


def test_the_top_small_bet_is_99_cents():
    from sportsbot.sleeves.crypto15 import confidence_size
    assert confidence_size(2, _ev(300, 0.02, 0.001), 0.50, 0.99)[0] == 0.99


def test_status_shows_each_markets_own_record(tmp_path):
    s, store = make(tmp_path, FakeKalshi("nnn"))
    for i, (g, pnl, up) in enumerate((("KXBTC15M", 0.5, 0.04), ("KXBTC15M", 0.2, 0.02), ("KXGOLD15M", -0.3, -0.05))):
        store.put_order(client_id=f"c{i}", ts=W, mode="live", market=f"M{i}", grp=g, side="yes", purpose="entry",
                        price=0.5, size=1, filled=1, status="filled")
        pid = store.open_position("live", f"M{i}", "yes", 1.0, 0.50, 0.50, W, grp=g, raw={"window_close": W + 900 * i})
        store.log("book", market=f"M{i}", ts=W + 61, yes_bid=0.50 + up, no_bid=0.50 - up)
        store.update_position(pid, closed=W + 900, proceeds=0.5 + pnl, pnl=pnl, how="x")
    r = report(store, "live", 50.0)["by_market"]
    assert list(r) == ["KXBTC15M", "KXGOLD15M"]
    assert r["KXBTC15M"]["filled"] == 2 and r["KXBTC15M"]["pnl"] == 0.7 and r["KXBTC15M"]["after_60s_cents"] == 3.0
    assert r["KXGOLD15M"]["pnl"] == -0.3 and r["KXGOLD15M"]["lower_bound_cents"] is None


# ------------------------------------------------ the breakaway rule (docs/COIN_BREAKAWAY_2026-12-23.md)
def coins(history="yny", xrp=(0.74, 0.25), big=(0.49, 0.50)):
    """BTC, ETH, SOL near even and XRP somewhere else, no run of three on any."""
    v = FakeKalshi(history)
    for c in ("KXETH15M", "KXSOL15M", "KXNEAR15M"):
        for i, r in enumerate(reversed(history)):
            v.add(c, W - i * WINDOW_S, "finalized", {"y": "yes", "n": "no"}[r])
        v.add(c, W + WINDOW_S, "active", None)
    for c, (yb, nb) in {SER: big, "KXETH15M": big, "KXSOL15M": big, "KXNEAR15M": xrp}.items():
        v.books[ticker_for(c, W + WINDOW_S)] = {"yes_bid": yb, "yes_bid_size": 50.0, "no_bid": nb, "no_bid_size": 50.0}
    return v


FOUR = [SER, "KXETH15M", "KXSOL15M", "KXNEAR15M"]


def test_a_coin_that_breaks_away_gets_one_resting_bid_on_its_own_side(tmp_path):
    v = coins()
    s, store = make(tmp_path, v, series=FOUR, breakaway_gap=0.20, wide_stop_usd=17.0)
    s.step(W + 20)
    assert v.placed == [] and set(decisions(store)) == {"no_streak"}              # nothing at the open any more
    for t in (60, 110, 121, 125, 181, 241, 301):
        s.step(W + t)
    (o,) = v.placed
    assert (o["ticker"], o["side"], o["price"]) == (ticker_for("KXNEAR15M", W + WINDOW_S), "yes", 0.74)
    assert o["size"] * 0.74 == pytest.approx(0.50, abs=0.01)
    raw = store.orders("live")[0]["raw"]
    assert raw["arm"] == "breakaway" and raw["minute"] == 2 and raw["gap"] == pytest.approx(0.25)
    assert raw["deadline"] == W + 121 + 120                                        # rests two minutes, then gone
    low = coins(xrp=(0.24, 0.75))                                                  # broke away downward: the NO side
    s2, _ = make(tmp_path / "b", low, series=FOUR, breakaway_gap=0.20, wide_stop_usd=17.0)
    s2.step(W + 181)
    assert low.placed[0]["side"] == "no" and low.placed[0]["price"] == 0.75


def test_no_breakaway_bid_on_a_small_gap_a_wide_book_an_unread_coin_or_outside_its_minutes(tmp_path):
    cases = {"gap": coins(xrp=(0.68, 0.31)), "wide": coins(xrp=(0.74, 0.20)), "anchor": coins(), "late": coins(),
             "price": coins(xrp=(0.92, 0.07))}
    cases["anchor"].books[ticker_for("KXSOL15M", W + WINDOW_S)]["no_bid"] = None
    for k, v in cases.items():
        s, _ = make(tmp_path / k, v, series=FOUR, breakaway_gap=0.20, wide_stop_usd=17.0)
        for t in ((145, 205, 265, 301, 600) if k == "late" else (121, 181, 241)):
            s.step(W + t)
        assert v.placed == [], k


def test_a_breakaway_never_joins_another_order_and_respects_every_stop(tmp_path):
    v = coins("nnn")                                                               # a run of three: the older rule has bet
    s, store = make(tmp_path, v, series=FOUR, breakaway_gap=0.20, wide_stop_usd=17.0)
    s.step(W + 20)
    n = len(v.placed)
    assert n == 4
    s.step(W + 121)
    assert len(v.placed) == n and "breakaway_already_in_market" in decisions(store)
    v2 = coins()
    s2, st2 = make(tmp_path / "b", v2, series=FOUR, breakaway_gap=0.20, wide_stop_usd=17.0)
    pid = st2.open_position("live", "KXNEAR15M-X", "no", 40, 0.5, 17.0, W - 2000, grp="KXNEAR15M", raw={"arm": "breakaway"})
    st2.update_position(pid, closed=W - 1000, proceeds=0.0, pnl=-17.0, how="settle")
    s2.step(W + 121)
    assert v2.placed == [] and "breakaway_wide_stopped" in decisions(st2)


def test_breakaway_bets_grow_only_on_their_own_results_held_to_the_end(tmp_path):
    s, store = make(tmp_path, coins(), series=FOUR, breakaway_gap=0.20)
    assert s.break_size()[0] == 0.50
    for i in range(120):
        won = i % 4 != 3                                                           # 75% winners bought at 0.60
        pid = store.open_position("live", f"M{i}", "yes", 1.0, 0.60, 0.60, W - 900 * i, grp="KXNEAR15M",
                                  raw={"arm": "breakaway", "window_close": W - 900 * i, "final": "yes" if won else "no"})
        store.update_position(pid, closed=W - 900 * i, proceeds=float(won), pnl=float(won) - 0.6, how="settled")
    size, why, ev = s.break_size()
    assert size == 0.75 and ev["n"] == 120 and ev["mean"] == pytest.approx(0.15) and "held to the end" in why


def test_a_breakaway_rule_that_fails_its_read_out_places_no_more_orders(tmp_path, monkeypatch):
    v = coins()
    s, store = make(tmp_path, v, series=FOUR, breakaway_gap=0.20, wide_stop_usd=17.0)
    monkeypatch.setattr(s, "break_size", lambda: (0.50, "", {"n": 1500, "mean": -0.001}))
    s.step(W + 121)
    assert v.placed == [] and "breakaway_failed_its_read_out" in decisions(store)


def test_the_other_coins_keep_their_size_with_the_older_small_bet_off(tmp_path):
    v = coins("nnn")
    s, store = make(tmp_path, v, series=FOUR, learn_exits=True, wide_stake_usd=0.99, breakaway_gap=0.20, explore_stake_usd=0.0,
                    explore_max_usd=0.0)
    s.step(W + 20)
    cost = {o["grp"]: round(o["size"] * o["price"], 2) for o in store.orders("live")}
    assert cost["KXNEAR15M"] == pytest.approx(0.50, abs=0.01) and cost[SER] == pytest.approx(1.0, abs=0.01)


def test_the_breakaway_gap_cannot_go_below_what_was_tested(tmp_path):
    for i, bad in enumerate(({"breakaway_gap": 0.1}, {"breakaway_gap": 0.2, "series": ["KXNEAR15M"]})):
        with pytest.raises(ValueError):
            make(tmp_path / str(i), coins(), **{"series": FOUR, **bad})
    assert yaml_cfg()["breakaway_gap"] == 0.20


def test_a_refused_read_is_looked_at_again_within_the_minute(tmp_path):
    v = coins()
    real, down = v.book, {"KXSOL15M": 2}

    def book(ticker):
        c = ticker.split("-")[0]
        if down.get(c):
            down[c] -= 1
            raise RuntimeError("429")
        return real(ticker)
    v.book = book
    s, store = make(tmp_path, v, series=FOUR, breakaway_gap=0.20, wide_stop_usd=17.0)
    s.step(W + 120.5)
    s.step(W + 121.6)
    assert v.placed == []                                                          # an anchor is missing: no guess
    s.step(W + 122.7)
    s.step(W + 123.8)
    assert len(v.placed) == 1 and store.orders("live")[0]["raw"]["minute"] == 2


def test_a_paper_order_whose_tape_cannot_be_read_is_not_called_unfilled(tmp_path):
    v = FakeKalshi("nnn")
    s, store = make(tmp_path, v, live=False)
    s.step(W + 20)
    v.trades = lambda *a: (_ for _ in ()).throw(RuntimeError("429"))
    s.step(W + 121)
    assert store.orders("paper")[0]["status"] == "resting"
    v.trades = lambda *a: [{"yes_price": 0.40, "size": 5.0, "taker": "no"}]
    s.step(W + 125)
    assert store.orders("paper")[0]["status"] == "resting"                         # asked again after ten seconds
    s.step(W + 132)
    assert store.orders("paper")[0]["status"] == "filled"


# ------------------------------------------------ sizes by win rate (operator, 2026-12-23)
def _bets(store, grp, arm, won, lost, **raw):
    for i in range(won + lost):
        t, w = W - 900 * (i + 5), i < won
        pid = store.open_position("live", f"{grp}-{arm}-{i}", "yes", 1.0, 0.50, 0.50, t, grp=grp,
                                  raw={"arm": arm, "window_close": t, "final": "yes" if w else "no", **raw})
        store.update_position(pid, closed=t, proceeds=float(w), pnl=float(w) - 0.5, how="settled")


WIN_X = {"win_x_55": 1.875, "win_x_75": 3.75}


@pytest.mark.parametrize("won,lost,times", [(0, 0, 1.0), (27, 23, 1.0), (55, 45, 1.0), (56, 44, 1.875), (74, 26, 1.875), (3, 1, 3.75),
                                            (1, 0, 3.75), (0, 1, 1.0)])
def test_a_coins_win_rate_multiplies_its_streak_order(tmp_path, won, lost, times):
    s, store = make(tmp_path, FakeKalshi("nnn"), stake_usd=3.0, **WIN_X)
    _bets(store, SER, "t967", won, lost)
    s.step(W + 20)
    (o,) = store.orders("live")
    assert o["size"] * o["price"] == pytest.approx(3.0 * times, abs=0.01)


def test_each_coin_and_each_kind_of_bet_is_judged_alone_and_only_on_our_own_finished_live_bets(tmp_path):
    s, store = make(tmp_path, coins(), series=FOUR, breakaway_gap=0.20, wide_stop_usd=17.0, **WIN_X)
    _bets(store, "KXNEAR15M", "breakaway", 3, 1)
    _bets(store, "KXNEAR15M", "wide15", 1, 9)
    _bets(store, SER, "t967", 9, 0, switch_of=1)                        # a switch is not one of its bets
    store.open_position("live", "OPEN", "yes", 1.0, 0.5, 0.5, W, grp=SER, raw={"arm": "t967"})
    assert s.win_x("KXNEAR15M", "breakaway") == (3.75, 3, 4) and s.win_x("KXNEAR15M", "wide15")[0] == 1.0
    assert s.win_x(SER, "t967") == (1.0, 0, 0) and s.win_x("KXETH15M", "breakaway")[0] == 1.0
    s.step(W + 121)
    (o,) = store.orders("live")
    assert o["raw"]["arm"] == "breakaway" and o["size"] * o["price"] == pytest.approx(1.875, abs=0.02)
    assert s._full_stake("KXNEAR15M") == pytest.approx(1.875)              # what the cash check must hold ready


def test_a_loss_can_only_shrink_the_next_bet(tmp_path):
    s, store = make(tmp_path, FakeKalshi("nnn"), **WIN_X)
    _bets(store, SER, "t967", 3, 1)
    assert s.win_x(SER, "t967")[0] == 3.75
    pid = store.open_position("live", "L", "yes", 1.0, 0.5, 0.5, W, grp=SER, raw={"arm": "t967", "final": "no"})
    store.update_position(pid, closed=W, proceeds=0.0, pnl=-0.5, how="settled")
    assert s.win_x(SER, "t967")[0] == 1.875


def test_the_loss_limits_still_bound_a_bigger_bet(tmp_path):
    s, store = make(tmp_path, FakeKalshi("nnn"), stake_usd=3.0, stop_usd=11.0, **WIN_X)
    _bets(store, SER, "t967", 4, 0)
    s.step(W + 20)                                                      # $11.25 does not fit under an $11 limit
    assert store.orders("live") == [] and "no_room" in decisions(store)


def test_win_rate_sizes_are_off_unless_asked_for_and_never_above_what_the_operator_said(tmp_path):
    s, store = make(tmp_path / "off", FakeKalshi("nnn"))
    _bets(store, SER, "t967", 9, 0)
    assert s.win_x(SER, "t967")[0] == 1.0
    for i, bad in enumerate(({"win_x_55": 1.9, "win_x_75": 3.75}, {"win_x_75": 3.8}, {"win_x_55": 0.5},
                             {"win_x_55": 1.875, "win_x_75": 1.0})):
        with pytest.raises(ValueError):
            make(tmp_path / str(i), FakeKalshi("nnn"), **bad)
    assert (yaml_cfg()["win_x_55"], yaml_cfg()["win_x_75"], yaml_cfg()["stop_usd"], yaml_cfg()["wide_stop_usd"]) == (1.875, 3.75, 250.0, 85.0)


def test_status_shows_each_coins_win_rate_and_size(tmp_path):
    s, store = make(tmp_path, FakeKalshi("nnn"), **WIN_X)
    _bets(store, SER, "t967", 6, 4)
    s.step(W + 400)
    s.step(W + 400 + 700)
    assert report(store, "live", 50.0)["win_rate_sizes"] == {f"{SER} t967": {"won": 6, "of": 10, "pct": 60, "times": 1.875, "usd": 1.88}}
    assert len(store.logs("ladder")) == 1


ARM_X = {"breakaway_x": 1.5, "wide_x": 0.5}                    # operator, 2026-12-24


def test_no_streak_bets_are_half_as_big_again_and_smaller_coin_streaks_half_the_size(tmp_path):
    s, store = make(tmp_path, coins("nnn"), series=FOUR, stake_usd=3.0, learn_exits=True, wide_stake_usd=0.99, breakaway_gap=0.20,
                    wide_stop_usd=17.0, explore_stake_usd=0.0, explore_max_usd=0.0, **ARM_X)
    s.step(W + 20)
    cost = {o["grp"]: round(o["size"] * o["price"], 2) for o in store.orders("live")}
    assert cost["KXNEAR15M"] == pytest.approx(0.25, abs=0.012) and cost[SER] == pytest.approx(3.0, abs=0.01)
    s2, st2 = make(tmp_path / "b", coins(), series=FOUR, breakaway_gap=0.20, wide_stop_usd=17.0, **ARM_X, **WIN_X)
    s2.step(W + 121)
    (o,) = st2.orders("live")
    assert o["raw"]["arm"] == "breakaway" and o["size"] * o["price"] == pytest.approx(0.75, abs=0.01)
    _bets(st2, "KXNEAR15M", "breakaway", 3, 1)
    assert s2._full_stake("KXNEAR15M") == pytest.approx(0.5 * 3.75 * 1.5)      # the win-rate size and this one multiply
    assert s2._full_stake(SER) == pytest.approx(1.0)
    s2.step(W + 400)
    assert report(st2, "live", 50.0)["times_by_kind_of_bet"] == {"breakaway": 1.5, "wide15": 0.5}
    assert report(st2, "live", 50.0)["times_by_coin"] == {}


def test_the_bigger_no_streak_bet_still_stops_at_its_loss_limit(tmp_path):
    s, store = make(tmp_path, coins(), series=FOUR, breakaway_gap=0.20, wide_stop_usd=17.0, **ARM_X)
    pid = store.open_position("live", "KXNEAR15M-X", "no", 33, 0.5, 16.5, W - 2000, grp="KXNEAR15M", raw={"arm": "breakaway"})
    store.update_position(pid, closed=W - 1000, proceeds=0.0, pnl=-16.5, how="settle")
    s.step(W + 121)
    assert store.orders("live") == [] and "breakaway_wide_stopped" in decisions(store)      # 50 cents would have fitted


def test_kind_of_bet_sizes_are_off_unless_asked_for_and_bounded(tmp_path):
    s, _ = make(tmp_path / "off", coins(), series=FOUR)
    assert s.arm_x == {"breakaway": 1.0, "wide15": 1.0}
    for i, bad in enumerate(({"breakaway_x": 2.0}, {"wide_x": 1.5}, {"wide_x": 0.0}, {"breakaway_x": -1.0})):
        with pytest.raises(ValueError):
            make(tmp_path / str(i), coins(), series=FOUR, **bad)
    assert (yaml_cfg()["breakaway_x"], yaml_cfg()["wide_x"]) == (1.5, 0.5)


# ------------------------------------------------ four coins at twice the size (operator, 2026-12-28)
COIN_X = {c: 2.0 for c in ("KXBTC15M", "KXSOL15M", "KXZEC15M", "KXBNB15M")}


def test_four_coins_bet_twice_as_much_on_both_kinds_of_bet_and_the_others_do_not(tmp_path):
    six = ["KXBTC15M", "KXETH15M", "KXSOL15M", "KXZEC15M", "KXBNB15M", "KXHYPE15M", "KXNEAR15M"]
    kw = dict(series=six, stake_usd=3.0, learn_exits=True, wide_stake_usd=0.99, breakaway_gap=0.20, wide_stop_usd=34.0,
              stop_usd=100.0, explore_stake_usd=0.0, explore_max_usd=0.0, **ARM_X, **WIN_X)
    cost = []
    for k, x in (("old", {}), ("new", {"coin_x": COIN_X})):
        s, store = make(tmp_path / k, coins("nnn"), **kw, **x)
        _bets(store, "KXSOL15M", "t967", 6, 4)
        for a in ("t967", "wide15", "breakaway"):
            for c in six:
                assert s.times(c, a) == pytest.approx(s.win_x(c, a)[0] * s.arm_x.get(a, 1.0) * (2 if x and c in COIN_X else 1))
        s.step(W + 20)
        cost.append({o["grp"]: o["size"] * o["price"] for o in store.orders("live")})
    old, new = cost
    assert set(old) == set(new) and {"KXBTC15M", "KXETH15M", "KXNEAR15M"} <= set(old)
    for c in old:
        assert new[c] == pytest.approx(old[c] * (2 if c in COIN_X else 1), abs=0.02), c


def test_the_no_streak_order_and_the_cash_check_follow_the_coins_size(tmp_path):
    s, _ = make(tmp_path, coins(), series=FOUR, breakaway_gap=0.20, wide_stop_usd=34.0, coin_x={SER: 2.0}, stake_usd=3.0, **ARM_X, **WIN_X)
    assert s._full_stake(SER) == pytest.approx(6.0) and s._full_stake("KXETH15M") == pytest.approx(3.0)
    v = coins()
    s2, st2 = make(tmp_path / "b", v, series=FOUR, breakaway_gap=0.20, wide_stop_usd=34.0, **ARM_X)
    s2.coin_x = {"KXNEAR15M": 2.0}                              # the coin this test's prices move, whatever the list says
    s2.step(W + 121)
    (o,) = st2.orders("live")
    assert o["raw"]["arm"] == "breakaway" and o["size"] * o["price"] == pytest.approx(1.5, abs=0.02)


def test_the_coin_sizes_are_off_unless_asked_for_and_never_past_the_operators_words(tmp_path):
    s, _ = make(tmp_path / "off", coins(), series=FOUR)
    assert s.coin_x == {} and s.times(SER, "t967") == 1.0
    for i, bad in enumerate(({SER: 2.1}, {SER: 0.0}, {"KXETH15M": 2.0}, {"KXHYPE15M": 1.5})):
        with pytest.raises(ValueError):
            make(tmp_path / str(i), coins(), series=FOUR, coin_x=bad)
    assert yaml_cfg()["coin_x"] == COIN_X
    import yaml
    other = yaml.safe_load(open("config/sleeve_other15.yaml"))
    assert "coin_x" not in other


def test_over_sixty_percent_won_bets_at_least_the_operators_minimum_until_the_rate_falls_back(tmp_path):
    F = dict(floor_usd=2.81, floor_win=0.60, wide_stop_usd=34.0, stop_usd=250.0, **ARM_X, **WIN_X)
    s, store = make(tmp_path, coins("nnn"), series=FOUR, stake_usd=3.0, breakaway_gap=0.20, explore_stake_usd=0.0, explore_max_usd=0.0, **F)
    _bets(store, "KXNEAR15M", "wide15", 7, 4)
    _bets(store, SER, "t967", 7, 4)
    assert s.bet_usd("KXNEAR15M", "breakaway", 0.5) == pytest.approx(0.75)      # the other kind of bet: no record yet
    s.step(W + 20)
    cost = {o["grp"]: o["size"] * o["price"] for o in store.orders("live")}
    assert cost["KXNEAR15M"] == pytest.approx(2.81, abs=0.01) and cost[SER] == pytest.approx(5.625, abs=0.01)      # never lowered
    assert s._full_stake("KXNEAR15M") == pytest.approx(2.81)
    pid = store.open_position("live", "L", "yes", 1.0, 0.5, 0.5, W, grp="KXNEAR15M", raw={"arm": "wide15", "final": "no"})
    store.update_position(pid, closed=W, proceeds=0.0, pnl=-0.5, how="settled")
    assert s.bet_usd("KXNEAR15M", "wide15", 0.5) == pytest.approx(0.5 * 0.5 * 1.875)      # 7 of 12
    b, st2 = make(tmp_path / "b", coins(), series=FOUR, breakaway_gap=0.20, **F)
    _bets(st2, "KXNEAR15M", "breakaway", 7, 4)
    b.step(W + 121)
    (o,) = st2.orders("live")
    assert o["raw"]["arm"] == "breakaway" and o["size"] * o["price"] == pytest.approx(2.81, abs=0.01)
    sixty, st3 = make(tmp_path / "c", coins(), series=FOUR, **F)
    _bets(st3, SER, "breakaway", 6, 4)
    assert sixty.bet_usd(SER, "breakaway", 0.5) == pytest.approx(0.5 * 1.5 * 1.875)       # 60% is not over 60%



def test_the_minimum_never_lowers_a_bigger_bet_and_a_full_window_fits_the_inner_limit(tmp_path):
    big = {**ARM_X, **WIN_X, "coin_x": {SER: 2.0}}
    s, store = make(tmp_path, coins(), series=FOUR, stake_usd=3.0, floor_top_usd=11.14, wide_stop_usd=85.0, stop_usd=250.0, **big)
    _bets(store, SER, "t967", 8, 3)
    assert s.bet_usd(SER, "t967", 3.0) == pytest.approx(11.25)                            # over $11.14 by itself
    lost = s.store.realised_pnl("live")
    assert lost > 0                                                                        # ahead: nothing used up
    for i in range(7):                                                                     # one for every live coin
        assert s._wide_room(11.14)
        store.open_position("live", f"O{i}", "yes", 22.28, 0.5, 11.14, W, grp="KXNEAR15M", raw={"arm": "wide15"})
    assert not s._wide_room(11.14) and s.guard.room(11.25)                                 # no eighth; BTC/ETH/SOL streaks go on


def test_the_higher_minimum_is_for_over_sixty_five_percent_only(tmp_path):
    s, store = make(tmp_path, coins("nnn"), series=FOUR, stake_usd=3.0, breakaway_gap=0.20, explore_stake_usd=0.0, explore_max_usd=0.0,
                    floor_usd=2.81, floor_top_usd=11.14, wide_stop_usd=34.0, stop_usd=250.0, **ARM_X, **WIN_X)
    _bets(store, "KXNEAR15M", "wide15", 13, 7)
    assert s.bet_usd("KXNEAR15M", "wide15", 0.5) == 2.81                                  # 65% is not over 65%
    _bets(store, "KXNEAR15M", "breakaway", 14, 7)
    assert s.bet_usd("KXNEAR15M", "breakaway", 0.5) == 11.14                              # 66.7%
    _bets(store, SER, "wide15", 11, 9)
    assert s.bet_usd(SER, "wide15", 0.5) == pytest.approx(0.25)                           # 55%: neither
    pid = store.open_position("live", "W", "yes", 1.0, 0.5, 0.5, W, grp="KXNEAR15M", raw={"arm": "wide15", "final": "yes"})
    store.update_position(pid, closed=W, proceeds=1.0, pnl=0.5, how="settled")            # 14 of 21: over it on the next bet
    s.step(W + 20)
    (o,) = [o for o in store.orders("live") if o["grp"] == "KXNEAR15M"]
    assert o["size"] * o["price"] == pytest.approx(11.14, abs=0.01)



def test_one_window_can_never_lose_more_than_its_cap(tmp_path):
    kw = dict(series=FOUR, stake_usd=3.0, breakaway_gap=0.20, explore_stake_usd=0.0, explore_max_usd=0.0, wide_stop_usd=85.0, stop_usd=250.0)
    s, store = make(tmp_path, coins("nnn"), window_usd=7.0, **kw)
    s.step(W + 20)
    sent = [o for o in store.orders("live") if o["status"] != "rejected"]
    assert 0 < sum(o["size"] * o["price"] for o in sent) <= 7.0 and "window_full" in decisions(store)
    free, st2 = make(tmp_path / "off", coins("nnn"), **kw)
    free.step(W + 20)
    assert len(st2.orders("live")) == 4 and "window_full" not in decisions(st2)            # unset: as before


def test_the_window_cap_counts_open_resting_and_sold_at_a_loss_in_that_window_alone(tmp_path):
    s, store = make(tmp_path, coins(), series=FOUR, window_usd=10.0)
    here, last = (lambda c: ticker_for(c, W + WINDOW_S)), ticker_for(SER, W)
    store.open_position("live", last, "yes", 100, 0.5, 50.0, W - 800, grp=SER, raw={"arm": "t967"})      # the window before
    assert s._window_room(W, 10.0) and not s._window_room(W, 10.01)
    store.open_position("live", here(SER), "yes", 8, 0.5, 4.0, W + 5, grp=SER, raw={"arm": "t967"})
    store.put_order(client_id="r", ts=W, mode="live", market=here("KXETH15M"), grp="KXETH15M", side="yes", purpose="entry", price=0.5, size=6.0,
                    filled=2.0, status="resting")                                         # $2 of it still rests
    pid = store.open_position("live", here("KXSOL15M"), "yes", 4, 0.5, 2.0, W + 5, grp="KXSOL15M", raw={"arm": "t967"})
    store.update_position(pid, closed=W + 300, proceeds=1.0, pnl=-1.0, how="sold")
    assert s._window_room(W, 3.0) and not s._window_room(W, 3.01)
    store.update_position(pid, closed=W + 300, proceeds=9.0, pnl=7.0, how="sold")
    assert s._window_room(W, 4.0) and not s._window_room(W, 4.01)                          # a win makes no extra room


def test_a_no_streak_bet_meets_the_window_cap_too(tmp_path):
    s, store = make(tmp_path, coins(), series=FOUR, breakaway_gap=0.20, wide_stop_usd=34.0, window_usd=0.40)
    s.step(W + 121)
    assert store.orders("live") == [] and "breakaway_window_full" in decisions(store)


def test_the_minimum_is_off_unless_asked_for_and_bounded(tmp_path):
    s, store = make(tmp_path / "off", coins(), series=FOUR, **WIN_X)
    _bets(store, SER, "wide15", 9, 0)
    assert s.bet_usd(SER, "wide15", 0.1) == pytest.approx(0.375)
    for i, bad in enumerate(({"floor_usd": 2.9}, {"floor_top_usd": 11.2}, {"floor_top_usd": 5.0, "floor_top_win": 0.6}, {"floor_usd": 1.0, "floor_win": 0.55}, {"floor_usd": -1.0})):
        with pytest.raises(ValueError):
            make(tmp_path / str(i), coins(), series=FOUR, **bad)
    c = yaml_cfg()
    assert (c["floor_usd"], c["floor_win"], c["floor_top_usd"], c["floor_top_win"]) == (2.81, 0.60, 11.14, 0.65)


# ------------------------------------------------ XRP and Dogecoin on paper (operator, 2026-12-24)
def _paper(tmp_path, v, **cfg):
    store = SleeveStore(str(tmp_path / "other.sqlite"))
    c = {"mode": "paper", "record_only": True, "series": ["KXXRP15M", "KXGOLD15M"], "stake_usd": 1.0, "stop_usd": 50.0,
         "explore_stake_usd": 0.5, "explore_max_usd": 0.99, "breakaway_gap": 0.20, "breakaway_series": ["KXXRP15M"], **cfg}
    return Crypto15Sleeve(c, store, v), store


@pytest.mark.parametrize("coin", ["KXXRP15M", "KXDOGE15M"])
def test_xrp_and_dogecoin_can_never_take_a_real_order(tmp_path, coin):
    with pytest.raises(ValueError):
        make(tmp_path, FakeKalshi("nnn"), series=[SER, coin])
    s, store = make(tmp_path / "b", FakeKalshi("nnn"))
    book = {"yes_bid": 0.5, "no_bid": 0.49}
    assert s._send(coin, W, ticker_for(coin, W + WINDOW_S), "yes", 0.5, 1.0, "wide15", W + 120, W + 5, book, {}) == "paper_only"
    assert s.venue.placed == [] and store.orders("live") == []
    assert coin not in yaml_cfg()["series"] and {SER, "KXETH15M", "KXSOL15M"} <= set(yaml_cfg()["series"])


def _paper_coins(history="yny"):
    v = coins(history)
    for c, bid in (("KXXRP15M", (0.74, 0.25)), ("KXGOLD15M", (0.49, 0.50))):
        for i, r in enumerate(reversed(history)):
            v.add(c, W - i * WINDOW_S, "finalized", {"y": "yes", "n": "no"}[r])
        v.add(c, W + WINDOW_S, "active", None)
        v.books[ticker_for(c, W + WINDOW_S)] = {"yes_bid": bid[0], "yes_bid_size": 50.0, "no_bid": bid[1], "no_bid_size": 50.0}
    return v


def test_a_coin_moved_to_paper_keeps_both_rules_and_sends_nothing(tmp_path):
    v = _paper_coins()
    s, store = _paper(tmp_path, v)
    s.step(W + 20)                                                # no run of three: gold gets the older small bet, the coin waits
    assert [o["grp"] for o in store.orders("paper")] == ["KXGOLD15M"]
    s.step(W + 121)
    o = store.orders("paper")[-1]
    assert (o["grp"], o["raw"]["arm"], o["side"]) == ("KXXRP15M", "breakaway", "yes")
    assert len(store.orders("paper")) == 2                        # never on BTC, ETH or SOL, which are only read
    v2 = _paper_coins("nnn")
    s2, st2 = _paper(tmp_path / "b", v2)
    s2.step(W + 20)
    assert {(x["grp"], x["raw"]["arm"]) for x in st2.orders("paper")} == {("KXXRP15M", "wide15"), ("KXGOLD15M", "wide15")}
    assert v.placed == [] and v2.placed == []


def test_no_loss_limit_ends_the_paper_record_of_a_moved_coin(tmp_path):
    s, store = _paper(tmp_path, _paper_coins())
    pid = store.open_position("paper", "OLD", "no", 120, 0.5, 60.0, W - 2000, grp="KXXRP15M", raw={"arm": "breakaway"})
    store.update_position(pid, closed=W - 1000, proceeds=0.0, pnl=-60.0, how="settled no")
    s.step(W + 121)
    assert [o["raw"]["arm"] for o in store.orders("paper")] == ["breakaway"]


def test_a_real_bet_still_open_on_a_moved_coin_is_settled_and_counted(tmp_path):
    v = FakeKalshi("nyn")
    v.add("KXXRP15M", W, "finalized", "no")
    s, store = make(tmp_path, v)                                  # the live list no longer has XRP
    store.open_position("live", ticker_for("KXXRP15M", W), "yes", 2.0, 0.5, 1.0, W - 800, grp="KXXRP15M",
                        raw={"arm": "wide15", "window_close": W, "series": "KXXRP15M"})
    s.step(W + 20)
    (p,) = store.positions("live")
    assert p["closed"] and p["pnl"] == pytest.approx(-1.0) and store.realised_pnl("live") == pytest.approx(-1.0)


def test_the_breakaway_list_is_checked(tmp_path):
    for i, bad in enumerate(({"breakaway_series": ["KXDOGE15M"]}, {"breakaway_gap": 0.0}, {"breakaway_gap": 0.1})):
        with pytest.raises(ValueError):
            _paper(tmp_path / str(i), FakeKalshi("nnn"), **bad)
    import yaml
    other = yaml.safe_load(open("config/sleeve_other15.yaml"))
    assert set(other["breakaway_series"]) == set(PAPER_COINS) and other["breakaway_gap"] == yaml_cfg()["breakaway_gap"]


# ------------------------------------------------ arm `lean`: BTC and SOL without the 20c gap (operator, 2026-12-27)
LEAN = dict(series=FOUR, breakaway_gap=0.20, wide_stop_usd=17.0, lean_series=[SER, "KXSOL15M"], lean_usd=0.50, lean_stop_usd=10.0)


def leaning(history="yny", btc=(0.55, 0.44), sol=(0.45, 0.54)):
    v = coins(history, xrp=(0.49, 0.50))
    for c, (yb, nb) in ((SER, btc), ("KXSOL15M", sol)):
        v.books[ticker_for(c, W + WINDOW_S)].update(yes_bid=yb, no_bid=nb)
    return v


def test_btc_and_sol_bet_at_minute_four_when_no_gap_came(tmp_path):
    v = leaning()
    s, store = make(tmp_path, v, **LEAN, **WIN_X, **ARM_X)
    _bets(store, SER, "breakaway", 4, 0)                                           # its 20c record is worth 3.75x: not here
    _bets(store, SER, "lean", 4, 0)
    before = s.win_x(SER, "breakaway")
    for t in (20, 121, 181, 235):
        s.step(W + t)
    assert v.placed == []                                                          # a 20c gap may still come
    s.step(W + 241)
    s.step(W + 245)
    got = {o["ticker"]: (o["side"], o["price"]) for o in v.placed}
    assert got == {ticker_for(SER, W + WINDOW_S): ("yes", 0.55), ticker_for("KXSOL15M", W + WINDOW_S): ("no", 0.54)}      # never ETH or NEAR
    assert all(o["size"] * o["price"] == pytest.approx(0.50, abs=0.01) for o in v.placed)      # flat
    rows = store.orders("live")
    assert {o["raw"]["arm"] for o in rows} == {"lean"} and all(o["client_id"].endswith("-n") for o in rows)
    assert rows[0]["raw"]["deadline"] == W + 241 + 120 and decisions(store).count("lean_order") == 2
    assert s.win_x(SER, "breakaway") == before and s.break_size()[2]["n"] == 4      # its bets never count for the 20c rule


def test_a_20c_gap_comes_first_and_the_two_never_share_a_window(tmp_path):
    v = leaning(btc=(0.55, 0.44), sol=(0.49, 0.50))
    s, store = make(tmp_path, v, **LEAN)
    for t in (20, 121):
        s.step(W + t)
    v.books[ticker_for(SER, W + WINDOW_S)].update(yes_bid=0.74, no_bid=0.25)
    for t in (181, 241, 246):
        s.step(W + t)
    btc = [o for o in store.orders("live") if o["grp"] == SER]
    assert [o["raw"]["arm"] for o in btc] == ["breakaway"]


def test_no_lean_bet_after_a_run_of_three_on_an_unknown_run_or_with_no_lean(tmp_path):
    v = leaning("nnn")
    v.books[ticker_for(SER, W + WINDOW_S)].update(yes_bid=None, no_bid=None)        # the streak bet found no bid to join
    s, store = make(tmp_path / "run", v, **LEAN)
    s.step(W + 20)
    v.books[ticker_for(SER, W + WINDOW_S)].update(yes_bid=0.55, no_bid=0.44)
    s.step(W + 241)
    assert "lean" not in {o["raw"]["arm"] for o in store.orders("live")}
    rail = leaning(btc=(0.06, 0.93), sol=(0.05, 0.94))                             # every coin near zero: outside 10-90c
    for c in ("KXETH15M", "KXNEAR15M"):
        rail.books[ticker_for(c, W + WINDOW_S)].update(yes_bid=0.05, no_bid=0.94)
    for k, v, early in (("unknown", leaning(), False), ("even", leaning(btc=(0.49, 0.50), sol=(0.49, 0.50)), True),
                        ("wide", leaning(btc=(0.55, 0.40), sol=(0.45, 0.50)), True),
                        ("rail", rail, True)):
        s, store = make(tmp_path / k, v, **LEAN)
        if early:
            s.step(W + 20)
        s.step(W + 241)
        assert v.placed == [], k
    s, _ = make(tmp_path / "off", v := leaning(), series=FOUR, breakaway_gap=0.20)   # off unless the config asks
    for t in (20, 241):
        s.step(W + t)
    assert v.placed == []


def _lost(store, arm, pnl, opened=W - 2000):
    pid = store.open_position("live", f"{SER}-X{arm}{pnl}", "no", 40, 0.5, -pnl, opened, grp=SER, raw={"arm": arm})
    store.update_position(pid, closed=opened + 900, proceeds=0.0, pnl=pnl, how="settle")


def test_lean_bets_stop_for_good_before_ten_dollars_and_leave_the_rest_alone(tmp_path):
    v = leaning()
    s, store = make(tmp_path, v, **LEAN)
    _lost(store, "lean", -9.2)
    for t in (20, 241):
        s.step(W + t)
    assert len(v.placed) == 1                                                      # $0.80 left: one bet fits, not two
    assert store.get_kv("lean_stopped:live") is None                               # the open one may still win
    v2 = leaning()
    s2, st2 = make(tmp_path / "b", v2, **LEAN)
    _lost(st2, "lean", -9.6)
    for t in (20, 241):
        s2.step(W + t)
    assert v2.placed == [] and st2.get_kv("lean_stopped:live")["realised_loss"] == 9.6
    _lost(st2, "lean", +5.0)
    assert not s2._lean_room(0.5)                                                  # for good, whatever settles later
    assert s2._wide_room(0.75) and not s2.guard.blocked()                          # the 20c rule and the streaks go on
    assert report(st2, "live", 50.0)["lean_stopped"]["stop_usd"] == 10.0
    v3 = leaning()
    s3, st3 = make(tmp_path / "c", v3, **LEAN)
    _lost(st3, "breakaway", -17.0)
    for t in (20, 241):
        s3.step(W + t)
    assert v3.placed == [] and "lean_wide_stopped" in decisions(st3)               # and never outside the $17


def test_the_lean_settings_cannot_go_past_the_operators_words(tmp_path):
    for i, bad in enumerate(({"lean_usd": 0.51}, {"lean_stop_usd": 10.5}, {"lean_series": ["KXETH15M"]}, {"breakaway_gap": 0.0}, {"lean_usd": 0.0})):
        with pytest.raises(ValueError):
            make(tmp_path / str(i), coins(), **{**LEAN, **bad})
    y = yaml_cfg()
    assert (y["lean_series"], y["lean_usd"], y["lean_stop_usd"]) == ([], 0.50, 10.0)      # off since 2026-12-28
