"""Learned exits on the Kalshi 15-minute markets (operator, 2026-12-22)."""
import httpx
import pytest

from sportsbot.core.types import Order, OrderStatus, OrderType, Side
from sportsbot.sleeves import learner
from sportsbot.sleeves.base import clustered_mean
from sportsbot.sleeves.crypto15 import WINDOW_S, KalshiCryptoVenue, _seed_table, report, ticker_for
from sportsbot.sleeves.learner import ExitTable, feed, own_record, taker_fee
from test_sleeve_crypto15 import SER, FakeKalshi, W, decisions, make

GOLD = "KXNEAR15M"                                          # a coin outside the registered three (only coins trade live)
T = ticker_for(GOLD, W + WINDOW_S)


class Venue(FakeKalshi):
    """Three "no" in a row on gold, so the bot bids YES; `take` fills at the limit, up to `depth`."""
    def __init__(self, bid=0.48):
        super().__init__("nnn")
        for i in range(3):
            self.add(GOLD, W - i * WINDOW_S, "finalized", "no")
        self.add(GOLD, W + WINDOW_S, "active", None)
        self.books[T] = {"yes_bid": bid, "yes_bid_size": 90.0, "no_bid": 1 - bid - 0.02, "no_bid_size": 90.0}
        self.taken, self.depth, self.lose_answer, self.placed_anyway = [], 1e9, False, True

    def take(self, ticker, side, price, size, client_id, reduce_only):
        self.taken.append(dict(side=side, price=price, size=size, reduce_only=reduce_only, cid=client_id))
        got = min(size, self.depth)
        yes_px = price if side == "yes" else 1 - price
        o = Order(order_id=f"t{len(self.taken)}", client_id=client_id, market_id=ticker, size=size, price=price,
                  filled=got, status=OrderStatus.FILLED if got >= size else OrderStatus.PARTIAL,
                  raw={"response": {"average_fill_price": f"{yes_px:.4f}", "average_fee_paid": "0.0170"}})
        if self.placed_anyway:
            self.venue_orders[o.order_id] = o.model_copy()
        if self.lose_answer:
            return Order(client_id=client_id, market_id=ticker, status=OrderStatus.REJECTED, raw={"unknown": True})
        return o


def says(act):
    """A table that answers `act` for everything, whatever it was taught."""
    t = ExitTable()
    t.look = lambda *a: {"cell": "x", "n": 1, "windows": 1, "net": 0.1, "se": 0.01, "calls": ["strict"], "act": act}
    return t


def held(tmp_path, act="exit", venue=None, series=GOLD, **cfg):
    """A filled bet on `series`, three minutes into its window."""
    v = venue or Venue()
    s, store = make(tmp_path, v, series=[series], learn_exits=True, wide_stop_usd=35.0, explore_stake_usd=0.50,
                    explore_max_usd=0.99, **cfg)
    s.table = says(act)
    s.step(W + 20)
    v.fill("o1", v.placed[0]["size"])
    s.step(W + 30)
    assert len(store.positions("live", open_only=True)) == 1
    return v, s, store


# ---------------------------------------------------------------- what it learns
def test_the_table_is_the_window_clustered_mean_of_selling_minus_holding():
    t, rows = ExitTable(), []
    for i in range(40):
        won, bid = float(i % 3 == 0), 0.50
        t.add_window(W + i * WINDOW_S, [("KXNEAR15M", 5, bid, 0.52, won), ("KXBNB15M", 5, bid, 0.52, won)])
        rows += [(i, bid - won), (i, bid - won)]
    want = clustered_mean(rows)
    got = t.look("KXBNB15M", 5, 0.50, 0.52)
    assert got["n"] == 80 and got["windows"] == 40
    assert got["net"] == pytest.approx(want["mean"] - taker_fee(0.50), abs=1e-4) and got["se"] == pytest.approx(want["se"], abs=1e-4)
    assert t.look("KXBNB15M", 5, 0.40, 0.55) is None and t.look("KXBNB15M", 1, 0.5, 0.52) is None     # no fair price
    assert t.look("KXEURUSD15M", 5, 0.50, 0.52)["n"] == 0                                            # another kind


