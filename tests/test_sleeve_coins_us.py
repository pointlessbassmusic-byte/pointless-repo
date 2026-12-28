"""Polymarket US 15-minute coin markets under the Kalshi coin bot's code (sleeve `pmus15`)."""
import re
from pathlib import Path

import pytest
import yaml

from sportsbot.core.types import Order, OrderStatus, Side
from sportsbot.exchanges.polymarket_us import PolymarketUSClient
from sportsbot.sleeves.base import Guard, SleeveStore
from sportsbot.sleeves.coins_us import (FOUND, SERIES, CoinsUSSleeve, KalshiSizes, PMUSCoinVenue, coin_of, opens_at, report,
                                        slug_for)
from sportsbot.sleeves.crypto15 import WINDOW_S, NotReady

ROOT = Path(__file__).resolve().parents[1]
W = 1_797_900_300 - 1_797_900_300 % WINDOW_S
BTC, HYPE = "KXBTC15M", "KXHYPE15M"


class Clock:
    t = float(W + 3)

    def __call__(self):
        return self.t


class FakeStream:
    last_error = None

    def __init__(self, clock):
        self.clock, self.books, self.watched, self.restarts, self.started, self.n = clock, {}, set(), 0, 0, 0
        self.hole, self.prints, self.silent = None, [], 0.2

    def silent_s(self):
        return self.silent

    def watch(self, slugs):
        self.watched = set(slugs)

    def start(self):
        self.started += 1

    def stop(self):
        pass

    def restart(self):
        self.restarts += 1

    def used(self):
        return self.n

    def quote(self, slug):
        b = self.books.get(slug)
        return None if b is None else {"at": self.clock() - b.get("age", 0.2), "bid": b["bid"], "bid_qty": 50.0, "ask": b["ask"],
                                       "ask_qty": 40.0}

    def record(self, slug, placed, until):
        return self.hole, self.prints

    def status(self):
        return {"connected": True}


class FakeGateway:
    """Index values by (coin, boundary); one read a call, always ready."""

    def __init__(self, clock):
        self.clock, self.index, self.reads, self.settled, self.open = clock, {}, [], {}, True

    def ready(self):
        return self.open

    def _get(self, path, params):
        p = [v for k, v in params if k == "to"][0]
        self.reads.append(p)
        return {"series": [{"asset": {"symbol": c}, "candles": [{"timestamp": t - 1, "close": str(v), "tickCount": 3}]}
                           for (c, t), v in self.index.items() if t == p]}

    def settlement(self, slug):
        r = self.settled.get(slug)
        return None if r is None else {"open": 1.0, "close": 2.0, "up": r}


class FakeClient(PolymarketUSClient):
    """The real client's order bodies and parsing, with the wire replaced."""

    def __init__(self):
        super().__init__(key_id="k", secret_key="s", http=object())
        self.sent, self.orders, self.net, self.lose, self.canceled = [], {}, {}, False, []
        self.reject, self.down = None, False

    def _post_once(self, path, body, idempotency_key=""):
        if path.endswith("/cancel"):
            oid = path.split("/")[-2]
            self.canceled.append((oid, body["marketSlug"]))
            if self.orders[oid]["state"] in ("ORDER_STATE_NEW", "ORDER_STATE_PARTIALLY_FILLED"):
                self.orders[oid]["state"] = "ORDER_STATE_CANCELED"
            return {}
        self.sent.append((body, idempotency_key))
        oid = f"o{len(self.sent)}"
        if self.reject:
            return {"id": oid, "executions": [{"type": "EXECUTION_TYPE_REJECTED", "orderRejectReason": self.reject}]}
        self.orders[oid] = {"id": oid, "marketSlug": body["marketSlug"], "intent": body["intent"], "price": body["price"],
                            "quantity": body["quantity"], "cumQuantity": 0, "state": "ORDER_STATE_NEW"}
        if self.lose:
            raise TimeoutError("answer lost")
        return {"id": oid, "executions": []}

    def _get(self, path, params=None, auth=False):
        if self.down:
            raise RuntimeError("down")
        if path == "/v1/orders/open":
            return {"orders": [o for o in self.orders.values() if o["state"] == "ORDER_STATE_NEW"]}
        if path == "/v1/portfolio/positions":
            return {"positions": {s: {"netPositionDecimal": n} for s, n in self.net.items()}, "eof": True}
        if path == "/v1/account/balances":
            return {"balances": [{"currency": "USD", "buyingPower": 88.5}]}
        return {"order": self.orders[path.rsplit("/", 1)[1]]}

    def fill(self, oid, q):
        o = self.orders[oid]
        o["cumQuantity"] = q
        o["state"] = "ORDER_STATE_FILLED" if q >= o["quantity"] - 1e-9 else "ORDER_STATE_PARTIALLY_FILLED"
        self.net[o["marketSlug"]] = self.net.get(o["marketSlug"], 0) + (q if o["intent"].endswith("LONG") else -q)


