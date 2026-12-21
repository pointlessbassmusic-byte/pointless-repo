"""A restart of the continuously running sim must lose no maker evidence:
SIGTERM cancels resting orders with their shadow; startup sweeps orphans."""

import time

import pytest
from datetime import datetime, timedelta, timezone

from sportsbot.bot.executor import Executor
from sportsbot.bot.maker_report import format_maker_report, maker_report
from sportsbot.bot.touch import TouchConfig, evaluate_touch
from sportsbot.core.types import (BookLevel, Exchange, MarketInfo, MarketQuote, Order, OrderStatus,
                                  Side, Sport)
from sportsbot.data.store import Store
from sportsbot.exchanges.base import ExchangeClient
from sportsbot.exchanges.paper import PaperExchange

EMPTY = {"total": 0.0, "by_sport": {}, "by_market": {}, "open_positions": 0}


class _Tape(ExchangeClient):
    """Public-tape source: one seller hits the bid 0.5 s after any order rests."""
    exchange = Exchange.POLYMARKET

    def list_sports_markets(self, s):
        return []

    def get_quote(self, m):
        raise RuntimeError

    def place_order(self, order):
        return order

    def cancel_order(self, order_id):
        return True

    def get_open_orders(self):
        return []

    def get_positions(self):
        return []

    def get_balance(self):
        return 0.0

    def get_resolution(self, market_id):
        return None

    def recent_trades(self, market, since):
        from sportsbot.core.types import TapePrint
        return [TapePrint(ts=since + timedelta(milliseconds=1), price_yes=0.44, size=3.0, taker_side="sell")]


def _market(**kw):
    d = dict(exchange=Exchange.POLYMARKET, market_id="m1", yes_token_id="t1", no_token_id="t2",
             slug="nyy-bos", sport=Sport.BASEBALL, home="New York Yankees", away="Boston Red Sox",
             start_time=datetime.now(timezone.utc) + timedelta(hours=3))
    d.update(kw)
    return MarketInfo(**d)


def _quote(mid="m1"):
    return MarketQuote(market_id=mid, bid=0.44, ask=0.47,
                       bids=[BookLevel(price=0.44, size=200.0)], asks=[BookLevel(price=0.47, size=200.0)])


def _rest_one(ex, market=None):
    market = market or _market()
    intent, why = evaluate_touch(market, _quote(market.market_id), TouchConfig(enabled=True, sports=("baseball",)),
                                 EMPTY, set(), lambda p, market_id="": 0.0, sport_budget=20.0, style="maker")
    assert intent is not None, why
    order = ex.submit(intent, quote=_quote(market.market_id))
    assert order.status == OrderStatus.OPEN
    return order


def test_cancel_all_resting_ignores_the_ttl_and_records_the_reason(tmp_path):
    store = Store(str(tmp_path / "t.sqlite"))
    ex = Executor(PaperExchange(data_client=_Tape(), starting_balance=100.0), store, mode="paper",
                  order_ttl_seconds=120.0)
    o1 = _rest_one(ex)
    o2 = _rest_one(ex, _market(market_id="m2", slug="lad-sd"))
    assert ex.resting_sides("m1") == {Side.YES} and ex.resting_sides("m2") == {Side.YES}
    assert ex.expire_stale_orders() == 0                      # fresh: the TTL has not passed
    time.sleep(0.05)                                          # let the tape print fall inside the rest window
    assert ex.cancel_all_resting("shutdown") == 2
    assert ex.resting_sides("m1") == set() and ex._open == {}
    rows = {o["client_id"]: o for o in store.all_orders()}
    for o in (o1, o2):
        r = rows[o.client_id]
        assert r["status"] == "canceled" and r["raw"]["canceled_reason"] == "shutdown"
        assert r["raw"]["tape_through"] == round(min(o.size, 3.0), 6)   # the shadow: min(order size, printed)