def test_a_pattern_alone_never_sells_only_a_graded_record_does():
    t = ExitTable()
    k = 0                                                        # our side wins one in ten, priced at 50c
    while k < 400:
        seen = t.look("KXNEAR15M", 5, 0.50, 0.52)
        if seen["act"] != "hold":
            break
        if t.record("strict")["calls"] < learner.MIN_CALLS:
            assert seen["act"] == "hold"
        t.add_window(W + k * WINDOW_S, [("KXNEAR15M", 5, 0.50, 0.52, 0.0 if k % 10 else 1.0)])
        k += 1
    assert k > learner.MIN_WINDOWS + 40 and t.look("KXNEAR15M", 5, 0.50, 0.52)["calls"]
    assert t.record("strict")["may"] in ("exit", "switch")
    for j in range(k, k + 200):                                  # it stops paying: the right to sell goes away
        t.add_window(W + j * WINDOW_S, [("KXNEAR15M", 5, 0.50, 0.52, 1.0)])
    assert t.look("KXNEAR15M", 5, 0.50, 0.52)["act"] == "hold"


def test_a_window_is_graded_before_it_is_learned(monkeypatch):
    monkeypatch.setattr(learner, "MIN_WINDOWS", 2)
    t = ExitTable()
    for i in range(3):
        t.add_window(W + i * WINDOW_S, [("KXNEAR15M", 5, 0.50, 0.52, 0.0 if i else 0.01)])
    assert t.record("strict")["calls"] == 1                      # only the third had anything to go on


def test_it_forgets_old_days_and_survives_a_restart():
    t = ExitTable()
    t.add_window(W, [("KXNEAR15M", 5, 0.50, 0.52, 1.0)])
    again = ExitTable.load(t.dump())
    assert again.look("KXNEAR15M", 5, 0.50, 0.52) == t.look("KXNEAR15M", 5, 0.50, 0.52) and again.upto == W
    again.add_window(W + 40 * 86400, [("KXNEAR15M", 5, 0.50, 0.52, 1.0)])
    assert len(again.days) == 1


def test_the_shipped_start_table_loads_and_does_not_allow_a_sale():
    t = ExitTable.load(_seed_table("config/crypto15_exit_seed.json"))
    assert t.upto > 1_797_900_000 and all(t.record(k)["may"] == "hold" and t.record(k)["calls"] > 100 for k in learner.POLICIES)