class Sizes:
    """The Kalshi bot's book: what each (series, arm) has done, as (won, of)."""

    def __init__(self, record=None, run3=0.5, stake=3.0):
        self.rows, self.run3, self.usd, self.marks = [], run3, stake, {}
        for (series, arm), (won, of) in (record or {}).items():
            self.rows += [{"closed": 1.0, "grp": series, "side": "yes", "price": 0.5, "pnl": 0.0,
                           "id": len(self.rows) + i, "opened": 1.0, "market": f"m{i}", "raw": {"arm": arm, "final": "yes" if i < won else "no", "window_close": i}} for i in range(of)]

    def positions(self, mode="live", open_only=False):
        return self.rows

    def logs(self, kind, market=None):
        return []

    def stake(self):
        return self.usd

    def get_kv(self, key):
        return {"run_of_3": {"usd": self.run3}} if key == "explore_size" else None


def make(tmp_path, runs="ddd", live=True, sizes=None, series=(BTC, "KXETH15M", "KXSOL15M"), **cfg):
    """`runs`: up/down of the windows before W, oldest first, the same for every coin."""
    clock = Clock()
    stream, gw, client = FakeStream(clock), FakeGateway(clock), FakeClient()
    for s in series:
        v = 100.0
        for k in range(len(runs), -1, -1):
            gw.index[(coin_of(s), W - k * WINDOW_S)] = v
            v += 0 if k == 0 else (1 if runs[len(runs) - k] == "u" else -1)
        stream.books[slug_for(s, W + WINDOW_S)] = {"bid": 0.48, "ask": 0.50}
    venue = PMUSCoinVenue(client, stream, gw, clock)
    store = SleeveStore(str(tmp_path / "data" / "sleeve_pmus15.sqlite"))
    conf = {**yaml.safe_load((ROOT / "config" / "sleeve_pmus15.yaml").read_text()), "series": list(series), **cfg}
    guard = None
    if live:
        guard = Guard("pmus15", store, "paper", conf["stop_usd"])
        guard.armed, guard.mode, guard.armed_reason = True, "live", "test"
    return CoinsUSSleeve(conf, store, venue, guard, sizes=sizes or Sizes()), store, clock, client, stream, gw


def go(sl, clock, start, n, step=1.0):
    for i in range(n):
        clock.t = start + i * step
        sl.step(clock.t)


def until_sent(sl, clock, client):
    """Passes up to the one that sends the orders, and no further."""
    for i in range(12):
        clock.t = W + 1.0 + i
        sl.step(clock.t)
        if client.sent:
            return clock.t
    raise AssertionError("no order")


def decisions(store, series=BTC):
    return [r["data"]["action"] for r in store.logs("decision") if r["data"]["series"] == series]


# ------------------------------------------------------------------ names and values
def test_names_and_times():
    assert slug_for(BTC, 1798265700) == "cpc-btc-updown-15m-2026-12-26-0600z"
    assert slug_for(HYPE, 1798265700) == "cpchype-hype-updown-15m-2026-12-26-0600z"
    assert opens_at("cpchype-hype-updown-15m-2026-12-26-0600z") == 1798264800
    assert opens_at("cpc-btc-updown-5m-2026-12-26-0600z") is None and opens_at("aec-nfl-kc-buf-2026-12-26") is None


def test_three_the_same_way_rests_one_post_only_bid_on_the_other_side_with_an_expiry(tmp_path):
    sl, store, clock, client, _, _ = make(tmp_path, "uddd")
    go(sl, clock, W + 1, 8)
    assert len(client.sent) == 3 and decisions(store) == ["order"]
    body, key = client.sent[0]
    assert body["marketSlug"] == slug_for(BTC, W + WINDOW_S) and body["intent"] == "ORDER_INTENT_BUY_LONG"
    assert body["participateDontInitiate"] is True and body["tif"] == "TIME_IN_FORCE_GOOD_TILL_DATE"
    assert float(body["price"]["value"]) == 0.48 and key == f"us15-l-{body['marketSlug']}"
    assert body["quantity"] == 6.25                               # $3.00, doubled on Bitcoin and halved here, at 48c
    assert store.orders("live")[0]["raw"]["streak"] == 3
    go(sl, clock, W + 20, 5)
    assert len(client.sent) == 3                                   # one order a window


def test_a_wide_book_gets_no_streak_bid_until_it_closes_up(tmp_path):
    sl, store, clock, client, stream, _ = make(tmp_path)
    for b in stream.books.values():
        b.update(bid=0.40, ask=0.59)
    go(sl, clock, W + 1, 12)
    assert not client.sent and not decisions(store)
    stream.books[slug_for(BTC, W + WINDOW_S)].update(bid=0.48, ask=0.51)
    go(sl, clock, W + 14, 12)
    assert len(client.sent) == 1 and decisions(store) == ["order"] and decisions(store, "KXETH15M") == ["wide_book"]
    stream.books[slug_for("KXETH15M", W + WINDOW_S)].update(bid=0.48, ask=0.49)
    go(sl, clock, W + 30, 10)
    assert len(client.sent) == 1


