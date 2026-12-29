"""The host of Mandel's Polymarket US 5/15-minute paper test: it feeds the
registered rules, writes down their answers, and can send no order."""
import ast
import asyncio
import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

from sportsbot.signals import updown_core as core
from sportsbot.signals import updown_paper as up

T0 = 1798182000                      # 2026-12-25T07:00:00Z, a quarter hour
ROOT = Path(__file__).resolve().parents[1]


class Clock:
    def __init__(self, t):
        self.t = float(t)

    def __call__(self):
        return self.t


class Now:
    """A pool that answers at once."""
    def submit(self, fn, *a):
        class F:
            def done(self):
                return True

            def result(self):
                return fn(*a)
        return F()


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


def book_msg(slug, bids, asks, traded="100", state="MARKET_STATE_OPEN", rid="x"):
    rows = lambda v: [{"px": {"value": str(p)}, "qty": str(q)} for p, q in v]      # noqa: E731
    return json.dumps({"requestId": rid, "marketData": {"marketSlug": slug, "bids": rows(bids), "offers": rows(asks),
                                                        "state": state, "stats": {"sharesTraded": traded}}})


def trade_msg(slug, t, px, qty, intent="ORDER_INTENT_SELL_LONG", rid="t"):
    return json.dumps({"requestId": rid, "trade": {"marketSlug": slug, "price": {"value": str(px)},
                       "quantity": {"value": str(qty)}, "tradeTime": iso(t), "taker": {"intent": intent}}})


class Venue:
    """The public gateway: an index path and settlements that follow from it."""
    def __init__(self, clock, index):
        self.clock, self.index, self.asked, self.refuse = clock, index, [], False

    def __call__(self, req):
        self.asked.append((self.clock(), req.method, req.url.path))
        assert req.method == "GET"
        if self.refuse:
            return httpx.Response(429, text="<html>")
        if req.url.path.endswith("/history"):
            to = int(req.url.params["to"])
            series = [{"asset": {"symbol": c}, "candles": [
                {"timestamp": to - 2, "close": "1", "tickCount": 60},
                {"timestamp": to - 1, "close": str(self.index(c, to)), "tickCount": 60},
                {"timestamp": to, "close": "2", "tickCount": 60}]} for c in core.COINS]
            return httpx.Response(200, json={"series": series})
        slug = req.url.path.rsplit("/", 1)[1]
        coin = next(c for c in core.COINS if f"-{c}-" in slug)
        m = 15 if "-15m-" in slug else 5
        a = int(datetime.strptime(slug.split("m-", 1)[1], "%Y-%m-%d-%H%Mz").replace(tzinfo=timezone.utc).timestamp())
        if self.clock() < a + 60 * m + 20:
            return httpx.Response(200, json={"market": {"slug": slug, "assetPriceTerms": {"settlementPrice": None}}})
        lo, hi = self.official(coin, a), self.official(coin, a + 60 * m)
        return httpx.Response(200, json={"market": {"slug": slug, "outcomePrices": '["1","0"]' if hi >= lo else '["0","1"]',
                              "assetPriceTerms": {"priceToBeat": {"value": str(lo)}, "settlementPrice": {"value": str(hi)}}}})

    def official(self, coin, t):
        return self.index(coin, t)


def make(tmp_path, index, start=T0 - 30, kalshi=None):
    clock = Clock(start)
    venue = Venue(clock, index)
    stream = up.Stream("k", "s", clock=clock)
    stream.s = up.Session(1, start)
    store = up.Store(str(tmp_path / "updown.sqlite"))
    gw = up.Gateway(httpx.Client(transport=httpx.MockTransport(venue)), clock)
    host = up.Host(store, stream, gw, clock, kalshi or (lambda c, t: {"up": (0.48, 900.0), "down": (0.47, 800.0)}), Now())
    return host, venue


def subscribe(host):
    s = host.stream.s
    for slug in host.stream._want:
        if slug not in s.asked:
            s.asked[slug] = s.subs[slug] = host.clock()


def drive(host, until, feed=lambda t: ()):
    """One tick a second, with whatever the venue sends in between."""
    while host.clock() < until:
        host.clock.t += 1.0
        for raw in feed(host.clock()):
            host.stream.on_message(raw)
        host.stream.s.alive_at = host.clock()
        host.step()
        subscribe(host)


down = lambda c, t: 1000 - (t - T0) / 300                      # noqa: E731  every window settles Down: always bid Up