def test_sweep_orphans_closes_paper_rows_left_resting_by_a_dead_process(tmp_path):
    store = Store(str(tmp_path / "t.sqlite"))
    store.record_order(client_id="dead1", order_id="dead1", market_id="m1", side="yes", price=0.44,
                       size=2.0, filled=0.0, status="open", raw={"arm": "baseball/touch/maker"})
    store.record_order(client_id="dead2", order_id="dead2", market_id="m2", side="no", price=0.53,
                       size=2.0, filled=0.0, status="pending", raw={"arm": "baseball/touch/maker"})
    store.record_order(client_id="done", order_id="done", market_id="m3", side="yes", price=0.5,
                       size=2.0, filled=2.0, status="filled", raw={"arm": "baseball/touch/maker"})
    ex = Executor(PaperExchange(starting_balance=100.0), store, mode="paper")
    assert ex.sweep_orphans() == 2
    rows = {o["client_id"]: o for o in store.all_orders()}
    for cid in ("dead1", "dead2"):
        assert rows[cid]["status"] == "canceled" and rows[cid]["raw"]["orphaned"] is True
        assert rows[cid]["raw"]["arm"] == "baseball/touch/maker"      # existing raw kept
        assert rows[cid]["raw"]["canceled_reason"] == "orphaned_on_restart"
    assert rows["done"]["status"] == "filled" and "orphaned" not in rows["done"]["raw"]
    assert ex.sweep_orphans() == 0                                     # idempotent
    rep = maker_report(store, signal="touch")
    assert rep["orphaned"] == 2 and rep["by_status"]["canceled"] == 2
    assert "orphaned by a restart" in format_maker_report(rep)


def test_sweep_orphans_live_cancels_ours_on_the_venue_and_leaves_unknown_orders(tmp_path):
    store = Store(str(tmp_path / "t.sqlite"))
    store.record_order(client_id="c-ours", order_id="v-ours", market_id="m1", side="yes", price=0.44,
                       size=2.0, filled=0.0, status="open", raw={"arm": "baseball/touch/maker"})
    canceled = []

    class Venue(_Tape):
        exchange = Exchange.KALSHI

        def cancel_order(self, order_id):
            canceled.append(order_id)
            return True

        def get_open_orders(self):
            return [Order(order_id="v-ours", client_id="c-ours", market_id="m1", side=Side.YES,
                          price=0.44, size=2.0, status=OrderStatus.OPEN),
                    Order(order_id="v-manual", client_id="c-manual", market_id="m9", side=Side.NO,
                          price=0.30, size=5.0, status=OrderStatus.OPEN)]

    ex = Executor(Venue(), store, mode="live")
    assert ex.sweep_orphans() == 1
    assert canceled == ["v-ours"]                                      # the manual order is left alone
    row = {o["client_id"]: o for o in store.all_orders()}["c-ours"]
    assert row["status"] == "canceled" and row["raw"]["orphaned"] is True


def test_run_forever_stops_on_request_and_cancels_resting_orders(tmp_path, monkeypatch):
    from sportsbot.bot.runner import Runner

    r = Runner.__new__(Runner)
    r.cfg = {"scan": {"interval_seconds": 60}}
    r.mode = "paper"
    r.store = Store(str(tmp_path / "t.sqlite"))
    r.exchange = PaperExchange(starting_balance=100.0)
    r.executor = Executor(r.exchange, r.store, mode="paper", order_ttl_seconds=120.0)
    order = _rest_one(r.executor)
    cycles = []

    def fake_cycle():
        cycles.append(1)
        r.request_stop()           # what SIGTERM does
        return {"markets": 0}

    monkeypatch.setattr(r, "cycle", fake_cycle)
    r.run_forever()
    assert cycles == [1]
    row = {o["client_id"]: o for o in r.store.all_orders()}[order.client_id]
    assert row["status"] == "canceled" and row["raw"]["canceled_reason"] == "shutdown"
    assert r.executor._open == {}


def test_drain_waits_for_the_newest_order_and_leaves_nothing_open(tmp_path, monkeypatch):
    """A touch-all cycle posts for minutes: the drain must wait for the newest
    order's TTL and leave no order `open` (2026-10-13: 20 of 30 were left)."""
    from sportsbot.bot.runner import Runner

    r = Runner.__new__(Runner)
    r.mode = "paper"
    r.store = Store(str(tmp_path / "t.sqlite"))
    r.exchange = PaperExchange(data_client=_Tape(), starting_balance=100.0)
    r.executor = Executor(r.exchange, r.store, mode="paper", order_ttl_seconds=0.3)
    old = _rest_one(r.executor)
    # backdate the first order past its TTL, as if posted at the cycle's start
    tr = next(iter(r.executor._open.values()))
    tr.placed_at = tr.placed_at - timedelta(seconds=10)
    young = _rest_one(r.executor, _market(market_id="m2", slug="lad-sd"))
    monkeypatch.setattr(r, "_alert_new_fills", lambda before: 0)
    out = r.drain_resting(poll_seconds=0.05)
    assert out["still_resting"] == 0 and r.executor._open == {}
    rows = {o["client_id"]: o for o in r.store.all_orders()}
    for o in (old, young):
        assert rows[o.client_id]["status"] in ("canceled", "filled")
        assert rows[o.client_id]["status"] != "open"
    # the young one was not cut short: it rested its own TTL before expiry
    assert rows[young.client_id]["raw"].get("canceled_reason") != "drain_end"