def test_streaks_can_be_turned_off_and_such_a_window_gets_no_bet_at_all(tmp_path):
    sl, store, clock, client, stream, _ = make(tmp_path, series=(BTC, "KXETH15M", "KXSOL15M", HYPE), streaks=False)
    stream.books[slug_for(HYPE, W + WINDOW_S)] = {"bid": 0.75, "ask": 0.77}
    go(sl, clock, W + 1, 10)
    go(sl, clock, W + 120, 5)
    assert not client.sent and decisions(store) == ["streaks_off"]


def test_a_run_up_bids_on_down_in_the_venues_yes_price(tmp_path):
    sl, store, clock, client, _, _ = make(tmp_path, "duuu")
    go(sl, clock, W + 1, 8)
    body = client.sent[0][0]
    assert body["intent"] == "ORDER_INTENT_BUY_SHORT" and float(body["price"]["value"]) == 0.50
    o = store.orders("live")[0]
    assert o["side"] == "no" and o["price"] == 0.50


def test_level_counts_as_up_and_two_in_a_row_is_no_signal(tmp_path):
    sl, store, clock, client, _, gw = make(tmp_path, "udd")
    go(sl, clock, W + 1, 8)
    assert not client.sent and decisions(store) == ["no_streak"]
    assert sl.venue._went("btc", W) == "no"
    gw.index[("btc", W)] = sl.venue.values["btc"][W] = sl.venue.values["btc"][W - WINDOW_S]
    assert sl.venue._went("btc", W) == "yes"


def test_nothing_is_sent_without_the_value_the_history_or_a_live_book(tmp_path):
    sl, store, clock, client, _, gw = make(tmp_path / "a")
    for c in ("btc", "eth", "sol"):
        gw.index.pop((c, W))                                       # the last window's value never comes
    go(sl, clock, W + 1, 125)
    assert not client.sent and decisions(store) == ["no_result_in_time"] and not store.logs("error")
    sl, store, clock, client, _, gw = make(tmp_path / "b")
    for c in ("btc", "eth", "sol"):
        gw.index.pop((c, W - 2 * WINDOW_S))                        # a hole behind it: not a run of one
    go(sl, clock, W + 1, 125)
    assert not client.sent and decisions(store) == ["no_history_in_time"] and not store.logs("error")
    sl, store, clock, client, stream, _ = make(tmp_path / "c")
    for b in stream.books.values():
        b["age"] = 31.0                                            # a book that stopped moving is not a live one
    go(sl, clock, W + 1, 125)
    assert not client.sent and decisions(store) == ["market_not_open_in_time"]
    sl, store, clock, client, stream, _ = make(tmp_path / "d")
    stream.books.clear()
    go(sl, clock, W + 1, 125)
    assert not client.sent and decisions(store) == ["market_not_open_in_time"] and not store.logs("error")


def test_a_gap_filled_price_is_not_used_at_first(tmp_path):
    sl, _, clock, _, _, gw = make(tmp_path)
    gw._get = lambda path, params: {"series": [{"asset": {"symbol": "btc"}, "candles": [
        {"timestamp": W - 1, "close": "5", "tickCount": 0}, {"timestamp": W, "close": "9", "tickCount": 4}]}]}
    sl.venue._read(W, ["btc"], W + 2)
    assert sl.venue.values.get("btc") is None
    sl.venue._read(W, ["btc"], W + 6)
    assert sl.venue.values["btc"] == {W: 5.0}


# ------------------------------------------------------------------ sizes
def test_every_size_is_half_of_the_kalshi_bots_bet(tmp_path):
    record = {(BTC, "t967"): (43, 69), ("KXSOL15M", "t967"): (31, 58), (HYPE, "wide15"): (32, 72), ("KXZEC15M", "wide15"): (31, 49),
              (BTC, "breakaway"): (7, 11), ("KXSOL15M", "breakaway"): (20, 25)}
    sl, *_ = make(tmp_path, sizes=Sizes(record), series=SERIES, coin_x={}, floor_usd=0.0)
    full = {s: round(sl.stake * sl.win_x(s, "t967")[0], 4) for s in (BTC, "KXETH15M", "KXSOL15M")}
    assert full == {BTC: 2.8125, "KXETH15M": 1.5, "KXSOL15M": 1.5}                    # half of $5.62, $3 and $3
    wide = {s: round(sl._wide_size(0, s) * sl.win_x(s, "wide15")[0] * sl.arm_x["wide15"], 4) for s in (HYPE, "KXZEC15M")}
    assert wide == {HYPE: 0.125, "KXZEC15M": 0.2344}                                  # half of $0.25 and $0.47
    base = sl.break_size()[0]
    assert base == 0.5
    brk = {s: round(base * sl.win_x(s, "breakaway")[0] * sl.arm_x["breakaway"], 4) for s in (BTC, "KXSOL15M", HYPE)}
    assert brk == {BTC: 0.7031, "KXSOL15M": 1.4062, HYPE: 0.375}                      # half of $1.41, $2.81 and $0.75