def quotes(t, bid=0.49, ask=0.50, bq=10, aq=20):
    out = []
    for m in core.RULES:
        s = int(t) // (60 * m) * 60 * m
        out += [book_msg(core.slug(c, m, s), [(bid, bq)], [(ask, aq)], traded=str(int(t))) for c in core.COINS]
    return out


def test_a_run_is_bid_against_filled_behind_the_queue_marked_and_graded(tmp_path):
    host, venue = make(tmp_path, down)
    btc = core.slug("btc", 5, T0)

    def feed(t):
        out = quotes(t, *((0.49, 0.50) if t < T0 + 20 else (0.51, 0.52)))
        for slug in {core.slug(c, m, int(t) // (60 * m) * 60 * m) for c in core.COINS for m in core.RULES}:
            out.append(trade_msg(slug, t, 0.60, 1, "ORDER_INTENT_BUY_LONG"))                 # noise far away
        if t == T0 + 9:
            out.append(trade_msg(btc, t - 0.2, 0.49, 10))        # exactly the queue ahead of us: not ours yet
        if t == T0 + 12:
            out.append(trade_msg(btc, t - 0.2, 0.49, 1))         # and now it is
        return out

    drive(host, T0 + 200, feed)
    o = host.store.order(btc)
    assert (o["side"], o["price"], o["queue"], o["run"] >= 3, o["over_cap"]) == ("up", 0.49, 10.0, True, False)
    assert o["placed"] - T0 <= 2 and o["filled_at"] == pytest.approx(T0 + 11.8) and o["mid"] == pytest.approx(0.515)
    assert host.store.order(core.slug("eth", 5, T0))["state"] == "unfilled"
    drive(host, T0 + 900, feed)
    o = host.store.order(btc)
    assert o["state"] == "graded" and o["checked"] == "ok"
    assert o["graded"]["mark_c"] == pytest.approx(2.5) and o["graded"]["settled_c"] == pytest.approx(-49)   # it went Down
    st = up.status(host.store, host.clock(), since=T0 - 60)
    v = st["5_minutes"]["verdict"]
    assert (v["state"], v["fills"], v["needed"], v["lost_orders"], v["blank_side_orders"]) == ("collecting", 1, 600, 0, 0)
    late = up.status(host.store, host.clock(), since=T0 + 9e6)["5_minutes"]["verdict"]
    assert late["fills"] == late["orders"] == 0                  # orders from before the count started judge nothing
    assert st["index_vs_published"]["checked"] == st["index_vs_published"]["equal"] > 3
    text = str(st)
    for word in ("mark_c", "settled_c", "mean", "pnl"):          # the test is read once, never on the way
        assert word not in text
    assert {m for _, m, _ in venue.asked} == {"GET"}
    times = [t for t, _, _ in venue.asked]
    assert min(b - a for a, b in zip(times, times[1:])) >= 0.95


def test_a_shared_window_is_looked_up_on_kalshi_and_routed_once(tmp_path):
    seen = []
    host, _ = make(tmp_path, down, kalshi=lambda c, t: seen.append((c, t)) or {"up": (0.48, 900.0), "down": None})
    drive(host, T0 + 130, quotes)
    o = host.store.order(core.slug("sol", 15, T0))
    assert o["kalshi"] == [0.48, 900.0] and o["route"] == "kalshi" and o["cancel_at"] == T0 + 120
    assert sorted(seen) == [(c, T0 + 900) for c in ("btc", "eth", "sol")]         # once a coin, 15 minutes only

    def broken(c, t):
        raise httpx.ConnectError("down")
    host, _ = make(tmp_path / "b", down, kalshi=broken)
    drive(host, T0 + 10, quotes)
    o = host.store.order(core.slug("sol", 15, T0))
    assert "route" not in o and "ConnectError" in o["kalshi_error"]               # a failed look is not "no bid there"


def test_kalshi_book_is_read_in_our_terms():
    def answer(req):
        assert req.method == "GET" and req.url.path.endswith("/markets/KXBTC15M-26DEC250215-15/orderbook")
        return httpx.Response(200, json={"orderbook_fp": {"yes_dollars": [["0.4700", "5"], ["0.4800", "70"]], "no_dollars": []}})
    got = up.kalshi_bids("btc", T0 + 900, httpx.Client(transport=httpx.MockTransport(answer)))
    assert got == {"up": (0.48, 70.0), "down": None}


def test_no_run_no_order_and_every_skip_has_its_reason(tmp_path):
    zigzag = lambda c, t: 100 + (t // 300) % 2                                     # noqa: E731
    host, _ = make(tmp_path, zigzag)
    drive(host, T0 + 5, quotes)
    rows = {(r["coin"], r["minutes"]): (r["action"], r["why"], r["gap"]) for r in host.store.all("SELECT * FROM windows")}
    assert len(rows) == 6 and set(rows.values()) == {("skip", "no run", 0)}
    host, _ = make(tmp_path / "b", down)
    drive(host, T0 + 130)                                                        # a run, but no book ever comes
    why = {r["why"] for r in host.store.all("SELECT * FROM windows")}
    assert why == {"no usable book in time: no two-sided live book"} and not host.store.orders()


def test_a_429_ends_the_reads_until_the_next_five_minutes_and_nothing_is_guessed(tmp_path):
    host, venue = make(tmp_path, down)
    drive(host, T0 - 1, quotes)
    venue.refuse, n = True, len(venue.asked)
    drive(host, T0 + 299, quotes)
    assert len(venue.asked) == n + 1
    assert {r["why"] for r in host.store.all("SELECT * FROM windows")} == {"no result in time"}
    venue.refuse = False
    drive(host, T0 + 330, quotes)
    assert T0 in host.store.values("btc", T0 + 300)                              # the hole is filled afterwards
    assert host.store.order(core.slug("btc", 5, T0 + 300))["run"] >= 3


def test_a_wrong_run_is_dropped_and_counted(tmp_path):
    host, venue = make(tmp_path, down)
    venue.official = lambda c, t: 5000 if c == "btc" and t == T0 - 300 else down(c, t)
    hit = lambda t: quotes(t) + ([trade_msg(core.slug("btc", 5, T0), t, 0.48, 1)] if t == T0 + 9 else [])   # noqa: E731
    drive(host, T0 + 900, hit)
    o = host.store.order(core.slug("btc", 5, T0))
    assert o["state"] == "bad_run" and "graded" not in o
    st = up.status(host.store, host.clock())
    assert st["5_minutes"]["verdict"]["fills"] == 0 and st["5_minutes"]["run_check"]["bad_run"] >= 1
    assert st["index_vs_published"]["equal"] < st["index_vs_published"]["checked"]


@pytest.mark.parametrize("breakage, why", [
    ("drop", "connection dropped during the rest"), ("refused", "subscription refused"),
    ("late", "subscribed too late"), ("counter", "share counter rose but no trade arrived"),
    ("restart", "restarted during the rest")])
def test_an_incomplete_trade_record_is_no_tape_never_a_guess(tmp_path, breakage, why):
    host, _ = make(tmp_path, down)
    slug = core.slug("btc", 5, T0)
    drive(host, T0 + 5, quotes)
    assert host.store.order(slug)["state"] == "resting"
    s = host.stream.s
    # one real print through our price: with a hole in the record even that proves nothing
    if breakage != "counter":
        host.stream.on_message(trade_msg(slug, T0 + 6, 0.40, 5))
    if breakage == "drop":
        host.stream.s = up.Session(2, T0 + 6)
    elif breakage == "refused":
        s.rids["r9"] = ([slug], up.TRADE)
        host.stream.on_message(json.dumps({"requestId": "r9", "error": "no such market"}))
        host.stream.on_message(book_msg(slug, [(0.49, 5)], [(0.5, 5)]))          # its book answering changes nothing
    elif breakage == "late":
        s.subs[slug] = T0 - 2
    elif breakage == "restart":
        host = up.Host(host.store, host.stream, host.gw, host.clock, host.kalshi, Now())
    drive(host, T0 + 50, quotes)
    o = host.store.order(slug)
    assert (o["state"], o["why"]) == ("no_tape", why)


def test_a_trade_without_a_taker_side_counts_only_when_it_cannot_matter():
    o = {"side": "up", "price": 0.49, "queue": 5.0, "placed": T0, "cancel_at": T0 + 40}
    assert up.resolve(o, None, [(T0 + 3, 0.55, 99, None)])[0] == "unfilled"                        # not our price
    assert up.resolve(o, None, [(T0 + 3, 0.49, 99, None)]) == (
        "no_tape", None, "taker side missing on a trade that decides it")
    assert up.resolve(o, None, [(T0 + 3, 0.48, 1, "down"), (T0 + 9, 0.49, 9, None)]) == ("filled", T0 + 3, None)
    assert up.resolve(o, None, [(T0 + 3, 0.49, 9, None), (T0 + 9, 0.48, 1, "down")])[0] == "no_tape"   # when is unknown


@pytest.mark.parametrize("later, fills", [(True, (1, 1)), (False, (1, 0))])
def test_a_blank_side_trade_that_decides_keeps_both_answers_each_with_its_own_mark(tmp_path, later, fills):
    host, _ = make(tmp_path, down)
    btc = core.slug("btc", 5, T0)

    def feed(t):
        out = quotes(t, *((0.49, 0.50) if t < T0 + 75 else (0.53, 0.54)))
        for slug in {core.slug(c, m, int(t) // (60 * m) * 60 * m) for c in core.COINS for m in core.RULES}:
            out.append(trade_msg(slug, t, 0.60, 1, "ORDER_INTENT_BUY_LONG"))
        if t == T0 + 10:
            out.append(trade_msg(btc, t - 0.2, 0.48, 1, "ORDER_INTENT_UNDEFINED"))          # through our bid, by whom?
        if t == T0 + 30 and later:
            out.append(trade_msg(btc, t - 0.2, 0.48, 1))         # and this one is a seller for certain
        return out

    drive(host, T0 + 60, feed)
    assert host.store.order(btc)["state"] == "two_ways"
    drive(host, T0 + 900, feed)
    o = host.store.order(btc)
    assert o["state"] == "two_ways_graded" and o["checked"] == "ok"
    a, b = o["graded_ways"]["a"], o["graded_ways"]["b"]
    assert a["at"] == pytest.approx(T0 + 9.8) and a["mark_c"] == pytest.approx(0.5)
    assert (b is None) if not later else (b["at"] == pytest.approx(T0 + 29.8) and b["mark_c"] == pytest.approx(4.5))
    st = up.status(host.store, host.clock(), since=T0 - 60)
    v = st["5_minutes"]["verdict"]
    assert (v["fills_if_blank_trades_can_fill_us"], v["fills_if_they_cannot"]) == fills and v["fills"] == min(fills)
    assert v["blank_side_orders"] == 1 and v["lost_orders"] == 0
    assert "mark_c" not in str(st) and "settled_c" not in str(st)


def test_the_sizes_and_the_runs_move_are_kept_and_cannot_stop_an_order(tmp_path):
    host, _ = make(tmp_path, down)
    btc, eth = core.slug("btc", 5, T0), core.slug("eth", 5, T0)
    for k in range(400):
        host.store.put_value("full", T0 - k * 300, 1000.0 * 1.001 ** (k % 2), 60, T0)      # 0.1% each way, every time
    drive(host, T0 + 60, lambda t: quotes(t, bq=10 if t < T0 + 20 else 33))
    o = host.store.order(btc)
    rows = o["seen"]["touch_from_1_s_before"]
    assert rows[0][:2] in ([0, 0.49], [1, 0.49]) and rows[-1][0] >= 38
    assert rows[5] == [rows[5][0], 0.49, 10.0, 0.50, 20.0] and rows[-1][2] == 33.0
    assert host.store.order(eth)["seen"]["usual_5m_move"] is None and host.store.order(eth)["seen"]["run_move"] < 0
    long = {**o, "coin": "full", "run": 4}
    assert host.seen(long)["usual_5m_move"] == pytest.approx(0.0009995, rel=1e-3) and host.seen(long)["run_move"] == 0
    host.stream.sizes = None                                      # broken bookkeeping
    drive(host, T0 + 360, quotes)
    later = [x for x in host.store.orders() if x["start"] == T0 + 300]
    assert later and all(x["state"] != "resting" and "seen" not in x for x in later)
    assert "touch_from" not in str(up.status(host.store, host.clock()))


def test_the_counts_say_when_the_read_is_due_or_void_and_never_what_it_says():
    base = {"placed": 100.0, "over_cap": False}
    full = [{**base, "state": "graded", "graded": {"mark_c": 1}} for _ in range(300)]
    v = up.progress(full, 15, 0)
    assert v["state"] == "ready for the one read" and "mark" not in str(v)
    a_only = {**base, "state": "two_ways_graded", "ways": {}, "graded_ways": {"a": {"mark_c": 1}, "b": None}}
    v = up.progress(full[:299] + [a_only], 15, 0)
    assert v["state"] == "collecting" and v["fills"] == 299 and v["fills_if_blank_trades_can_fill_us"] == 300
    lost = [{**base, "state": "no_tape", "why": "connection down"} for _ in range(40)]
    assert up.progress(full + lost, 15, 0)["state"] == "void"
    old = [{**base, "state": "no_tape", "why": up.BLANK} for _ in range(40)]
    v = up.progress(full + old, 15, 0)
    assert v["state"] == "ready for the one read" and v["blank_side_left_out_books_not_kept"] == 40 and v["lost_orders"] == 0
    assert up.progress(full + [a_only] * 170, 15, 0)["state"] == "void"
    assert up.progress(full + [{**lost[0], "placed": -1.0}] * 90, 15, 0)["lost_orders"] == 0


def test_a_restart_leaves_a_two_way_order_without_a_mark_never_a_guess(tmp_path):
    host, _ = make(tmp_path, down)
    o = {"slug": "s", "coin": "btc", "minutes": 5, "start": T0, "ways": {"a": {"at": T0 + 5.0}, "b": {"at": None, "mid": None}}}
    host.store.put_order(o, "two_ways")
    up.Host(host.store, host.stream, host.gw, host.clock, host.kalshi, Now())
    assert host.store.order("s")["ways"]["a"] == {"at": T0 + 5.0, "mid": None}


def test_the_touch_is_the_first_level_whatever_its_size_and_a_closed_market_has_none():
    clock = Clock(T0 + 1)
    st = up.Stream("k", "s", clock=clock)
    st.s = up.Session(1, T0 - 60)
    st.s.asked["a"] = T0 - 60
    st.on_message(book_msg("a", [(0.48, 50), (0.49, 0.4)], [(0.51, 3), (0.50, 0.2)]))
    q = st.quote("a")
    assert (q["bid"], q["bid_qty"], q["ask"], q["ask_qty"], q["at"]) == (0.49, 0.4, 0.50, 0.2, T0 + 1)
    assert st.mid_at("a", T0 + 5) == ("wait", None)              # nothing heard since: not vouched for yet
    clock.t = T0 + 6
    st.on_message("{}")
    kind, mid = st.mid_at("a", T0 + 5)
    assert kind == "ok" and mid == pytest.approx(0.495)          # the book still stands
    assert st.mid_at("a", T0) == ("none", None)                  # it had not arrived yet
    st.on_message(book_msg("a", [(0.48, 50)], [(0.51, 3)], state="MARKET_STATE_PREOPEN"))
    assert st.quote("a") is None
    clock.t = T0 + 100
    assert st.quote("a") is None                                 # a silent connection has no quote


class Socket:
    """The venue's websocket: refuses the first request for trades, then serves it."""
    def __init__(self, clock):
        self.clock, self.sent, self.out, self.refused = clock, [], [], False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def send(self, raw):
        m = json.loads(raw)
        assert set(m) == {"subscribe"}                           # the only thing this process ever sends
        q = m["subscribe"]
        self.sent.append(q)
        if q["subscriptionType"].endswith("MARKET_DATA"):
            self.out += [book_msg(x, [(0.49, 5)], [(0.5, 5)], rid=q["requestId"]) for x in q["marketSlugs"]]
        elif not self.refused:
            self.refused = True
            self.out.append(json.dumps({"requestId": q["requestId"], "error": "try later"}))
        else:
            self.out += [trade_msg(x, self.clock(), 0.49, 1, rid=q["requestId"]) for x in q["marketSlugs"]]

    async def recv(self):
        self.clock.t += 1.0
        if self.out:
            return self.out.pop(0)
        await asyncio.sleep(10)


def test_the_connection_subscribes_books_and_trades_and_asks_again_for_what_was_refused():
    clock = Clock(T0)
    sock = Socket(clock)
    st = up.Stream("k", "s", connect=lambda url, headers: sock, clock=clock, poll_s=0.001)
    import sportsbot.exchanges.polymarket_us as pm
    real, pm.sign_headers = pm.sign_headers, lambda *a, **k: {}
    st.watch(["a", "b"])

    async def go():
        t = asyncio.ensure_future(st.session(1))
        for _ in range(400):
            await asyncio.sleep(0.002)
            if st.s and st.s.prints.get("b"):
                break
        st.stop()
        await asyncio.wait_for(t, 2)
    try:
        asyncio.run(go())
    finally:
        pm.sign_headers = real
    kinds = [(q["marketSlugs"], q["subscriptionType"].split("TYPE_")[1]) for q in sock.sent]
    assert kinds == [(["a", "b"], "MARKET_DATA"), (["a", "b"], "TRADE"), (["a", "b"], "TRADE")]
    assert len({q["requestId"] for q in sock.sent}) == 3
    assert st.s.subs["b"] >= T0 + up.RESUB_S and not st.s.failed            # coverage counts from the one that worked
    assert st.stats["markets_asked_again"] == 2 and st.quote("a")["bid"] == 0.49


class Limited:
    """The venue as seen on 2026-12-26: a connection's eleventh subscription is refused, no market has a book before
    its window opens, and a market asked for twice is "already subscribed". `dead`: no market answers."""
    def __init__(self, stream, dead=False):
        self.stream, self.n, self.refused, self.dead, self.has, self.rid = stream, 0, 0, dead, set(), {}

    def open(self, slugs):
        for x in slugs:
            if (x, "SUBSCRIPTION_TYPE_MARKET_DATA") in self.has:
                self.stream.on_message(book_msg(x, [(0.49, 5)], [(0.5, 5)], rid=self.rid[x]))

    async def send(self, raw):
        q = json.loads(raw)["subscribe"]
        self.n += 1
        if self.n > 10:
            self.refused += 1
            return self.stream.on_message(json.dumps({"requestId": q["requestId"], "error": "max subscriptions per connection reached"}))
        if self.dead:
            return
        both = [x for x in q["marketSlugs"] if (x, q["subscriptionType"]) in self.has]
        if both:
            return self.stream.on_message(json.dumps({"requestId": q["requestId"], "error": f"slug already subscribed: {both[0]}"}))
        for x in q["marketSlugs"]:
            self.has.add((x, q["subscriptionType"]))
            self.rid.setdefault(x, q["requestId"])


@pytest.mark.parametrize("dead", [False, True])
def test_six_hours_never_ask_for_more_than_a_connection_may_have(tmp_path, dead):
    """Every market is covered well before its window opens, and even when none answers the limit is never passed."""
    host, _ = make(tmp_path, down)
    st, ws, n, back = host.stream, Limited(host.stream, dead), 1, 0
    restarts, seen = [], 0
    for t in range(T0, T0 + 6 * 3600):
        host.clock.t = t
        st._restart = False
        host.watch(t)
        if st._restart and st.s:
            restarts.append(t)
            st.s, back = None, t + 3                             # a new connection takes a few seconds
        if st.s is None and t >= back:
            n += 1
            st.s, ws = up.Session(n, t), Limited(st, dead)
        if st.s is None:
            assert not st._want
            continue
        asyncio.run(st._subscribe(ws, st.s))
        assert ws.refused == 0 and st.used() <= up.MAX_SUBS
        if t % 300 == 0 and t > T0 and not dead:
            ws.open([core.slug(c, m, t) for m in core.RULES for c in core.COINS if t % (60 * m) == 0])
            for m in core.RULES:
                if t % (60 * m) == 0:
                    for c in core.COINS:
                        x = core.slug(c, m, t)
                        assert st.s.books[x] and st.s.subs[x] <= t - 40 and not st.s.failed
                        st.s.alive_at = t + 121
                        assert st.record(x, t + 1, t + 120) == (None, [])          # a complete record, not "refused"
                        seen += 1
    assert len(restarts) > 30 and st.stats["errors"] == st.stats["already_subscribed"]
    assert dead or seen == 71 * 3 + 23 * 3
    assert not dead or st.stats["not_asked_at_the_limit"] == 0


def test_a_dropped_connection_forgets_everything_and_comes_back():
    clock, n = Clock(T0), []
    st = up.Stream("k", "s", clock=clock)

    async def session(k):
        n.append(k)
        st.s = up.Session(k, clock())
        if k == 3:
            st.stop()
            return
        raise ConnectionError("gone")

    async def sleep(_):
        assert st.s is None
    st.session, st.sleep = session, sleep
    asyncio.run(st.run())
    assert n == [1, 2, 3] and st.stats["drops"] == 2 and "gone" in st.last_error


def test_finished_markets_are_shed_only_between_windows(tmp_path):
    host, _ = make(tmp_path, down)
    asked = []
    host.stream.restart = lambda: asked.append(host.clock())
    host.stream.s.started = T0 - 4 * 3600
    for t in range(T0, T0 + 900, 5):
        host.watch(t)
        host.clock.t = t
        if asked and asked[-1] == t - 5:                         # never while an order, a mark or an open is near
            assert all(not (s - up.LEAD_S <= t - 5 < s + r["cancel"] + core.MARK_S)
                       for m, r in core.RULES.items() for s in range(T0 - 900, T0 + 1800, 60 * m))
    assert asked


def test_nothing_in_the_host_can_place_an_order():
    src = (ROOT / "sportsbot" / "signals" / "updown_paper.py").read_text()
    tree = ast.parse(src)
    calls = {n.func.attr for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
    assert not calls & {"post", "put", "delete", "patch", "request", "place_order", "create_order", "cancel_order"}
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
    assert not names & {"PolymarketUSClient", "KalshiClient", "KalshiCryptoVenue"}
    unit = (ROOT / "deploy" / "sportsbot-updown.service").read_text()
    assert "updown-paper" in unit and "SPORTSBOT_LIVE" not in unit


def test_without_a_key_it_exits_cleanly_and_leaves_no_file(tmp_path, monkeypatch):
    from typer.testing import CliRunner

    from sportsbot import cli
    monkeypatch.setattr(cli, "load_dotenv", lambda *a, **k: None)
    monkeypatch.delenv("POLYMARKET_US_KEY_ID", raising=False)
    monkeypatch.delenv("POLYMARKET_US_SECRET_KEY", raising=False)
    db = tmp_path / "x.sqlite"
    for args in (["updown-paper", "--db", str(db)], ["updown-paper", "--status", "--db", str(db)]):
        r = CliRunner().invoke(cli.app, args)
        assert r.exit_code == 0 and not db.exists()


def test_the_deploy_starts_this_test_and_no_live_unit():
    for name in ("update_sportsbot.sh", "update.sh"):
        sh = (ROOT / "deploy" / name).read_text()
        assert "sportsbot-updown" in sh
        started = [ln for ln in sh.splitlines() if ln.strip().startswith("systemctl ") and ("restart" in ln or "enable" in ln)]
        assert not any("sleeve" in ln or "sportsbot-maker" in ln or ln.strip().endswith(" sportsbot") for ln in started)
    assert "updown-paper --status" in (ROOT / "deploy" / "export_reports.sh").read_text()


def test_already_subscribed_is_a_refusal_for_a_market_that_was_never_accepted():
    clock, sent = Clock(T0), []
    st = up.Stream("k", "s", clock=clock)
    st.s = up.Session(1, T0)

    class Ws:
        async def send(self, raw):
            sent.append(json.loads(raw)["subscribe"])
    st.watch(["a"])
    asyncio.run(st._subscribe(Ws(), st.s))
    st.on_message(json.dumps({"requestId": sent[1]["requestId"], "error": "slug already subscribed: a"}))
    assert ("a", up.TRADE) in st.s.failed and st.record("a", T0 + 9, T0 + 10)[0] == "subscription refused"
    clock.t += up.RESUB_S
    asyncio.run(st._subscribe(Ws(), st.s))                             # both again: the book's first request stood
    st.on_message(json.dumps({"requestId": sent[2]["requestId"], "error": "slug already subscribed: a"}))
    assert not st.s.failed and ("a", up.BOOK) in st.s.sure and len(sent) == 4
    clock.t += 1000
    asyncio.run(st._subscribe(Ws(), st.s))
    assert [q["subscriptionType"] for q in sent[4:]] == ["SUBSCRIPTION_TYPE_TRADE"]      # the book is not asked for a third time


def test_a_five_minute_order_keeps_the_fifteen_minute_run_it_was_placed_in(tmp_path):
    host, _ = make(tmp_path, down)
    drive(host, T0 + 5, quotes)
    five = [o for o in host.store.orders() if o["minutes"] == 5]
    assert five and all(o["way_15m"] == "down" and o["run_15m"] >= 3 and o["side"] == "up" for o in five)
    assert not any("run_15m" in o for o in host.store.orders() if o["minutes"] == 15)
    assert up.status(host.store, T0 + 5)["5_minute_streak_inside_a_15_minute_streak"]["orders"] == 0      # before the registered start