def test_drain_with_a_short_max_wait_cancels_the_rest_with_shadow(tmp_path, monkeypatch):
    from sportsbot.bot.runner import Runner

    r = Runner.__new__(Runner)
    r.mode = "paper"
    r.store = Store(str(tmp_path / "t.sqlite"))
    class Quiet(_Tape):            # nothing prints: the order cannot fill
        def recent_trades(self, market, since):
            return []

    r.exchange = PaperExchange(data_client=Quiet(), starting_balance=100.0)
    r.executor = Executor(r.exchange, r.store, mode="paper", order_ttl_seconds=120.0)
    o = _rest_one(r.executor)
    monkeypatch.setattr(r, "_alert_new_fills", lambda before: 0)
    out = r.drain_resting(poll_seconds=0.01, max_wait=0.02)
    assert out["still_resting"] == 0
    row = {x["client_id"]: x for x in r.store.all_orders()}[o.client_id]
    assert row["status"] == "canceled" and row["raw"]["canceled_reason"] == "drain_end"


class _LiveVenue(ExchangeClient):
    """A live venue whose resting book and fill counts the test drives."""
    exchange = Exchange.KALSHI

    def __init__(self):
        self.resting, self.filled, self.cancels = {}, {}, []

    def list_sports_markets(self, s):
        return []

    def get_quote(self, m):
        raise RuntimeError

    def place_order(self, order):
        order.order_id = f"v-{len(self.filled) + 1}"
        order.status = OrderStatus.OPEN
        self.resting[order.order_id], self.filled[order.order_id] = order, 0.0
        return order

    def cancel_order(self, order_id):
        self.cancels.append(order_id)
        return self.resting.pop(order_id, None) is not None

    def get_open_orders(self):
        return [o.model_copy(update={"filled": self.filled[i]}) for i, o in self.resting.items()]

    def get_order(self, order_id):
        return Order(order_id=order_id, filled=self.filled[order_id], status=OrderStatus.CANCELED)

    def get_positions(self):
        return []

    def get_balance(self):
        return 100.0

    def get_resolution(self, market_id):
        return None


def _bets(store):
    return tuple(store.conn.execute("SELECT COUNT(*), COALESCE(SUM(size), 0) FROM bets").fetchone())


def test_a_fill_landing_between_reconcile_and_cancel_is_booked(tmp_path):
    """Audit 2026-12-10: the venue filled the order after the cycle's
    reconcile read and before the TTL cancel; the executor marked it
    canceled and dropped it, so the fill was never booked."""
    venue, store = _LiveVenue(), Store(str(tmp_path / "t.sqlite"))
    ex = Executor(venue, store, mode="live", order_ttl_seconds=0.0)
    order = _rest_one(ex)
    ex.reconcile_open_orders()                       # nothing filled yet
    venue.filled[order.order_id] = 2.0               # ...then a taker hits it
    assert ex.expire_stale_orders() == 1             # the cancel succeeds
    assert ex.expire_stale_orders() == 0             # and is never sent twice
    assert venue.cancels == [order.order_id]
    assert _bets(store)[0] == 0                      # not booked yet: the venue read lags a cancel
    ex.reconcile_open_orders()                       # next cycle: the order left the book
    assert _bets(store) == (1, 2.0)
    assert ex._open == {}
    row = {o["client_id"]: o for o in store.all_orders()}[order.client_id]
    assert row["status"] in ("canceled", "filled") and row["filled"] == 2.0


def test_every_live_venue_client_can_read_a_fill_back():
    """The executor books a fill that left the book through get_order;
    a live client without it records every such fill as an expiry."""
    from sportsbot.exchanges.kalshi import KalshiClient
    from sportsbot.exchanges.polymarket_us import PolymarketUSClient
    for cls in (KalshiClient, PolymarketUSClient):
        assert callable(getattr(cls, "get_order", None)), cls.__name__