def test_with_kalshi_doubled_on_four_coins_this_venue_bets_what_kalshi_did_before(tmp_path):
    x = {c: 2.0 for c in (BTC, "KXSOL15M", "KXZEC15M", "KXBNB15M")}
    record = {(BTC, "t967"): (43, 69), (HYPE, "wide15"): (32, 72), ("KXZEC15M", "wide15"): (31, 49), ("KXBNB15M", "breakaway"): (18, 22)}
    sl, *_ = make(tmp_path, sizes=Sizes(record), series=SERIES, coin_x=x)
    assert sl.stake * sl.times(BTC, "t967") == pytest.approx(5.625)                    # Kalshi's $5.62; $11.25 there now
    assert sl.stake * sl.times("KXETH15M", "t967") == pytest.approx(1.5)               # not on the list: still half
    assert sl._wide_size(0, "KXZEC15M") * sl.times("KXZEC15M", "wide15") == pytest.approx(0.46875)
    assert sl.break_size()[0] * sl.times("KXBNB15M", "breakaway") == pytest.approx(2.8125)
    assert sl.break_size()[0] * sl.times(HYPE, "breakaway") == pytest.approx(0.375)


def test_over_sixty_percent_on_kalshi_bets_at_least_the_minimum_here_and_a_losing_record_here_still_halves_it(tmp_path):
    record = {(HYPE, "breakaway"): (62, 96), ("KXZEC15M", "wide15"): (53, 80), (HYPE, "wide15"): (48, 98), ("KXETH15M", "t967"): (57, 98),
              (BTC, "t967"): (58, 94)}
    sl, *_ = make(tmp_path, sizes=Sizes(record), series=SERIES)
    assert sl.bet_usd(HYPE, "breakaway", 0.5) == 2.81 and sl.bet_usd("KXZEC15M", "wide15", 0.5) == 5.57      # 64.6% and 66.2%
    assert sl.bet_usd(HYPE, "wide15", 0.5) == pytest.approx(0.125) and sl.bet_usd("KXETH15M", "t967", 3.0) == pytest.approx(2.8125)
    assert sl.bet_usd(BTC, "t967", 3.0) == pytest.approx(5.625)                        # already higher
    assert sl.bet_usd("KXBNB15M", "wide15", 0.5) == pytest.approx(0.25)                # no record, no minimum
    sl._own_check = {"wide15": {"times": 0.5}}
    assert sl.bet_usd("KXZEC15M", "wide15", 0.5) == pytest.approx(2.785)


def test_an_unreadable_kalshi_book_means_the_base_size_and_is_said_once(tmp_path):
    sl, store, *_ = make(tmp_path, sizes=KalshiSizes(str(tmp_path / "none.sqlite")))
    assert sl.win_x(BTC, "t967")[0] == 0.5 and sl.break_size()[0] == 0.5 and sl._wide_size(0, HYPE) == 0.5
    assert len(store.logs("error")) == 1 and not (tmp_path / "none.sqlite").exists()


def test_the_kalshi_book_is_read_and_never_written(tmp_path):
    path = str(tmp_path / "sleeve_crypto15.sqlite")
    k = SleeveStore(path)
    for i in range(4):
        pid = k.open_position("live", f"m{i}", "yes", 1, 0.5, 0.5, 1.0, grp=BTC, raw={"arm": "t967"})
        k.update_position(pid, closed=2.0, pnl=0.5, raw={"arm": "t967", "final": "yes"})
    k.open_position("paper", "p", "no", 1, 0.5, 0.5, 1.0, grp=BTC, raw={"arm": "t967"})
    s = KalshiSizes(path)
    assert len(s.positions()) == 4 and s.get_kv("explore_size") is None
    with pytest.raises(Exception, match="readonly"):
        s._open().conn.execute("DELETE FROM positions")
    sl, *_ = make(tmp_path, sizes=s)
    assert sl.win_x(BTC, "t967") == (3.75 / 2, 4, 4) and sl.store.path.endswith("sleeve_pmus15.sqlite")


def test_the_size_follows_the_kalshi_bot_when_it_is_changed(tmp_path):
    k = SleeveStore(str(tmp_path / "sleeve_crypto15.sqlite"))
    k.log("start", mode="live", stake=3.0)
    sl, *_ = make(tmp_path, sizes=KalshiSizes(k.path))
    assert sl.stake == 3.0
    k.log("start", mode="live", stake=1.0)
    k.log("start", mode="paper", stake=2.0)
    sl.refresh_stake()
    assert sl.stake == 1.0
    sl.kalshi.path = str(tmp_path / "gone.sqlite")
    sl.refresh_stake()
    assert sl.stake == 1.0


def test_a_smaller_coins_own_record_decides_as_it_does_on_kalshi(tmp_path):
    k = SleeveStore(str(tmp_path / "sleeve_crypto15.sqlite"))
    k.log("start", mode="live", stake=3.0)
    k.set_kv("explore_size", {"run_of_3": {"usd": 0.9}})
    for i in range(100):
        t = W - (i + 5) * WINDOW_S
        pid = k.open_position("live", f"m{i}", "yes", 1, 0.5, 0.5, float(t), grp=HYPE,
                              raw={"arm": "wide15", "streak": 3, "window_close": t + 900})
        k.update_position(pid, closed=t + 900.0, pnl=-0.1)
        k.log("book", market=f"m{i}", ts=t + 61.0, yes_bid=0.44, no_bid=0.54)
    sl, *_ = make(tmp_path, sizes=KalshiSizes(k.path), series=SERIES)
    assert sl._wide_size(W, HYPE) == 0.5 and sl._wide_size(W, "KXBNB15M") == 0.9
    assert not sl._marks and len(sl.kalshi.marks) == 100