def test_the_feed_reads_one_thing_a_step_asks_again_when_refused_and_uses_the_reversal_side():
    class V:
        reads, refuse = 0, 2

        def settled_since(self, s, since):
            self.reads += 1
            if self.refuse:
                self.refuse -= 1
                raise httpx.HTTPStatusError("429", request=None, response=httpx.Response(429))
            return [{"ticker": f"a{c}", "open_ts": c - WINDOW_S, "close_ts": c, "result": "no" if c == W else "yes"}
                    for c in (W, W + WINDOW_S)]

        def candles(self, tickers, start, end):
            self.reads += 1
            assert tickers == [f"a{W + WINDOW_S}"]
            return {tickers[0]: [{"end_period_ts": W + 300, "yes_bid": {"close_dollars": "0.30"},
                                  "yes_ask": {"close_dollars": "0.32"}}]}
    v, t = V(), ExitTable(upto=W)
    steps = []
    for x in feed(t, v, ["KXNEAR15M"], W + WINDOW_S + 200):
        steps.append(x)
        assert v.reads == len(steps)
    assert steps[:2] == ["refused", "refused"] and t.upto == W + WINDOW_S
    seen = t.days[str((W + WINDOW_S) // 86400)]
    assert seen == {learner.cell_of("KXNEAR15M", 5, 0.31): [1, pytest.approx(0.30 - 1.0), 1, pytest.approx(0.49), pytest.approx(-0.70), 1]}


# ---------------------------------------------------------------- what it does with real orders
def test_a_justified_exit_sells_the_whole_bet_once_and_can_only_close(tmp_path):
    v, s, store = held(tmp_path)
    size, cost = v.placed[0]["size"], store.positions("live")[0]["cost"]
    s.step(W + 200)
    s.step(W + 270)
    assert len(v.taken) == 1 and v.taken[0] == dict(side="no", price=0.52, size=size, reduce_only=True, cid=f"c15-l-{T}-x")
    p = store.positions("live")[0]
    assert p["how"] == "sold early" and p["pnl"] == pytest.approx(size * (0.48 - 0.017) - cost)
    v.markets[T].update(status="finalized", result="yes")
    s.step(W + WINDOW_S + 40)
    r = report(store, "live", 50.0)["learned_exits"]["sold_early"]
    assert r["n"] == 1 and r["if_held"] == pytest.approx(size - cost, abs=1e-3)       # graded against holding
    assert store.positions("live")[0]["pnl"] == p["pnl"]


def test_holding_is_the_default_and_the_registered_coins_are_never_sold(tmp_path):
    v, s, _ = held(tmp_path, act="hold")
    s.step(W + 200)
    assert v.taken == []
    v, s, store = held(tmp_path / "b", act="switch", venue=Venue(), series=SER)
    assert store.orders("live")[0]["raw"]["arm"] == "t967"
    s.step(W + 200)
    assert v.taken == []


def test_a_part_sale_keeps_the_rest_with_the_money_still_at_risk(tmp_path):
    v, s, store = held(tmp_path, act="switch")
    size, cost = v.placed[0]["size"], store.positions("live")[0]["cost"]
    v.depth = 0.4
    s.step(W + 200)
    p = store.positions("live", open_only=True)[0]
    assert len(v.taken) == 1 and p["size"] == pytest.approx(size - 0.4) and p["cost"] == pytest.approx(cost - 0.4 * 0.463)
    v.markets[T].update(status="finalized", result="no")
    s.step(W + WINDOW_S + 40)
    assert store.realised_pnl("live") == pytest.approx(0.4 * 0.463 - cost)


def test_a_switch_stakes_no_more_than_the_sale_brought_and_is_held(tmp_path):
    v, s, store = held(tmp_path, act="switch")
    size, cost = v.placed[0]["size"], store.positions("live")[0]["cost"]
    for t in (200, 270, 330):
        s.step(W + t)
    assert [o["reduce_only"] for o in v.taken] == [True, False] and v.taken[1]["side"] == "no"
    sold, sw = store.positions("live")
    assert sw["raw"]["switch_of"] == sold["id"] and sw["cost"] <= sold["proceeds"] + 1e-9 and sw["cost"] <= 0.99
    v.markets[T].update(status="finalized", result="no")
    s.step(W + WINDOW_S + 40)
    sw = store.positions("live")[1]
    assert sw["pnl"] == pytest.approx(sw["size"] - sw["cost"]) and sold["pnl"] == pytest.approx(size * 0.463 - cost)
    r = report(store, "live", 50.0)
    assert r["learned_exits"]["switched"]["n"] == 1 and r["by_arm"]["wide15"]["filled_orders"] == 1


def test_no_switch_when_new_bets_are_stopped_but_the_exit_still_goes(tmp_path):
    v, s, store = held(tmp_path, act="switch")
    store.set_kv("wide_stopped:live", {"realised_loss": 35.0, "stop_usd": 35.0})
    s.step(W + 200)
    assert len(v.taken) == 1 and v.taken[0]["reduce_only"]


@pytest.mark.parametrize("arrived", [True, False])
def test_a_lost_answer_to_an_exit_is_asked_for_never_guessed_or_sent_again(tmp_path, arrived):
    v, s, store = held(tmp_path)
    v.lose_answer, v.placed_anyway = True, arrived
    s.step(W + 200)
    assert store.positions("live", open_only=True) and store.orders("live", status="unknown")
    v.markets[T].update(status="finalized", result="yes")
    s.step(W + 203)
    s.step(W + 265)
    assert len(v.taken) == 1 and not store.orders("live", status="unknown")
    p = store.positions("live")[0]
    assert (p["how"] == "sold early") is arrived and (p["closed"] is not None) is arrived
    s.step(W + WINDOW_S + 40)
    assert store.positions("live")[0]["how"] == ("sold early" if arrived else "settled yes")


def test_a_losing_record_of_its_own_turns_exits_into_notes(tmp_path):
    assert own_record([{"ts": i, "gain": -0.1} for i in range(learner.RECORD_MIN - 1)])["may_act"]
    v, s, store = held(tmp_path)
    for i in range(learner.RECORD_MIN):
        pid = store.open_position("live", f"old{i}", "yes", 1.0, 0.5, 0.5, W - 9000, grp=GOLD,
                                  raw={"exit_call": {"at": i, "net_price": 0.4}, "final": "yes", "arm": "wide15"})
        store.update_position(pid, closed=W - 8000, proceeds=0.4, pnl=0.0, how="sold early")
    s.step(W + 200)
    assert v.taken == [] and store.positions("live")[0]["raw"]["exit_call"]["acted"] is False


def test_an_exit_price_the_venue_reports_in_yes_terms_is_read_for_our_side(tmp_path):
    _, s, _ = held(tmp_path)
    o = Order(raw={"response": {"average_fill_price": "0.4900", "average_fee_paid": "0.0100"}})
    assert s._paid(o, "no", 0.52) == (pytest.approx(0.51), 0.01)       # sold YES at 49c, better than the 48c limit
    assert s._paid(o, "no", 0.50) == (0.50, 0.01)                      # never booked worse than the limit
    assert s._paid(Order(raw={}), "yes", 0.30) == (0.30, pytest.approx(taker_fee(0.30)))


def test_kalshi_gets_a_take_it_now_order_it_must_cap_at_the_holding():
    from sportsbot.exchanges.kalshi import KalshiClient
    sent = []
    k = KalshiClient(env="prod")
    k._request_once = lambda m, p, **kw: sent.append(kw["json_body"]) or {"order_id": "a", "fill_count": "1.00"}
    v = KalshiCryptoVenue(trader=k, reader=k)
    v.take(T, "no", 0.52, 1.0, "c", True)
    v.take(T, "no", 0.52, 1.0, "d", False)
    assert sent[0]["reduce_only"] is True and sent[0]["time_in_force"] == "immediate_or_cancel"
    assert sent[0]["side"] == "ask" and sent[0]["price"] == "0.4800" and "post_only" not in sent[0]
    assert "reduce_only" not in sent[1]
    assert Order(side=Side.YES, order_type=OrderType.IOC).reduce_only is False


# ---------------------------------------------------------------- the $15 more, and sizes that learn
def test_the_raised_limit_reopens_a_stop_set_at_the_old_one_and_never_its_own(tmp_path):
    for latch, want in (({"realised_loss": 20.1}, "order"), ({"realised_loss": 20.1, "stop_usd": 35.0}, "wide_stopped")):
        s, store = make(tmp_path / want, Venue(), series=[GOLD], wide_stop_usd=35.0, stop_usd=50.0)
        pid = store.open_position("live", "x", "yes", 1.0, 0.5, 20.1, W - 9000, grp=GOLD, raw={"arm": "wide15"})
        store.update_position(pid, closed=W - 8000, proceeds=0.0, pnl=-20.1, how="settled no")
        store.set_kv("wide_stopped:live", latch)
        s.step(W + 20)
        assert decisions(store) == [want]
    s, store = make(tmp_path / "c", Venue(), series=[GOLD], wide_stop_usd=35.0)
    pid = store.open_position("live", "x", "yes", 1.0, 0.5, 35.0, W - 9000, grp=GOLD, raw={"arm": "wide15"})
    store.update_position(pid, closed=W - 8000, proceeds=0.0, pnl=-35.0, how="settled no")
    s.step(W + 20)
    assert decisions(store) == ["wide_stopped"] and store.get_kv("wide_stopped:live")["stop_usd"] == 35.0


def test_the_other_markets_are_sized_by_their_own_record(tmp_path):
    v, s, store = held(tmp_path, act="hold")
    assert v.placed[0]["size"] * 0.48 == pytest.approx(0.50, abs=0.01)                  # before there is a record
    s2, st2 = make(tmp_path / "b", Venue(), series=[GOLD], learn_exits=True, explore_stake_usd=0.50, explore_max_usd=0.99)
    for i in range(110):                                        # 110 graded fills in 55 windows, each 5c worse after 60 s
        st2.open_position("live", f"m{i}", "yes", 1.0, 0.50, 0.50, W - 90000 + i, grp=GOLD,
                          raw={"arm": "wide15", "streak": 3, "window_close": W - (i // 2) * WINDOW_S})
        st2.update_position(i + 1, closed=W - 100, proceeds=0.5, pnl=0.0, how="settled no")
        st2.log("book", market=f"m{i}", ts=W - 90000 + i + 62, yes_bid=0.44, no_bid=0.54)
    s2.step(W + 20)
    assert s2.venue.placed[0]["size"] * 0.48 == pytest.approx(0.50, abs=0.01)