def test_a_polymarket_us_order_that_filled_and_left_the_book_is_booked(tmp_path, monkeypatch):
    """Live 2026-12-21: orders filled on Polymarket US, left the book, and
    the executor (no get_order on the client) recorded them as canceled
    with nothing filled — $6.32 on the venue, $0 in the bot's book."""
    import base64

    import httpx

    from sportsbot.exchanges.polymarket_us import PolymarketUSClient

    class _Http:
        def __init__(self):
            self.state = {"orders": []}

        def get(self, url, params=None, headers=None):
            req = httpx.Request("GET", url)
            if "/v1/orders/open" in url:
                return httpx.Response(200, json=self.state, request=req)
            if "/v1/order/ord-1" in url:
                return httpx.Response(200, request=req, json={"order": {
                    "id": "ord-1", "marketSlug": "m1", "intent": "ORDER_INTENT_BUY_LONG",
                    "price": {"value": "0.4400"}, "quantity": 2.27, "cumQuantity": 2.27,
                    "state": "ORDER_STATE_FILLED"}})
            return httpx.Response(404, json={}, request=req)

        def post(self, url, json=None, headers=None):
            return httpx.Response(200, json={"id": "ord-1", "executions": []},
                                  request=httpx.Request("POST", url))

    monkeypatch.delenv("SPORTSBOT_US_TAPE_DB", raising=False)
    client = PolymarketUSClient(key_id="k", secret_key=base64.b64encode(bytes(range(32))).decode(),
                                http=_Http(), tape=None)
    store = Store(str(tmp_path / "t.sqlite"))
    ex = Executor(client, store, mode="live", order_ttl_seconds=600.0)
    order = _rest_one(ex, _market(exchange=Exchange.POLYMARKET_US))
    assert order.order_id == "ord-1"
    ex.reconcile_open_orders()                       # not in /orders/open: it left the book, filled
    assert _bets(store)[0] == 1 and _bets(store)[1] == order.size
    row = {o["client_id"]: o for o in store.all_orders()}[order.client_id]
    assert row["status"] == "filled" and row["filled"] == order.size


def test_recover_fills_books_what_the_venue_filled_once_and_lists_without_apply(tmp_path):
    venue, store = _LiveVenue(), Store(str(tmp_path / "t.sqlite"))
    store.record_order(client_id="c1", order_id="v-1", market_id="m1", side="no", price=0.42,
                       size=2.38, filled=0.0, status="canceled",
                       raw={"arm": "hockey/touch/maker",
                            "intent": {"sport": "hockey", "prob": 0.42, "edge": 0.005}})
    store.record_order(client_id="c2", order_id="v-2", market_id="m2", side="yes", price=0.35,
                       size=2.86, filled=0.0, status="canceled", raw={})
    venue.filled.update({"v-1": 2.38, "v-2": 0.0})
    ex = Executor(venue, store, mode="live")
    listed = ex.recover_fills("2026-01-01")
    assert [f["order_id"] for f in listed] == ["v-1"] and _bets(store)[0] == 0   # a dry run writes nothing
    booked = ex.recover_fills("2026-01-01", apply=True)
    assert booked[0]["increment"] == pytest.approx(2.38) and _bets(store) == (1, 2.38)
    bet = store.conn.execute("SELECT sport, side, entry_price, mode, arm FROM bets").fetchone()
    assert tuple(bet) == ("hockey", "no", 0.42, "live", "hockey/touch/maker")
    assert ex.recover_fills("2026-01-01", apply=True) == []                       # never twice
    assert ex.recover_fills("2099-01-01") == []                                   # `since` bounds it
    assert venue.cancels == []                                                    # reads only


def test_shutdown_cancel_books_the_fill_and_restore_never_cancels_again(tmp_path):
    venue, store = _LiveVenue(), Store(str(tmp_path / "t.sqlite"))
    ex = Executor(venue, store, mode="live", order_ttl_seconds=600.0)
    order = _rest_one(ex)
    venue.filled[order.order_id] = 1.0
    assert ex.cancel_all_resting("shutdown") == 1
    assert _bets(store) == (1, 1.0)                  # the best-effort read booked it now
    venue.filled[order.order_id] = 1.5               # the venue's read settles later, higher
    ex2 = Executor(venue, store, mode="live", order_ttl_seconds=600.0)
    assert ex2.restore_open_orders() == 1
    assert _bets(store) == (2, 1.5)                  # only the increment is booked
    assert venue.cancels == [order.order_id]         # no second cancel of a cancelled order
    row = {o["client_id"]: o for o in store.all_orders()}[order.client_id]
    assert row["status"] == "canceled" and row["filled"] == 1.5