@pytest.mark.parametrize("bad", [{"size_x": 0.6}, {"size_x": 0}, {"stop_usd": 151.0}, {"wide_stop_usd": 51.5}, {"window_usd": 51.0}, {"coin_x": {BTC: 2.5}}, {"floor_usd": 3.0}, {"floor_top_usd": 5.6}, {"floor_top_usd": 5.0, "floor_top_win": 0.6}, {"floor_win": 0.5}, {"coin_x": {"KXETH15M": 2.0}}, {"series": ["KXNEAR15M"]},
                                 {"series": ["KXXRP15M"]}, {"learn_exits": True}, {"max_spread": 0.04}, {"explore_stake_usd": 0.5}, {"win_x_75": 4.0}])
def test_nothing_above_what_was_agreed_starts(tmp_path, bad):
    with pytest.raises(ValueError):
        make(tmp_path, **bad)


# ------------------------------------------------------------------ the life of an order
def test_a_fill_is_booked_and_settles_on_the_published_result(tmp_path):
    sl, store, clock, client, _, gw = make(tmp_path)
    go(sl, clock, W + 1, 6)
    client.fill("o1", client.sent[0][0]["quantity"])
    go(sl, clock, W + 10, 3)
    pos = store.positions("live", open_only=True)
    assert len(pos) == 1 and pos[0]["size"] == 6.25 and pos[0]["price"] == 0.48
    go(sl, clock, W + 121, 8)
    assert {o for o, _ in client.canceled} == {"o2", "o3"}          # two minutes: the rest are cancelled
    assert not store.orders("live", status="resting")
    gw.settled[pos[0]["market"]] = True
    client.net.clear()
    for c in ("btc", "eth", "sol"):
        gw.index[(c, W + WINDOW_S)] = 1.0                          # the index says down ...
    go(sl, clock, W + WINDOW_S + 1, 12)
    p = store.positions("live")[0]
    assert p["closed"] and p["pnl"] == pytest.approx(6.25 * 0.52)   # ... the published result is what counts
    assert sl.venue.checked == 1 and sl.venue.wrong == 1
    out = report(store, "live", 50.0)
    assert out["by_arm"]["streak_btc_eth_sol"]["filled_orders"] == 1 and "btc" in out["by_market"]


def test_a_refused_post_only_order_is_not_retried(tmp_path):
    sl, store, clock, client, _, _ = make(tmp_path)
    client.reject = "ORD_REJECT_REASON_POST_ONLY"
    go(sl, clock, W + 1, 20)
    assert len(client.sent) == 3 and decisions(store) == ["rejected"] and store.resting_cost("live") == 0


def test_a_lost_answer_is_found_among_the_open_orders(tmp_path):
    sl, store, clock, client, _, _ = make(tmp_path)
    client.lose = True
    go(sl, clock, W + 1, 5)
    assert len(client.sent) == 3 and store.resting_cost("live") > 4.4        # held against the limit meanwhile
    go(sl, clock, W + 7, 4)
    assert [o["order_id"] for o in store.orders("live")] and all(o["order_id"] for o in store.orders("live"))
    client.fill(store.orders("live")[0]["order_id"], 6.25)
    go(sl, clock, W + 12, 3)
    assert len(store.positions("live")) == 1 and len(client.sent) == 3


def test_a_lost_answer_that_filled_at_once_is_found_by_its_position(tmp_path):
    sl, store, clock, client, _, _ = make(tmp_path)
    client.lose = True
    t = until_sent(sl, clock, client)
    for i in range(1, len(client.sent) + 1):
        client.fill(f"o{i}", client.sent[i - 1][0]["quantity"])
    go(sl, clock, t + 1, 6)
    assert all(o["status"] == "filled" and o["order_id"].startswith(FOUND) for o in store.orders("live"))
    assert len(store.positions("live")) == len(client.sent)
    assert sum(p["size"] for p in store.positions("live")) == pytest.approx(sum(b["quantity"] for b, _ in client.sent))


def test_a_lost_answer_that_never_arrived_is_a_refusal_only_after_its_time_is_up(tmp_path):
    sl, store, clock, client, _, _ = make(tmp_path)
    client.lose = True
    t = until_sent(sl, clock, client)
    client.orders.clear()
    go(sl, clock, t + 1, 5)
    assert all(o["status"] == "resting" for o in store.orders("live"))
    go(sl, clock, W + 185, 4)
    assert all(o["status"] == "rejected" and o["raw"]["never_placed"] for o in store.orders("live"))


def test_a_venue_that_cannot_be_read_never_means_nothing_filled(tmp_path):
    sl, store, clock, client, _, _ = make(tmp_path)
    go(sl, clock, W + 1, 6)
    client.down = True
    go(sl, clock, W + 121, 10)
    assert len(store.orders("live", status="resting")) == 3
    client.down = False
    client.fill("o1", 1.0)
    client.orders["o1"]["state"] = "ORDER_STATE_CANCELED"
    go(sl, clock, W + 140, 6)
    assert store.positions("live")[0]["size"] == 1.0 and not store.orders("live", status="resting")


class SlowGateway(FakeGateway):
    """One read a second, as the real one."""

    def __init__(self, clock):
        super().__init__(clock)
        self.last = 0.0

    def ready(self):
        return self.clock() - self.last >= 0.95

    def _get(self, path, params):
        self.last = self.clock()
        return super()._get(path, params)

    def settlement(self, slug):
        self.last = self.clock()
        self.asked = [*getattr(self, "asked", []), slug]
        return super().settlement(slug)


@pytest.mark.parametrize("hole", [None, W, W - 3 * WINDOW_S])
def test_a_missing_value_or_a_market_with_no_result_never_holds_up_the_other_bets(tmp_path, hole):
    sl, store, clock, client, _, gw = make(tmp_path)
    slow = SlowGateway(clock)
    slow.index = gw.index
    sl.venue.gw = slow
    go(sl, clock, W + 1, 12)
    assert len(client.sent) == 3
    for i, (b, _) in enumerate(client.sent, 1):
        client.fill(f"o{i}", b["quantity"])
    go(sl, clock, W + 14, 4)
    markets = [p["market"] for p in store.positions("live", open_only=True)]
    assert len(markets) == 3
    if hole:                                                       # one value never comes
        sl.venue.values["btc"].pop(hole, None)
        slow.index.pop(("btc", hole))
    for c in ("eth", "sol"):
        slow.index[(c, W + WINDOW_S)] = 1.0
    slow.settled = {markets[1]: True, markets[2]: True}            # and one market never settles
    go(sl, clock, W + WINDOW_S + 1, 200)
    assert [p["market"] for p in store.positions("live", open_only=True)] == markets[:1]


def test_a_lost_order_that_could_not_be_looked_for_in_time_is_not_written_off(tmp_path):
    sl, store, clock, client, _, _ = make(tmp_path)
    client.lose = True
    t = until_sent(sl, clock, client)
    client.down = True
    go(sl, clock, t + 1, 30)
    client.down = False
    client.orders.clear()                                          # back after the window: no order, no position
    held = store.resting_cost("live")
    go(sl, clock, W + WINDOW_S + 60, 5)
    assert held > 4 and store.resting_cost("live") == held and len(store.logs("unresolved")) == 3
    assert all(o["status"] == "resting" for o in store.orders("live"))


def test_a_silent_connection_is_dead_for_both_kinds_of_bet(tmp_path):
    sl, store, clock, client, stream, _ = make(tmp_path / "a", "udu", series=(BTC, "KXETH15M", "KXSOL15M", HYPE))
    stream.books[slug_for(HYPE, W + WINDOW_S)] = {"bid": 0.75, "ask": 0.77}
    stream.silent = 6.0
    go(sl, clock, W + 1, 10)
    go(sl, clock, W + 120, 10)
    assert not client.sent
    stream.silent = 0.1
    go(sl, clock, W + 180, 3)
    assert len(client.sent) == 1
    sl, _, clock, client, stream, _ = make(tmp_path / "b")
    stream.silent = 6.0
    go(sl, clock, W + 1, 10)
    assert not client.sent


# ------------------------------------------------------------------ no streak
def test_a_coin_that_breaks_away_gets_one_small_bid_and_none_where_an_order_rests(tmp_path):
    sl, store, clock, client, stream, _ = make(tmp_path, "udu", series=(BTC, "KXETH15M", "KXSOL15M", HYPE),
                                               sizes=Sizes({(HYPE, "breakaway"): (29, 44)}))
    stream.books[slug_for(HYPE, W + WINDOW_S)] = {"bid": 0.75, "ask": 0.77}
    go(sl, clock, W + 1, 10)
    assert not client.sent
    go(sl, clock, W + 120, 5)
    assert len(client.sent) == 1
    b = client.sent[0][0]
    assert b["marketSlug"].startswith("cpchype") and float(b["price"]["value"]) == 0.75 and b["quantity"] == 7.42    # $5.57: 66% won on Kalshi
    go(sl, clock, W + 180, 5)
    assert len(client.sent) == 1


# ------------------------------------------------------------------ guards
def test_the_two_loss_limits(tmp_path):
    sl, store, clock, client, _, _ = make(tmp_path)
    pid = store.open_position("live", "x", "yes", 60, 0.85, 51.0, W - 5000.0, grp=HYPE, raw={"arm": "wide15", "window_close": 1})
    store.update_position(pid, closed=W - 4000.0, pnl=-51.0, proceeds=0)
    assert not sl._wide_room(0.1) and sl.guard.blocked() is None
    pid = store.open_position("live", "y", "yes", 132, 0.75, 99.0, W - 5000.0, grp=BTC, raw={"arm": "t967", "window_close": 1})
    store.update_position(pid, closed=W - 4000.0, pnl=-99.0, proceeds=0)
    go(sl, clock, W + 1, 6)
    assert not client.sent and "permanent stop" in sl.guard.blocked()


def test_other_bets_on_the_account_do_not_pause_it_and_an_unexplained_one_does(tmp_path):
    sl, store, clock, client, _, _ = make(tmp_path)
    go(sl, clock, W + 1, 6)
    client.fill("o1", 6.25)
    go(sl, clock, W + 10, 3)
    mkt = store.positions("live")[0]["market"]
    client.net.update({"aec-nba-lal-bos-2026-12-26": 9.0, "cpc-btc-updown-5m-2026-12-26-0600z": 4.0,
                       slug_for(BTC, W): 3.0, slug_for(HYPE, W + WINDOW_S): 7.0})       # sports, 5 minutes, a finished window, by hand
    for t in (W + 200, W + 270, W + 340):
        go(sl, clock, t, 1)
    assert sl.guard.blocked() is None
    client.net[mkt] = 5.0                                          # the operator's own order in our market too
    for t in (W + 410, W + 480):
        go(sl, clock, t, 1)
    assert sl.guard.blocked() is None and store.logs("by_hand")
    client.orders["o1"]["cumQuantity"] = 5.0                       # it was ours after all: the book is wrong
    for t in (W + 550, W + 620):
        go(sl, clock, t, 1)
    assert "venue mismatch" in sl.guard.blocked()


def test_cash_is_checked_against_a_full_window(tmp_path):
    sl, store, clock, client, _, _ = make(tmp_path)
    go(sl, clock, W + 1, 6)
    go(sl, clock, W + 430, 1)
    assert store.get_kv("cash_by_index")["0"].startswith("enough")
    client._get = lambda *a, **k: {"balances": [{"currency": "USD", "buyingPower": 1.0}]}
    sl._next.pop("cash")
    sl._check_cash(W + 440)
    row = store.logs("cash_low")[0]["data"]["detail"]
    assert "Polymarket US" in row and "kalshi" not in row.lower()


def test_paper_sends_nothing_and_a_hole_in_the_record_fills_nothing(tmp_path):
    sl, store, clock, client, stream, _ = make(tmp_path, live=False)
    stream.hole = "connection dropped during the rest"
    go(sl, clock, W + 1, 6)
    go(sl, clock, W + 121, 3)
    assert not client.sent and len(store.orders("paper", status="resting")) == 3
    stream.hole, stream.prints = None, [(W + 50, 0.47, 5.0, "down"), (W + 50, 0.40, 5.0, None)]
    go(sl, clock, W + 140, 3)
    assert not client.sent and len(store.positions("paper")) == 3


def test_the_connection_is_renewed_only_in_the_quiet_minute(tmp_path):
    sl, _, clock, _, stream, _ = make(tmp_path)
    stream.n = 6
    go(sl, clock, W + 1, 5)
    go(sl, clock, W + 300, 3)
    assert stream.restarts == 0 and stream.started == 1 and len(stream.watched) == 3
    go(sl, clock, W + 790, 1)
    assert stream.restarts == 1
    go(sl, clock, W + 850, 1)
    assert len(stream.watched) == 6                                # the next window's markets too


def test_reads_that_raise_say_so():
    v = PMUSCoinVenue(FakeClient(), FakeStream(Clock()), FakeGateway(Clock()), Clock())
    with pytest.raises(NotReady):
        v.book("cpc-btc-updown-15m-2026-12-26-0600z")
    v.client.down = True
    for f in (v.positions, v.balance, lambda: v.order("o1")):
        with pytest.raises(RuntimeError):
            f()
    assert v.order(FOUND + "nothing") is None and isinstance(Order(market_id="m", side=Side.YES, price=.5, size=1).status, OrderStatus)


def test_the_go_live_script_knows_it():
    sh = (ROOT / "deploy" / "golive_sleeve.sh").read_text()
    unit = (ROOT / "deploy" / "sportsbot-sleeve-pmus15.service").read_text()
    assert "crypto15|other15|pmus15|tennis|tabletennis) ;;" in sh and "sleeve-run pmus15" in unit and "tennis" not in unit
    assert "SPORTSBOT_LIVE" not in unit and "pmus15" in (ROOT / "deploy" / "export_reports.sh").read_text()
    kal, us = (yaml.safe_load((ROOT / "config" / f"sleeve_{n}.yaml").read_text()) for n in ("crypto15", "pmus15"))
    for k in ("win_x_55", "win_x_75", "breakaway_x", "wide_x", "breakaway_gap", "wide_stake_usd", "min_streak", "cancel_after_s", "coin_x", "floor_usd", "floor_win", "floor_top_win"):
        assert us[k] == kal[k], k                                  # the same rule: only size_x is different
    assert (us["stop_usd"], kal["stop_usd"], us["floor_top_usd"], kal["floor_top_usd"]) == (150, 250, 5.57, 11.14) and (us["wide_stop_usd"], kal["wide_stop_usd"]) == (51, 85) and (us["window_usd"], kal["window_usd"]) == (50, 100) and us["streaks"] is True and us["mode"] == "paper"
    assert us["max_spread"] == 0.03 and "max_spread" not in kal and "streaks" not in kal
    assert us["stake_usd"] == 1.0                                  # the smallest, for when the Kalshi bot's book is unread
    assert re.search(r"\$150 lost, and at \\\$51 lost", sh)


def test_an_orders_answer_comes_well_inside_the_time_the_client_waits():
    """2026-12-27: the venue held a resting order's answer for 5 s and the client gave up at 5 s, so every order looked
    lost and the other coins stood in line behind it."""
    from sportsbot.exchanges.polymarket_us import MAX_BLOCK_S
    from sportsbot.sleeves.coins_us import OneTry
    assert MAX_BLOCK_S.isdigit() and int(MAX_BLOCK_S) + 3 <= OneTry(key_id="k", secret_key="s", timeout=5.0).http.timeout.read


def _bets(store, n, mark, pnl, arm="t967", first=0):
    for i in range(first, first + n):
        w, m = 1000.0 + 900 * i, f"m{i}"
        store.update_position(store.open_position("live", m, "yes", 1.0, 0.50, 0.50, w + 10, BTC, {"arm": arm, "window_close": w}),
                              closed=w + 900, pnl=pnl)
        store.log("book", market=m, ts=w + 75, yes_bid=0.50 + mark + 0.001 * (i % 3), no_bid=0.50 - mark - 0.001 * (i % 3))


def test_its_own_losing_record_halves_the_bets_here_and_nothing_ever_raises_them(tmp_path):
    sl, store, *_ = make(tmp_path, sizes=Sizes({(BTC, "t967"): (4, 4)}))
    full = 3.75 / 2
    _bets(store, 39, -0.05, -0.10)
    sl.check_own(1e6)
    assert sl.win_x(BTC, "t967")[0] == full                      # one fill short of the count
    _bets(store, 1, -0.05, -0.10, first=39)
    sl.check_own(1e6)
    assert sl.win_x(BTC, "t967")[0] == full / 2 and sl.win_x(BTC, "breakaway")[0] == 0.5      # that kind of bet alone
    assert store.logs("own_size")[-1]["data"]["times"] == 0.5
    assert CoinsUSSleeve(sl.cfg, store, sl.venue, sl.guard, sizes=sl.kalshi).own_x("t967") == 0.5      # after a restart too
    _bets(store, 1, -0.05, 50.0, first=40)                       # in profit after all: back to Kalshi's half, no more
    sl.check_own(1e6)
    assert sl.win_x(BTC, "t967")[0] == full


@pytest.mark.parametrize("mark,pnl", [(-0.05, 0.10), (0.05, -0.10), (0.05, 0.10)])
def test_one_bad_sign_alone_cuts_nothing_and_a_good_record_adds_nothing(tmp_path, mark, pnl):
    sl, store, *_ = make(tmp_path)
    _bets(store, 60, mark, pnl)
    sl.check_own(1e6)
    assert sl.own_x("t967") == 1.0


def test_the_check_runs_by_itself(tmp_path):
    sl, store, clock, *_ = make(tmp_path)
    _bets(store, 40, -0.05, -0.10)
    go(sl, clock, W + 1, 3)
    assert store.get_kv("own_check:live") is None                # never in front of a window's entries
    go(sl, clock, W + 301, 2)
    assert store.get_kv("own_check:live")["t967"]["times"] == 0.5


def test_btc_and_sol_bet_a_flat_quarter_without_a_gap_and_stop_at_five_dollars(tmp_path):
    assert yaml.safe_load((ROOT / "config" / "sleeve_pmus15.yaml").read_text())["lean_series"] == []      # off since 2026-12-28
    sl, store, clock, client, stream, _ = make(tmp_path, "udu", lean_series=[BTC, "KXSOL15M"], sizes=Sizes({(BTC, "lean"): (9, 9), (BTC, "breakaway"): (9, 9)}))
    stream.books[slug_for(BTC, W + WINDOW_S)].update(bid=0.55, ask=0.57)
    go(sl, clock, W + 1, 260)
    lean = [o for o in store.orders("live") if o["raw"]["arm"] == "lean"]
    assert {o["grp"] for o in lean} == {BTC, "KXSOL15M"} and len(client.sent) == 2
    assert all(o["size"] * o["price"] == pytest.approx(0.25, abs=0.01) and o["raw"]["minute"] == 4 for o in lean)
    assert next(o for o in lean if o["grp"] == BTC)["side"] == "yes" and next(o for o in lean if o["grp"] != BTC)["side"] == "no"
    pid = store.open_position("live", "old", "yes", 10, 0.5, 4.3, W - 2000, BTC, {"arm": "lean", "window_close": W - 1000})
    store.update_position(pid, closed=W - 1000, pnl=-4.3)
    assert not sl._lean_room(0.25) and store.get_kv("lean_stopped:live") is None    # $4.30 lost and two bets out
    sl.check_own(W + 400)
    assert "lean" not in sl._own_check                                              # one fixed size, never cut or raised
    assert (sl.lean_usd, sl.lean_stop) == (0.25, 5.0)
    for i, bad in enumerate(({"lean_usd": 0.5}, {"lean_stop_usd": 10.0})):
        with pytest.raises(ValueError):
            make(tmp_path / str(i), **bad)
