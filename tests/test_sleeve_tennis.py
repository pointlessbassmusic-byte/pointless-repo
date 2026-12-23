"""Polymarket US tennis micro book (SDT-017): the live port must make the
paper book's decisions, tick for tick, and its orders must stay inside the
guards."""
import os
import random
from datetime import datetime, timezone

import pytest

from sportsbot.core.types import Order, OrderStatus
from sportsbot.sleeves.base import Guard, SleeveStore
from sportsbot.sleeves.tennis import (COOLDOWN, EDGE, TennisSleeve, fair, fee, parse_score, report, solve_d)

T0 = 1_797_900_000
SLUG = "aec-itfwo-aaa-bbb-2026-12-22"
NAMES = ["0", "15", "30", "40"]


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------ a synthetic match
def play(seed: int, d_true: float = 0.04):
    """Point-by-point score strings in the venue's format, with the current
    server, for one best-of-three match."""
    rng = random.Random(seed)
    sets, ga, gb, pa, pb = [], 0, 0, 0, 0
    first_srv = srv = rng.random() < 0.5
    out = []

    def text():
        tb = ga == 6 and gb == 6
        if tb:
            pts = f"{pa}-{pb}"
        elif pa >= 3 and pb >= 3:
            pts = "40-40" if pa == pb else ("A-40" if pa > pb else "40-A")
        else:
            pts = f"{NAMES[pa]}-{NAMES[pb]}"
        return ", ".join([f"{a}-{b}" for a, b in sets] + [f"{ga}-{gb}:{pts}"])

    while True:
        tb = ga == 6 and gb == 6
        cur = srv
        if tb:
            n = pa + pb
            cur = first_srv if ((n + 1) // 2) % 2 == 0 else not first_srv
        out.append((text(), cur))
        p_srv = 0.60 + (d_true if cur else -d_true)
        a_wins = (rng.random() < p_srv) == cur
        pa, pb = pa + a_wins, pb + (not a_wins)
        need = 7 if tb else 4
        if max(pa, pb) >= need and abs(pa - pb) >= 2:
            ga, gb = ga + (pa > pb), gb + (pb > pa)
            pa = pb = 0
            if tb:
                srv = not first_srv
            else:
                srv = not srv
            first_srv = srv
            if (max(ga, gb) >= 6 and abs(ga - gb) >= 2) or max(ga, gb) == 7:
                sets.append((ga, gb))
                ga = gb = 0
                if max(sum(a > b for a, b in sets), sum(b > a for a, b in sets)) == 2:
                    return out


def stream(seed: int):
    """Tick rows as the recorder wrote them, from a match with a noisy book."""
    rng = random.Random(seed * 7 + 1)
    rows, anchor, t = [], None, T0
    for score, srv_a in play(seed):
        t += 15
        st = parse_score(score)
        true = fair(0.04, st, srv_a)
        mid = min(0.97, max(0.03, true + rng.choice([0, 0, 0.02, -0.02, 0.07, -0.07, 0.1, -0.1])))
        half = rng.choice([0.005, 0.01, 0.015, 0.03])
        bid, ask = round(mid - half, 2), round(mid + half, 2)
        row = {"t": t, "lg": "itfwo", "slug": SLUG, "score": score, "srv_a": srv_a, "bid": bid, "ask": ask,
               "state_at": iso(t - rng.choice([5, 20, 200]))}
        ok_book = 0 < ask - bid <= 0.03 + 1e-9
        if anchor is None and ok_book and 0.10 <= (bid + ask) / 2 <= 0.90:
            anchor = {"d": solve_d(st, srv_a, (bid + ask) / 2), "done": st["done"]}
        if anchor:
            row.update(f=round(fair(anchor["d"], st, srv_a), 4), games_since=st["done"] - anchor["done"])
        rows.append(row)
    return rows


# --------------------------------------- the paper book, as micro_paper.py has it
def paper_book(rows):
    """harness/micro_paper.on_tick at a9559b1, with the ledger kept in memory."""
    S = {"pos": {}, "m": {}}
    ledger = []

    def close(slug, value, why, t):
        pos = S["pos"].pop(slug)
        ledger.append((t, why, pos["side"], pos["shares"], round(value, 6),
                       round(pos["shares"] * value - pos["cost"], 6)))
        S["m"].setdefault(slug, {})["exit_t"] = t

    for r in rows:
        slug, t = r["slug"], r["t"]
        M = S["m"].setdefault(slug, {})
        st = parse_score(str(r.get("score") or ""))
        if not st:
            continue
        if st["done"] < M.get("hi", 0):
            continue
        M["hi"] = st["done"]
        f, bid, ask = r.get("f"), r.get("bid"), r.get("ask")
        want = M.pop("want", None)
        if f is None or bid is None or ask is None or not (0 < ask - bid <= 0.03 + 1e-9):
            continue
        pos = S["pos"].get(slug)
        if pos:
            if pos["side"] == "long" and bid - fee(bid) >= f:
                close(slug, bid - fee(bid), "exit", t)
            elif pos["side"] == "short" and (1 - ask) - fee(ask) >= 1 - f:
                close(slug, (1 - ask) - fee(ask), "exit", t)
            continue
        mid = (bid + ask) / 2
        if r.get("games_since", 0) < 1 or not (0.08 <= mid <= 0.92):
            continue
        state_at = datetime.fromisoformat(r["state_at"].replace("Z", "+00:00")).timestamp()
        if t - state_at > 180 or t - M.get("exit_t", 0) < COOLDOWN:
            continue
        if st["sets_a"] == 1 and st["sets_b"] == 1:
            continue
        side = "long" if f - ask - fee(ask) >= EDGE else "short" if bid - f - fee(bid) >= EDGE else None
        if side is None:
            continue
        price = ask if side == "long" else 1 - bid
        if not want or want["side"] != side or price > want["price"] + 1e-9:
            M["want"] = {"side": side, "price": price}
            continue
        shares = max(1, int(0.50 // price))
        S["pos"][slug] = {"side": side, "shares": shares, "price": price, "cost": shares * (price + fee(price))}
        ledger.append((t, "enter", side, shares, round(price, 6), None))
    return ledger


# ------------------------------------------------------------------ fakes
class FakePMUS:
    def __init__(self):
        self.live, self.q, self.bought, self.settled, self.venue_positions = [], {}, [], {}, {}
        self.fill = 1.0
        self.fee_value = "0.0100"
        self.read_back = True          # False: the order cannot be read back (every live entry, 2026-12-22)
        self.executions = None         # the synchronous answer's executions, when a test sets them

    def matches(self, now):
        return list(self.live)

    def bbo(self, slug):
        self.reads = getattr(self, "reads", 0) + 1
        return {"src": "live", **(self.q2.pop(0) if getattr(self, "q2", None) else self.q.get(slug, {}))}

    def touch_size(self, slug, side):
        return getattr(self, "depth", 1000.0)

    def settlement(self, slug):
        return self.settled.get(slug)

    def buy(self, slug, side, price, shares, client_id):
        self.bought.append((slug, side, price, shares))
        if getattr(self, "lost", False):
            return Order(client_id=client_id, market_id=slug, size=shares, status=OrderStatus.REJECTED,
                         raw={"error": "timed out", "unknown": True})
        got = round(shares * self.fill, 6)
        self._last = got
        status = OrderStatus.FILLED if got >= shares else OrderStatus.PARTIAL if got > 0 else OrderStatus.CANCELED
        return Order(order_id=f"o{len(self.bought)}", client_id=client_id, market_id=slug, size=shares,
                     filled=got, status=status, raw={"response": {"executions": self.executions or
                                                  ([] if got else [{"type": "EXECUTION_TYPE_EXPIRED"}])}})

    def order(self, order_id):
        if not self.read_back:
            return None
        return Order(order_id=order_id, filled=self._last,
                     raw={"venue": {"avgPx": {"value": "0.3700"},
                                    "commissionNotionalTotalCollected": {"value": self.fee_value}}})

    def positions(self, market=None):
        if getattr(self, 'positions_down', False):
            raise RuntimeError('unread')
        if self.venue_positions or getattr(self, "own_view", False):
            return dict(self.venue_positions)
        net = {}                                                  # by default the venue holds what the book holds
        for p in self.store.positions("live", open_only=True):
            net[p["market"]] = net.get(p["market"], 0.0) + (p["size"] if p["side"] == "long" else -p["size"])
        return net


def make(tmp_path, live=False, **cfg):
    store = SleeveStore(str(tmp_path / "data" / "sleeve_tennis.sqlite"))
    conf = {"stake_usd": 0.5, "stop_usd": 20.0, **cfg}
    guard = Guard("tennis", store, "paper", conf["stop_usd"])
    if live:
        guard.armed, guard.mode = True, "live"
    v = FakePMUS()
    v.store = store
    return TennisSleeve(conf, store, v, guard), store, v


def row(t, bid, ask, f, score="6-4, 2-1:15-0", **kw):
    return {"t": t, "lg": "itfwo", "slug": SLUG, "score": score, "srv_a": True, "bid": bid, "ask": ask,
            "state_at": iso(t - 5), "f": f, "games_since": 3, "src": "live", **kw}


# ------------------------------------------------------------------ pure parts
def test_parse_score_reads_sets_games_points_and_tiebreaks():
    assert parse_score("3-6, 1-1:15-30") == {"sets_a": 0, "sets_b": 1, "games_a": 1, "games_b": 1, "pts_a": 1,
                                             "pts_b": 2, "done": 11}
    tb = parse_score("6-6:5-4")
    assert (tb["games_a"], tb["games_b"], tb["pts_a"], tb["pts_b"]) == (6, 6, 5, 4)
    assert parse_score("7-6(4), 0-0")["sets_a"] == 1 and parse_score("2-1:A-40")["pts_a"] == 4
    assert parse_score("garbage") is None and parse_score("") == {"sets_a": 0, "sets_b": 0, "games_a": 0,
                                                                  "games_b": 0, "pts_a": 0, "pts_b": 0, "done": 0}


def test_anchor_solves_the_serve_gap_that_reproduces_the_mid():
    st = parse_score("3-6, 1-1:15-30")
    d = solve_d(st, True, 0.30)
    assert fair(d, st, True) == pytest.approx(0.30, abs=1e-6) and -0.35 <= d <= 0.35


# ------------------------------------------------------------------ parity
@pytest.mark.parametrize("seed", [1, 2, 4, 6, 8, 9, 10])
def test_paper_mode_makes_exactly_the_registered_books_trades(tmp_path, seed):
    rows = stream(seed)
    want = paper_book(rows)
    s, store, v = make(tmp_path)
    for r in rows:
        v.q[SLUG] = {"bid": r["bid"], "ask": r["ask"]}
        s._one({"lg": "itfwo", "slug": SLUG, "score": r["score"], "srv_a": r["srv_a"],
                "state_at": r["state_at"]}, r["t"])
    got = []
    for kind in ("enter", "exit"):
        for e in store.logs(kind):
            d = e["data"]
            if kind == "enter":
                got.append((int(e["ts"]), "enter", d["side"], d["shares"], round(d["price"], 6), None))
            else:
                per_share = (d["pnl"] + [p for p in store.positions("paper") if p["closed"] == e["ts"]][0]["cost"]) / d["shares"]
                got.append((int(e["ts"]), "exit", d["side"], int(d["shares"]), round(per_share, 6), round(d["pnl"], 6)))
    got.sort()
    assert [g[:4] for g in got] == [w[:4] for w in sorted(want)]
    for g, w in zip(got, sorted(want)):
        assert g[4] == pytest.approx(w[4], abs=1e-5)
        if w[5] is not None:
            assert g[5] == pytest.approx(w[5], abs=1e-5)


def test_the_synthetic_streams_do_trade():
    n = sum(len(paper_book(stream(seed))) for seed in (1, 2, 4, 6, 8, 9, 10))
    assert n >= 15                                                # the parity test is not vacuous


# ------------------------------------------------------------------ rules
def test_signal_must_persist_one_tick_and_not_at_one_set_all(tmp_path):
    s, store, v = make(tmp_path)
    st = parse_score("6-4, 2-1:15-0")
    assert s._decide(row(T0, 0.40, 0.42, 0.55), st) is None       # first sighting only arms it
    assert s._decide(row(T0 + 15, 0.40, 0.42, 0.55), st) == ("enter", "long", 0.42)
    s.S["m"].clear()
    s._decide(row(T0, 0.40, 0.42, 0.55), st)
    assert s._decide(row(T0 + 15, 0.41, 0.43, 0.55), st) is None  # a worse price re-arms instead of entering
    s.S["m"].clear()
    even = parse_score("6-4, 4-6, 1-0:15-0")
    s._decide(row(T0, 0.40, 0.42, 0.55), even)
    assert s._decide(row(T0 + 15, 0.40, 0.42, 0.55), even) is None
    s.S["m"].clear()
    s._decide(row(T0, 0.60, 0.62, 0.45), st)
    assert s._decide(row(T0 + 15, 0.60, 0.62, 0.45), st) == ("enter", "short", 0.4)
    s.S["m"].clear()
    s._decide(row(T0, 0.40, 0.45, 0.60), st)                      # 5c wide: not a book to trade
    assert s._decide(row(T0 + 15, 0.40, 0.45, 0.60), st) is None


def test_stake_stays_inside_the_agreed_range(tmp_path):
    for bad in (0.1, 1.5, 5):
        with pytest.raises(ValueError):
            make(tmp_path, stake_usd=bad)


# ------------------------------------------------------------------ live orders
def test_live_entry_is_an_immediate_limit_at_the_signal_price(tmp_path):
    s, store, v = make(tmp_path, live=True)
    st = parse_score("6-4, 2-1:15-0")
    s.S["m"][SLUG] = {}
    s._enter(row(T0, 0.60, 0.63, 0.45), st, "short", 0.40, now=T0)
    assert v.bought == [(SLUG, "short", 0.40, 1)]                 # floor(0.50 / 0.40) = 1 share of the other side
    pos = store.positions("live", open_only=True)[0]
    assert pos["side"] == "short" and pos["size"] == 1 and pos["cost"] == pytest.approx(0.40 + 0.01)
    o = store.orders("live")[0]
    assert o["status"] == "filled" and o["fee"] == pytest.approx(0.01) and o["raw"]["fee_source"] == "venue"
    assert o["raw"]["signal"]["bid"] == 0.60 and o["raw"]["signal"]["f"] == 0.45 and "ms" in o["raw"]
    assert o["raw"]["tags"]["phase"] == "set2"


def test_live_entry_that_does_not_fill_leaves_no_position(tmp_path):
    s, store, v = make(tmp_path, live=True)
    v.fill = 0.0
    s.S["m"][SLUG] = {}
    s._enter(row(T0, 0.40, 0.42, 0.55), parse_score("6-4, 2-1:15-0"), "long", 0.42, now=T0)
    assert len(v.bought) == 1 and store.positions("live") == []
    assert store.orders("live")[0]["status"] == "missed" and len(store.logs("missed")) == 1


def test_exit_buys_the_opposite_side_at_the_registered_price(tmp_path):
    s, store, v = make(tmp_path, live=True)
    store.open_position("live", SLUG, "long", 2.0, 0.25, 0.52, T0, grp="itfwo", raw={"tags": {}})
    s._exit(row(T0 + 60, 0.40, 0.42, 0.38), 0.40, T0 + 60)
    assert v.bought == [(SLUG, "short", 0.60, 2.0)]               # selling the long at 0.40 = buying the other at 0.60
    done = store.positions("live")[0]
    assert done["closed"] and done["pnl"] == pytest.approx(2 * 0.40 - 0.01 - 0.52)
    assert s.S["m"][SLUG]["exit_t"] == T0 + 60                    # the 120 s cooldown starts


def test_partial_exit_keeps_the_rest_open(tmp_path):
    s, store, v = make(tmp_path, live=True)
    store.open_position("live", SLUG, "short", 2.0, 0.30, 0.62, T0, grp="itfwo", raw={"tags": {}})
    v.fill = 0.5
    s._exit(row(T0 + 60, 0.50, 0.52, 0.60), 0.48, T0 + 60)        # other side sells at 1 - ask
    assert v.bought == [(SLUG, "long", 0.52, 2.0)]
    open_, closed = store.positions("live", open_only=True), [p for p in store.positions("live") if p["closed"]]
    assert len(open_) == 1 and open_[0]["size"] == 1.0 and open_[0]["cost"] == pytest.approx(0.31)
    assert len(closed) == 1 and closed[0]["pnl"] == pytest.approx(1 * 0.48 - 0.01 - 0.31)


def test_a_halt_blocks_entries_but_never_exits(tmp_path):
    s, store, v = make(tmp_path, live=True)
    open(os.path.join(tmp_path, "data", "KILL_SWITCH"), "w").close()
    s.S["m"][SLUG] = {}
    s._enter(row(T0, 0.40, 0.42, 0.55), parse_score("6-4, 2-1:15-0"), "long", 0.42, now=T0)
    assert v.bought == [] and store.logs("skip")[0]["data"]["why"].startswith("manual halt")
    store.open_position("live", SLUG, "long", 1.0, 0.25, 0.27, T0, grp="itfwo", raw={"tags": {}})
    s._exit(row(T0 + 60, 0.40, 0.42, 0.38), 0.40, T0 + 60)
    assert len(v.bought) == 1 and store.positions("live")[0]["closed"]


def test_twenty_dollar_stop_latches_and_blocks_entries(tmp_path):
    s, store, v = make(tmp_path, live=True)
    for i in range(40):
        pid = store.open_position("live", f"aec-atp-x{i}", "long", 1.0, 0.5, 0.5, T0, raw={})
        store.update_position(pid, closed=T0 + 1, proceeds=0.0, pnl=-0.5, how="settle")
    s.S["m"][SLUG] = {}
    s._enter(row(T0, 0.40, 0.42, 0.55), parse_score("6-4, 2-1:15-0"), "long", 0.42, now=T0)
    assert v.bought == [] and s.guard.stopped()["realised_loss"] == 20.0


def test_cap_counts_open_positions(tmp_path):
    s, store, v = make(tmp_path, live=True, stop_usd=1.0)
    store.open_position("live", "aec-atp-x", "long", 1.0, 0.8, 0.82, T0, raw={})
    s.S["m"][SLUG] = {}
    s._enter(row(T0, 0.40, 0.42, 0.55), parse_score("6-4, 2-1:15-0"), "long", 0.42, now=T0)
    assert v.bought == [] and store.logs("skip")[0]["data"]["why"] == "no room under the cap"


def test_ended_match_settles_from_the_venue_and_reports(tmp_path):
    s, store, v = make(tmp_path, live=True)
    store.open_position("live", SLUG, "short", 1.0, 0.40, 0.41, T0, grp="itfwo", raw={"tags": {}})
    v.live = [{"lg": "itfwo", "slug": SLUG, "score": "6-4, 6-2", "srv_a": True, "state_at": iso(T0), "live": False,
               "ended": True, "closed": True}]
    s.tick(T0 + 100)
    assert store.positions("live", open_only=True) != []          # not settled yet: the position stays
    v.settled[SLUG] = 0.0                                         # the long side lost: the other side pays 1
    s.tick(T0 + 200)
    done = store.positions("live")[0]
    assert done["how"] == "settle" and done["pnl"] == pytest.approx(1.0 - 0.41)
    rep = report(store, "live", 20.0)
    assert rep["closed"] == 1 and rep["realised_pnl"] == pytest.approx(0.59)


def sent(store, slug, cid=None):
    """An order this book sent there and thinks missed."""
    store.put_order(client_id=cid or f"x-{slug}", ts=T0 - 900, mode="live", market=slug, grp="itfwo", side="long",
                    purpose="entry", price=0.4, size=1, status="missed")


def test_venue_position_mismatch_blocks_entries(tmp_path):
    s, store, v = make(tmp_path, live=True)
    sent(store, SLUG)
    v.venue_positions = {SLUG: 3.0, "aec-nhl-a-b-2026-12-22": 5.0}    # the maker test's games are not ours
    s._reconcile(T0)
    s._reconcile(T0 + 61)
    assert "aec-itfwo" in s.guard.mismatch and "nhl" not in s.guard.mismatch
    assert s.guard.blocked().startswith("venue mismatch")


# ------------------------------------------------- registration 2: $50 book, the maker test's sizing
LADDER = {"ladder": {"enabled": True, "max_stake": 8.0}}


def graded(store, n, net, mode="live", fee_per_share=0.01, matches=40, start=0):
    """n filled entries with their five-minute mid read, each `net` a share after the fee."""
    for i in range(start, start + n):
        cid, slug = f"tn-{mode[0]}-g{i}", f"aec-atp-g{i % matches}"
        store.put_order(client_id=cid, ts=T0 - 9000 + i, mode=mode, market=slug, grp="atp", side="long",
                        purpose="entry", price=0.40, size=2.0, filled=2.0, fill_price=0.40,
                        fee=2 * fee_per_share, status="filled", order_id=None, raw={})
        store.log("mid5", market=slug, ts=T0 - 8000 + i, cid=cid, what="entry", side="long", price=0.40,
                  side_mid=0.40 + fee_per_share + net)


def test_registered_money_is_one_dollar_a_bet_and_a_fifty_dollar_stop(tmp_path):
    from sportsbot.sleeves.tennis import LADDER_MAX, STAKE, STOP
    assert (STAKE, STOP, LADDER_MAX) == (1.00, 50.0, 8.0)
    for bad in ({"stake_usd": 1.5}, {"stop_usd": 60.0}, {"stake_usd": 1.0, "ladder": {"enabled": True}},
                {"stake_usd": 1.0, "ladder": {"enabled": True, "max_stake": 10.0}}):
        with pytest.raises(ValueError):
            make(tmp_path, **bad)
    s, _, _ = make(tmp_path, stake_usd=1.0, stop_usd=50.0, **LADDER)
    assert s.guard.stop_usd == 50.0 and s.bet_size(T0)[:2] == (1.0, "base")


def test_evidence_is_the_five_minute_mid_net_of_price_and_fee_on_filled_entries_only(tmp_path):
    from sportsbot.sleeves.tennis import evidence
    s, store, _ = make(tmp_path, live=True)
    graded(store, 3, 0.02)
    store.put_order(client_id="tn-l-miss", ts=T0, mode="live", market="aec-atp-m", grp="atp", side="long",
                    purpose="entry", price=0.40, size=2.0, status="missed", order_id=None, raw={})
    store.log("mid5", market="aec-atp-m", ts=T0, cid="tn-l-miss", what="entry", side="long", price=0.4, side_mid=0.9)
    store.log("mid5", market="aec-atp-g0", ts=T0, cid="tn-l-g0", what="exit", side="long", price=0.4, side_mid=0.9)
    store.log("mid5", market="aec-atp-g1", ts=T0, cid="tn-l-g1", what="entry", side="long", price=0.4, side_mid=None)
    graded(store, 5, 0.50, mode="paper", start=100)               # the paper book never sizes the live one
    ev = evidence(store, "live")
    assert ev["n_clv"] == 3 and ev["mean_clv"] == pytest.approx(0.02)
    assert evidence(store, "live", last=1)["n_clv"] == 1


def test_bet_size_follows_the_maker_tests_ladder_on_this_books_own_fills(tmp_path):
    s, store, v = make(tmp_path, live=True, stake_usd=1.0, stop_usd=50.0, **LADDER)
    graded(store, 199, 0.02)
    assert s.bet_size(T0)[:2] == (1.0, "base")                    # 199 graded: still accruing
    graded(store, 1, 0.02, start=199)
    assert s.bet_size(T0 + 1)[:2] == (2.0, "up")                  # 200 graded, bound > 0, PnL not negative
    assert store.logs("ladder")[-1]["data"]["stake"] == 2.0
    s.S["m"][SLUG] = {}
    s._enter(row(T0, 0.40, 0.42, 0.55), parse_score("6-4, 2-1:15-0"), "long", 0.42, now=T0 + 2)
    assert v.bought == [(SLUG, "long", 0.42, 4)]                  # floor(2.00 / 0.42) = 4 shares
    pid = store.open_position("live", "aec-atp-loss", "long", 1.0, 0.5, 0.5, T0, raw={})
    store.update_position(pid, closed=T0 + 3, proceeds=0.0, pnl=-5.0, how="settle")
    assert s.bet_size(T0 + 4)[:2] == (1.0, "base")                # a record that has not paid earns no step


def test_bet_size_steps_down_then_off_when_the_record_weakens(tmp_path):
    s, store, v = make(tmp_path, live=True, stake_usd=1.0, stop_usd=50.0, **LADDER)
    for i in range(200):                                          # mean +0.005 but half the matches lose:
        graded(store, 1, 0.05 if i % 2 else -0.04, start=i, matches=200)      # the lower bound is below zero
    assert s.bet_size(T0)[:2] == (0.5, "down")
    s2, store2, v2 = make(tmp_path / "b", live=True, stake_usd=1.0, stop_usd=50.0, **LADDER)
    graded(store2, 200, -0.01)
    assert s2.bet_size(T0)[:2] == (0.0, "off")
    s2.S["m"][SLUG] = {}
    s2._enter(row(T0, 0.40, 0.42, 0.55), parse_score("6-4, 2-1:15-0"), "long", 0.42, now=T0)
    assert v2.bought == [] and store2.logs("skip")[0]["data"]["why"].startswith("ladder off")


def test_fifty_dollar_stop_latches(tmp_path):
    s, store, v = make(tmp_path, live=True, stake_usd=1.0, stop_usd=50.0, **LADDER)
    for i in range(50):
        pid = store.open_position("live", f"aec-atp-x{i}", "long", 1.0, 0.99, 0.99, T0, raw={})
        store.update_position(pid, closed=T0 + 1, proceeds=0.0, pnl=-0.99, how="settle")
    assert s.guard.check_stop() is None                           # $49.50 lost: still under
    pid = store.open_position("live", "aec-atp-last", "long", 1.0, 0.5, 0.5, T0, raw={})
    store.update_position(pid, closed=T0 + 1, proceeds=0.0, pnl=-0.5, how="settle")
    s.S["m"][SLUG] = {}
    s._enter(row(T0, 0.40, 0.42, 0.55), parse_score("6-4, 2-1:15-0"), "long", 0.42, now=T0)
    assert v.bought == [] and s.guard.stopped()["realised_loss"] == 50.0


def test_a_signal_left_by_a_stopped_process_only_arms_again_after_a_restart(tmp_path):
    """Live 2026-12-22: a restarted sleeve sent two orders in the second it came up, on signals the
    previous process had armed. The rule is the match's PREVIOUS tick, 15 s earlier."""
    s, store, v = make(tmp_path, live=True)
    st = parse_score("6-4, 2-1:15-0")
    assert s._decide(row(T0, 0.40, 0.42, 0.55), st) is None       # first sighting arms
    s._save()
    again = TennisSleeve({"stake_usd": 0.5, "stop_usd": 20.0}, store, v, s.guard)      # the unit restarts
    assert again.S["m"][SLUG].get("want") is None
    assert again._decide(row(T0 + 15, 0.40, 0.42, 0.55), st) is None                   # arms again
    assert again._decide(row(T0 + 30, 0.40, 0.42, 0.55), st) == ("enter", "long", 0.42)


def test_a_signal_older_than_a_minute_is_not_the_previous_tick(tmp_path):
    s, _, _ = make(tmp_path)
    st = parse_score("6-4, 2-1:15-0")
    assert s._decide(row(T0, 0.40, 0.42, 0.55), st) is None
    assert s._decide(row(T0 + 300, 0.40, 0.42, 0.55), st) is None                      # the loop stalled: re-arm
    assert s._decide(row(T0 + 315, 0.40, 0.42, 0.55), st) == ("enter", "long", 0.42)


def _fill_exec(commission, avg="0.7400", kind="EXECUTION_TYPE_FILL"):
    return {"type": kind, "lastShares": "1.0000",
            "order": {"cumQuantity": 1, "state": "ORDER_STATE_FILLED", "avgPx": {"value": avg},
                      "commissionNotionalTotalCollected": {"value": commission}}}


def test_fee_is_the_venues_fill_execution_figure_when_the_order_cannot_be_read_back(tmp_path):
    """Live 2026-12-22: 1 share at 0.74, the venue's fill execution charged 0.0100; with no read-back the
    book had modelled 0.013372. An exit at 0.94 was charged 0.0000, and that zero is the venue's figure."""
    s, store, v = make(tmp_path, live=True, stake_usd=1.0, stop_usd=50.0)
    v.read_back = False
    v.executions = [{"type": "EXECUTION_TYPE_NEW", "order": {"commissionNotionalTotalCollected": {"value": "0.0000"}}},
                    _fill_exec("0.0100")]
    s.S["m"][SLUG] = {}
    s._enter(row(T0, 0.73, 0.74, 0.7915), parse_score("6-4, 2-1:15-0"), "long", 0.74, now=T0)
    o = store.orders("live")[0]
    assert o["fee"] == pytest.approx(0.01) and o["raw"]["fee_source"] == "venue (fill execution)"
    assert o["raw"]["venue_avg_px"] == "0.7400"
    assert store.positions("live")[0]["cost"] == pytest.approx(0.75)
    v.executions = [_fill_exec("0.0000", avg="0.9400")]
    s._exit(row(T0 + 60, 0.94, 0.95, 0.93), 0.94, T0 + 60)
    ex = [o for o in store.orders("live") if o["purpose"] == "exit"][0]
    assert ex["fee"] == 0.0 and ex["raw"]["fee_source"] == "venue (fill execution)"
    assert store.positions("live")[0]["pnl"] == pytest.approx(0.94 - 0.75)


def test_fee_is_modelled_only_when_the_venue_gave_no_figure_at_all(tmp_path):
    s, store, v = make(tmp_path, live=True, stake_usd=1.0, stop_usd=50.0)
    v.read_back = False
    s.S["m"][SLUG] = {}
    s._enter(row(T0, 0.73, 0.74, 0.7915), parse_score("6-4, 2-1:15-0"), "long", 0.74, now=T0)
    o = store.orders("live")[0]
    assert o["fee"] == pytest.approx(0.013372) and o["raw"]["fee_source"] == "modelled 0.0695"


# ------------------------------------------------ registration 3: the $50 paper book's rules (SDT-007)
def make7(tmp_path, live=True):
    s, store, v = make(tmp_path, live=live, rule="sdt007", stake_usd=1.0, stop_usd=50.0)
    s.naps = []
    s.sleep = s.naps.append
    return s, store, v


def test_sdt007_tests_a_signal_once_three_seconds_later_at_the_ladders_size(tmp_path):
    s, store, v = make7(tmp_path)
    st = parse_score("6-4, 2-1:15-0")
    v.q[SLUG] = {"bid": 0.40, "ask": 0.42, "src": "live"}
    act = s._decide(row(T0, 0.40, 0.42, 0.55, src="live"), st)
    assert act == ("enter", "long", 0.42)                         # no second tick needed
    s._enter(row(T0, 0.40, 0.42, 0.55, src="live"), st, "long", 0.42, now=T0)
    assert s.naps == [3.0] and v.bought == [(SLUG, "long", 0.42, 2)]           # floor(1 / 0.42) shares
    o = store.orders("live")[0]
    assert o["raw"]["signal"]["rule"] == "sdt007" and o["raw"]["signal"]["src"] == "live"
    assert o["raw"]["signal"]["depth"] == 1000.0


def test_sdt007_logs_a_miss_when_the_price_moved_or_the_touch_is_thin(tmp_path):
    s, store, v = make7(tmp_path)
    st = parse_score("6-4, 2-1:15-0")
    s.S["m"][SLUG] = {}
    v.q2 = [{"bid": 0.41, "ask": 0.43}]                           # three seconds later the ask is worse
    s._enter(row(T0, 0.40, 0.42, 0.55), st, "long", 0.42, now=T0)
    v.depth = 1.0                                                 # 2 shares wanted, 1 at the touch
    v.q[SLUG] = {"bid": 0.40, "ask": 0.42}
    s._enter(row(T0 + 15, 0.40, 0.42, 0.55), st, "long", 0.42, now=T0 + 15)
    assert v.bought == [] and [r["data"]["why"] for r in store.logs("miss")] == ["price moved", "depth"]
    v.depth, v.q2 = 1000.0, [{"bid": 0.40, "ask": 0.41}]          # a better price is a fill, at the signal's limit
    s._enter(row(T0 + 30, 0.40, 0.42, 0.55), st, "long", 0.42, now=T0 + 30)
    assert v.bought == [(SLUG, "long", 0.42, 2)]


def test_sdt007_has_no_cooldown_and_the_fifty_dollar_stop_still_caps_the_book(tmp_path):
    s, store, v = make7(tmp_path)
    st = parse_score("6-4, 2-1:15-0")
    s.S["m"][SLUG] = {"exit_t": T0 - 5}
    assert s._decide(row(T0, 0.40, 0.42, 0.55), st) == ("enter", "long", 0.42)
    store.open_position("live", "aec-atp-x-y", "long", 100, 0.495, 49.5, T0, raw={})  # $49.50 already in the book
    s._enter(row(T0, 0.40, 0.42, 0.55), st, "long", 0.42, now=T0)
    assert v.bought == [] and s.naps == [] and store.logs("skip")[0]["data"]["why"] == "no room under the cap"
    with pytest.raises(ValueError):
        make(tmp_path / "x", rule="sdt007", stake_usd=5.0)        # size is the ladder's, never a flat $5


# ------------------------------------------------------------------ live prices
def _book(slug, bids, offers):
    lv = lambda rows: [{"px": {"value": str(p), "currency": "USD"}, "qty": str(q)} for p, q in rows]  # noqa: E731
    return {"marketData": {"marketSlug": slug, "bids": lv(bids), "offers": lv(offers), "state": "MARKET_STATE_OPEN"}}


def test_live_book_touch_is_the_best_price_with_a_whole_share_and_is_used_only_once_checked():
    import json

    from sportsbot.exchanges.polymarket_us_quotes import LiveQuotes, QuoteFeed, parse_book
    slug, q = parse_book(_book("s1", [(0.04, 0.5), (0.03, 3225)], [(0.05, 5481), (0.06, 10)]))
    assert (slug, q["bid"], q["ask"], q["first_bid"]) == ("s1", 0.03, 0.05, 0.04)      # 0.5 share is not a touch
    assert parse_book({"heartbeat": {}}) is None and parse_book({"trade": {}}) is None
    clock = {"t": 1000.0}
    feed = QuoteFeed("k", "c2VjcmV0", clock=lambda: clock["t"])
    feed._want = {"s1"}
    public = {"bid": 0.40, "ask": 0.42}
    live = LiveQuotes(feed, lambda slug: dict(public), clock=lambda: clock["t"])
    feed._on_message(json.dumps(_book("s1", [(0.40, 50)], [(0.42, 60)])))
    assert feed.quote("s1")["bid"] == 0.40 and live.top("s1") is None            # connected, not yet checked
    assert live.check() is None                                                   # the record is too short to compare
    clock["t"] += 61
    feed._alive_at = clock["t"]                                                   # a ping was answered
    assert live.check()["agree"] and not live.trusted
    assert live.check()["changed"] and live.trusted and live.top("s1")["ask"] == 0.42
    public.update(bid=0.10, ask=0.90)                                             # the stream stopped matching
    clock["t"] += 61
    feed._alive_at = clock["t"]
    assert not live.check()["agree"] and live.trusted                             # one disagreement is not enough
    clock["t"] += 61
    feed._alive_at = clock["t"]
    assert not live.check()["agree"] and not live.trusted and live.top("s1") is None and feed._restart
    clock["t"] += 100                                                             # a silent connection gives no quote
    assert feed.quote("s1") is None


def test_venue_prices_from_the_live_book_when_trusted_else_the_public_copy():
    from sportsbot.sleeves.tennis import PMUSTennisVenue

    class C:
        key_id = secret_key = ""

        def get_bbo(self, slug):
            return {"bid": 0.30, "ask": 0.33}

    class L:
        def top(self, slug):
            return {"bid": 0.31, "ask": 0.32, "age_s": 0.4} if self.on else None
    v = PMUSTennisVenue(client=C())
    assert v.live is None and v.bbo("s") == {"bid": 0.30, "ask": 0.33, "src": "public"}
    v.live = L()
    v.live.on = True
    assert v.bbo("s") == {"bid": 0.31, "ask": 0.32, "src": "live", "age_s": 0.4}
    v.live.on = False
    assert v.bbo("s")["src"] == "public"


def test_every_match_gets_one_one_share_order_that_never_blocks_the_rule(tmp_path):
    s, store, v = make7(tmp_path)
    s.explore = True
    m = {"lg": "itfwo", "slug": SLUG, "score": "6-4, 2-1:15-0", "srv_a": True, "state_at": iso(T0)}
    v.q[SLUG] = {"bid": 0.40, "ask": 0.42}
    s._one(dict(m), T0)
    assert v.bought == []                                         # just anchored: the model IS the price, no side yet
    m["score"] = "6-4, 2-2:0-0"                                   # one game later
    f = fair(s.S["anchor"][SLUG]["d"], parse_score(m["score"]), True)
    bid = round(f + 0.01, 2)                                      # the price sits a little above the model: no 3c edge
    v.q[SLUG] = {"bid": bid, "ask": round(bid + 0.02, 2)}
    s._one(dict(m), T0 + 10)
    assert v.bought == [(SLUG, "short", pytest.approx(1 - bid), 1)]   # one share, the side the model leans to
    o = store.orders("live")[0]
    assert o["purpose"] == "explore" and o["raw"]["signal"]["rule"] == "explore" and s.naps == []
    s._one(dict(m), T0 + 15)
    assert len(v.bought) == 1                                     # once a match
    assert s._pos(SLUG) is None and len(s._held(SLUG)) == 1       # the rule still sees the match as free
    from sportsbot.sleeves.tennis import evidence
    assert evidence(store, "live")["n_clv"] == 0                  # and the ladder never counts it
    v.settled[SLUG] = 1.0
    s._settle(SLUG, T0 + 4000)
    assert s._held(SLUG) == [] and report(store, "live", 50.0)["explore_orders"] == 1


# ------------------------------------------------ audit fixes of 2026-12-22
ST = parse_score("6-4, 2-1:15-0")


def _enter(s, t=T0):
    s.S["m"].setdefault(SLUG, {})
    s._enter(row(t, 0.40, 0.42, 0.55), ST, "long", 0.42, now=t)


def test_a_lost_answer_is_not_a_miss_and_is_settled_from_the_venues_position(tmp_path):
    s, store, v = make(tmp_path, live=True, stake_usd=1.0)
    v.lost, v.own_view = True, True
    _enter(s)
    o = store.orders("live")[0]
    assert o["status"] == "unknown" and s._pending(SLUG) and store.resting_cost("live") == pytest.approx(0.84)
    v.q[SLUG] = {"bid": 0.40, "ask": 0.42}
    s._one({"lg": "itfwo", "slug": SLUG, "score": "6-4, 2-1:15-0", "srv_a": True, "state_at": iso(T0)}, T0 + 15)
    assert len(v.bought) == 1                                     # nothing more goes to that match meanwhile
    v.positions_down = True
    s._resolve(T0 + 30)
    assert s._pending(SLUG)                                       # "could not read" is not "flat"
    v.positions_down, v.venue_positions = False, {SLUG: 2.0}
    s._resolve(T0 + 45)
    pos = s._pos(SLUG)
    assert not s._pending(SLUG) and pos["size"] == 2.0 and store.orders("live")[0]["status"] == "filled"
    v.lost = True                                                 # the exit's answer is lost too, and it did fill
    s._exit(row(T0 + 60, 0.60, 0.62, 0.50), 0.60, T0 + 60)
    v.venue_positions = {}
    s._resolve(T0 + 90)
    assert s._pos(SLUG) is None and store.realised_pnl("live") > 0 and len(v.bought) == 2


def test_a_lost_answer_that_filled_nothing_becomes_a_miss(tmp_path):
    s, store, v = make(tmp_path, live=True, stake_usd=1.0)
    v.lost, v.own_view = True, True
    _enter(s)
    s._resolve(T0 + 30)
    assert store.orders("live")[0]["status"] == "missed" and store.positions("live") == []


def test_an_exit_never_sells_more_than_the_venue_holds(tmp_path):
    s, store, v = make(tmp_path, live=True)
    store.open_position("live", SLUG, "long", 3.0, 0.4, 1.2, T0, raw={})
    v.own_view = True                                             # cashed out in the app: the venue is flat
    s._exit(row(T0 + 60, 0.60, 0.62, 0.50), 0.60, T0 + 60)
    assert v.bought == [] and s._pos(SLUG)["size"] == 3.0 and len(store.logs("exit_blocked")) == 1
    v.venue_positions = {SLUG: 1.0}
    s._exit(row(T0 + 75, 0.60, 0.62, 0.50), 0.60, T0 + 75)
    assert v.bought[-1][3] == 1.0 and s._pos(SLUG)["size"] == 2.0
    # the one-share order on the other side nets at the venue: 2 long and 1 short are 1 long there
    store.open_position("live", SLUG, "short", 1.0, 0.6, 0.6, T0, raw={"explore": True})
    v.venue_positions = {SLUG: 1.0}
    s._exit(row(T0 + 90, 0.60, 0.62, 0.50), 0.60, T0 + 90)
    assert v.bought[-1][3] == 2.0 and s._pos(SLUG) is None


def test_a_dust_fill_neither_blocks_the_match_nor_counts_for_the_ladder(tmp_path):
    from sportsbot.sleeves.tennis import evidence
    s, store, v = make(tmp_path, live=True, stake_usd=1.0)
    v.fill = 0.005                                                # 0.01 of 2 shares, as live on 2026-12-22
    _enter(s)
    assert s._pos(SLUG) is None and s._held(SLUG)[0]["size"] == pytest.approx(0.01)
    store.log("mid5", cid=store.orders("live")[0]["client_id"], what="entry", side_mid=0.9, late_s=1)
    assert evidence(store, "live")["n_clv"] == 0
    store.open_position("live", "aec-atp-x-y", "long", 0.01, 0.3, 0.003, T0, raw={})     # booked before the flag existed
    assert s._pos("aec-atp-x-y") is None


def test_a_live_score_that_reads_as_finished_makes_no_decision(tmp_path):
    s, store, v = make(tmp_path)
    v.q[SLUG] = {"bid": 0.40, "ask": 0.42}
    s.S["anchor"][SLUG] = {"d": 0.0, "done": 0, "t": T0, "mid": 0.4, "score": "0-0"}
    m = {"lg": "atpdb", "slug": SLUG, "srv_a": True, "state_at": iso(T0)}
    for i, sc in enumerate(("6-4, 4-6, 7-6", "6-4, 4-6, 8-7", "6-4, 4-6, 6-4")):
        s._one({**m, "score": sc}, T0 + 15 * i)
    assert store.orders("paper") == [] and len(store.logs("score")) == 1


def test_a_mark_is_graded_only_in_time_and_from_a_tight_book(tmp_path):
    s, store, v = make(tmp_path)
    s.S["mid5"] = [{"cid": "c", "slug": SLUG, "due": T0, "what": "entry", "side": "long", "price": 0.4}]
    v.q[SLUG] = {"bid": 0.30, "ask": 0.60}
    s._mid5(T0 + 5)
    assert store.logs("mid5") == []                               # 30c wide: ask again
    s._mid5(T0 + 75)
    assert store.logs("mid5")[0]["data"]["side_mid"] is None


def test_the_listing_is_every_unfinished_tennis_match_utr_included_and_pages():
    from sportsbot.sleeves.tennis import SLUG_RE, PMUSTennisVenue
    asked = []

    def ev(slug, lg):
        return {"primaryTag": {"slug": lg}, "eventState": {"type": "tennis", "live": True, "score": "1-0"},
                "markets": [{"slug": slug, "sportsMarketTypeV2": "SPORTS_MARKET_TYPE_MONEYLINE"}]}

    class C:
        key_id = secret_key = ""

        def _get(self, path, params=None, auth=False):
            asked.append(params["offset"])
            full = [ev(f"aec-itfme-a{i}-b-2026-12-22", "itfme") for i in range(100)]
            return {"events": full if params["offset"] == 0 else
                    [ev("aec-utr-a-b-2026-12-22", "utr"), ev("aec-ttcup-a-b-2026-12-22", "ttcup")]}
    ms = PMUSTennisVenue(client=C()).matches(T0)
    assert asked == [0, 100] and len(ms) == 101 and ms[-1]["lg"] == "utr"
    assert SLUG_RE.match("aec-utr-a-b") and not SLUG_RE.match("aec-ttcup-a-b")


def test_utr_is_reconciled_and_reported_apart_and_a_mismatch_survives_a_restart(tmp_path):
    s, store, v = make(tmp_path, live=True)
    slug = "aec-utr-a-b-2026-12-22"
    v.venue_positions = {slug: 1.0}
    sent(store, slug)
    s._reconcile(T0)
    s._reconcile(T0 + 61)
    assert slug in s.guard.mismatch and Guard("tennis", store, "paper", 20.0).mismatch == s.guard.mismatch
    v.positions_down = True
    s._reconcile(T0 + 130)
    assert s.guard.mismatch                                       # an unread position list clears nothing
    store.put_order(client_id="u", ts=T0, mode="live", market=slug, grp="utr", side="long", purpose="entry",
                    price=0.4, size=1, filled=1, status="filled")
    assert report(store, "live", 50.0)["by_league"]["utr"]["filled"] == 1


def test_an_unarmed_restart_still_settles_the_live_book(tmp_path):
    s, store, v = make(tmp_path)                                  # paper process
    store.open_position("live", SLUG, "long", 2.0, 0.4, 0.8, T0, raw={})
    v.settled[SLUG] = 1.0
    s.guard.warn_left_live()
    s.tick(T0 + 100)
    assert store.realised_pnl("live") == pytest.approx(1.2) and v.bought == [] and len(store.logs("left_live")) == 1


def test_pmus_client_sends_the_idempotency_key_and_tells_refused_from_unknown(monkeypatch):
    import httpx

    from sportsbot.core.types import OrderType, Side
    from sportsbot.exchanges.polymarket_us import PolymarketUSClient
    import base64
    seen, answer = [], {}

    def handler(req):
        seen.append(req)
        if answer.get("raise"):
            raise httpx.ReadTimeout("slow", request=req)
        return httpx.Response(answer["code"], json=answer.get("json", {}))
    c = PolymarketUSClient(key_id="k", secret_key=base64.b64encode(b"1" * 32).decode(),
                           http=httpx.Client(transport=httpx.MockTransport(handler)))

    def order():
        return c.place_order(Order(client_id="cid-1", market_id="s", side=Side.YES, price=0.4, size=1,
                                   order_type=OrderType.IOC, post_only=False))
    answer.update(code=400)
    assert order().raw["unknown"] is False and "Idempotency-Key" not in seen[-1].headers   # the main bot is unchanged
    c.idempotent = True
    answer.update(code=503)
    assert order().raw["unknown"] is True and seen[-1].headers["Idempotency-Key"] == "cid-1"
    answer.update({"raise": True})
    assert order().raw["unknown"] is True
    answer.clear()
    pages = [{"positions": {"a": {"netPositionDecimal": "1.5"}}, "nextCursor": "n"},
             {"positions": {"b": {"netPositionDecimal": "-2"}}, "eof": True}]
    c._get = lambda path, params=None, auth=False: pages.pop(0)
    assert c.net_positions() == {"a": 1.5, "b": -2.0}


# ------------------------------------------------ second review, 2026-12-22 (1dc775c)
def test_partial_fills_cannot_buy_a_match_over_and_over(tmp_path):
    s, store, v = make(tmp_path, live=True, stake_usd=1.0)
    v.fill = 0.4                                                  # 0.8 of 2 shares: a position, not a crumb
    _enter(s)
    assert s._pos(SLUG)["size"] == pytest.approx(0.8)
    assert s._decide(row(T0 + 60, 0.40, 0.42, 0.55), ST) is None  # so the rule holds this match
    s, store, v = make(tmp_path / "b", live=True, stake_usd=1.0)
    v.fill = 0.005
    for i in range(6):
        _enter(s, T0 + 15 * i)
    assert len(v.bought) == 3 and store.logs("skip")[-1]["data"]["why"] == "only crumbs fill in this match"


def test_the_rule_needs_the_live_price_at_the_signal_and_at_the_recheck(tmp_path):
    s, store, v = make7(tmp_path)
    s.S["m"][SLUG] = {}
    s._enter(row(T0, 0.40, 0.42, 0.55, src="public"), ST, "long", 0.42, now=T0)
    v.q2 = [{"bid": 0.40, "ask": 0.42, "src": "public"}]
    s._enter(row(T0 + 15, 0.40, 0.42, 0.55), ST, "long", 0.42, now=T0 + 15)
    assert v.bought == [] and len(store.logs("skip")) == 1 and len(store.logs("miss")) == 1
    s._enter(row(T0 + 30, 0.40, 0.42, 0.55, src="public"), ST, "long", 0.42, now=T0 + 30, explore=True)
    assert len(v.bought) == 1                                     # the one-share-a-match order may use the public price


def test_an_old_or_suspended_live_book_is_not_a_live_price():
    from sportsbot.sleeves.tennis import PMUSTennisVenue

    class C:
        key_id = secret_key = ""

        def get_bbo(self, slug):
            return {"bid": 0.30, "ask": 0.33}

    class L:
        def top(self, slug):
            return self.q
    v = PMUSTennisVenue(client=C())
    v.live = L()
    v.live.q = {"bid": 0.4, "ask": 0.41, "age_s": 75.0, "state": "MARKET_STATE_OPEN"}
    assert v.bbo("s")["src"] == "public"
    v.live.q = {"bid": 0.4, "ask": 0.41, "age_s": 1.0, "state": "MARKET_STATE_SUSPENDED"}
    assert v.bbo("s") == {"bid": None, "ask": None, "src": "not open"}


@pytest.mark.parametrize("settled,booked", [(0.0, -0.87), (1.0, 0.0)])
def test_an_unanswered_entry_whose_match_settled_is_booked_at_its_worst(tmp_path, settled, booked):
    s, store, v = make(tmp_path, live=True, stake_usd=1.0)
    v.lost, v.own_view = True, True
    _enter(s)
    v.settled[SLUG] = settled
    s._resolve(T0 + 30)
    s._settle(SLUG, T0 + 100)
    assert store.realised_pnl("live") == pytest.approx(booked, abs=0.01) and not s._pending(SLUG)


def test_an_unanswered_exit_whose_match_settled_is_booked_at_its_worst(tmp_path):
    for settled, pnl in ((1.0, 2 * 0.6 - 0.8), (0.0, -0.8)):      # a winner was sold early; a loser was still held
        s, store, v = make(tmp_path / str(settled), live=True)
        store.open_position("live", SLUG, "long", 2.0, 0.4, 0.8, T0, raw={})
        v.lost = True
        s._exit(row(T0 + 60, 0.60, 0.62, 0.50), 0.60, T0 + 60)
        v.settled[SLUG] = settled
        s._resolve(T0 + 90)
        s._settle(SLUG, T0 + 200)
        assert store.realised_pnl("live") == pytest.approx(pnl, abs=0.05)


def test_an_order_and_its_position_are_written_together(tmp_path, monkeypatch):
    s, store, v = make(tmp_path, live=True, stake_usd=1.0)

    def crash(*a, **k):
        raise KeyboardInterrupt
    monkeypatch.setattr(store, "open_position", crash)
    with pytest.raises(KeyboardInterrupt):
        _enter(s)
    again = SleeveStore(store.path)                               # what a restart reads
    assert again.orders("live")[0]["status"] == "unknown" and again.positions("live") == []


def test_reading_the_status_never_writes_the_stop(tmp_path):
    s, store, v = make(tmp_path, live=True)
    pid = store.open_position("live", SLUG, "long", 100, 0.5, 50.0, T0, raw={})
    store.update_position(pid, closed=T0, proceeds=0, pnl=-50.0, how="settle")
    assert s.guard.peek() is None and store.get_kv("stopped") is None and "permanent stop" in s.guard.blocked()


# ------------------------------------------------ the half-price stop (SDT-023 S1)
def test_half_price_sells_on_the_live_price_and_the_match_is_never_entered_again(tmp_path):
    s, store, v = make(tmp_path, live=True, stake_usd=1.0, half_stop=True)
    _enter(s)                                                     # 2 long at 0.42
    m = {"lg": "itfwo", "slug": SLUG, "score": "6-4, 2-1:15-0", "srv_a": True, "state_at": iso(T0)}
    v.q[SLUG] = {"bid": 0.22, "ask": 0.24}
    s._one(m, T0 + 15)
    assert len(v.bought) == 1                                     # 0.22 is not yet half of 0.42
    v.q[SLUG] = {"bid": 0.20, "ask": 0.30, "src": "public"}
    s._one(m, T0 + 30)
    assert len(v.bought) == 1                                     # the 30 s old copy never triggers it
    v.q[SLUG] = {"bid": 0.20, "ask": 0.30}
    s._one({**m, "score": "unreadable"}, T0 + 45)                 # 10c wide and no score: it sells all the same
    assert v.bought[-1] == (SLUG, "short", pytest.approx(0.80), 2.0)
    assert report(store, "live", 50.0)["exits"]["exit_half"]["n"] == 1
    s.S["anchor"][SLUG] = {"d": 0.10, "done": 0, "t": T0, "mid": 0.5, "score": "0-0"}
    v.q[SLUG] = {"bid": 0.20, "ask": 0.21}
    for i in range(20, 24):                                       # past the cooldown, with a large edge on offer
        s._one({**m, "state_at": iso(T0 + 15 * i)}, T0 + 15 * i)
    assert len(v.bought) == 2
    s.half_stop = False
    for i in range(24, 26):
        s._one({**m, "state_at": iso(T0 + 15 * i)}, T0 + 15 * i)
    assert len(v.bought) == 3                                     # (the edge was real: without the rule it re-enters)


def test_half_price_works_for_the_short_side_and_never_raises_the_bet(tmp_path):
    s, store, v = make(tmp_path, live=True, stake_usd=1.0, half_stop=True)
    store.open_position("live", SLUG, "short", 2.0, 0.60, 1.2, T0, raw={})
    assert s._at_half(row(T0, 0.68, 0.69, 0.5)) is None
    assert s._at_half(row(T0, 0.70, 0.71, 0.5)) == pytest.approx(0.29)
    before = s.bet_size(T0)[0]
    s._exit({**row(T0, 0.70, 0.71, 0.5), "why": "exit_half"}, 0.29, T0)
    assert store.realised_pnl("live") < 0 and s.bet_size(T0 + 1000)[0] == before == 1.0


def test_one_bet_a_match_the_rule_first_then_the_one_share_order(tmp_path):
    s, store, v = make(tmp_path, live=True, stake_usd=0.5, half_stop=True, explore=True)
    m = {"lg": "itfwo", "slug": SLUG, "srv_a": True, "state_at": iso(T0)}
    s.S["anchor"][SLUG] = {"d": 0.0, "done": 0, "t": T0, "mid": 0.5, "score": "0-0"}

    def see(score, t):
        f = fair(0.0, parse_score(score), True)
        v.q[SLUG] = {"bid": round(f - 0.02, 2), "ask": round(f, 2)}   # no 3c edge anywhere
        s._one({**m, "score": score, "state_at": iso(t)}, t)
    see("3-2:0-0", T0)
    assert v.bought == []                                         # the first set belongs to the rule
    see("6-4, 1-0:0-0", T0 + 15)
    assert len(v.bought) == 1 and store.orders("live")[0]["purpose"] == "explore"
    v.q[SLUG] = {"bid": 0.30, "ask": 0.32}                        # now a large edge, but the match has had its bet
    for i in range(2, 6):
        s._one({**m, "score": "6-4, 1-0:0-0", "state_at": iso(T0 + 15 * i)}, T0 + 15 * i)
    assert len(v.bought) == 1 or v.bought[1][1] != v.bought[0][1]    # nothing but a sale could follow
    assert len([o for o in store.orders("live") if o["purpose"] != "exit"]) == 1


def test_the_stop_sells_the_one_share_order_too(tmp_path):
    s, store, v = make(tmp_path, live=True, stake_usd=0.5, half_stop=True, explore=True)
    store.open_position("live", SLUG, "long", 1.0, 0.60, 0.61, T0, raw={"explore": True})
    v.q[SLUG] = {"bid": 0.29, "ask": 0.31}
    s._one({"lg": "itfwo", "slug": SLUG, "score": "6-4, 2-1:15-0", "srv_a": True, "state_at": iso(T0)}, T0 + 15)
    assert v.bought == [(SLUG, "short", pytest.approx(0.71), 1.0)]
    assert store.positions("live")[0]["how"] == "exit_half"


def test_a_finished_match_waiting_for_its_result_is_not_a_mismatch(tmp_path):
    """Live 2026-12-22 09:35: the venue had cleared the position, the result came 7 minutes later, and
    every new entry was blocked in between."""
    s, store, v = make(tmp_path, live=True)
    store.open_position("live", SLUG, "long", 1.0, 0.69, 0.70, T0, raw={})
    v.own_view = True                                             # the venue is flat
    for i in range(3):
        s.tick(T0 + 61 * i)                                       # the match has left the listing
    assert s.guard.mismatch is None and s._held(SLUG)
    v.live = [{"lg": "itfwo", "slug": SLUG, "score": "6-4, 2-1:15-0", "srv_a": True, "state_at": iso(T0),
               "live": True, "ended": False, "closed": False}]
    for i in range(3, 6):
        s.tick(T0 + 61 * i)                                       # in play and flat at the venue: a real one
    assert SLUG in s.guard.mismatch
    v.live, v.venue_positions = [], {"aec-itfwo-x-y-2026-12-22": 2.0}
    sent(store, "aec-itfwo-x-y-2026-12-22")
    for i in range(6, 9):
        s.tick(T0 + 61 * i)
    assert "x-y" in s.guard.mismatch                              # held there, sent there by us, missing here: counts


# ------------------------------------------------ the operator's own bets
def test_a_bet_placed_by_hand_pauses_nothing_and_is_never_bet_on_top_of(tmp_path):
    """Live 2026-12-22: the operator held 3.28 shares of a match table tennis never traded, and every
    new entry stopped."""
    s, store, v = make(tmp_path, live=True, stake_usd=1.0)
    mine = "aec-itfwo-hand-made-2026-12-22"
    v.venue_positions = {mine: -3.28}
    for i in range(3):
        s._reconcile(T0 + 61 * i)
    assert s.guard.mismatch is None and s.guard.blocked() is None and s._by_hand == {mine}
    s.S["m"][mine] = {}
    s._enter({**row(T0 + 200, 0.40, 0.42, 0.55), "slug": mine}, ST, "long", 0.42, now=T0 + 200)
    assert v.bought == [] and store.logs("skip")[0]["data"]["why"] == "held by hand"
    _enter(s, T0 + 215)
    assert len(v.bought) == 1                                     # every other match trades on
    v.venue_positions = {mine: -3.28, SLUG: 9.0}                  # a surprise where we did trade still stops it
    s._reconcile(T0 + 300)
    s._reconcile(T0 + 361)
    assert SLUG in s.guard.mismatch and mine not in s.guard.mismatch


def test_every_early_sale_gets_its_matchs_result_beside_it(tmp_path):
    s, store, v = make(tmp_path, live=True)

    def sold(slug, side, how, pnl, t=T0):
        pid = store.open_position("live", slug, side, 2.0, 0.40, 0.82, t - 900, raw={"tags": {"dog": True}})
        store.update_position(pid, closed=t, proceeds=0.82 + pnl, pnl=pnl, how=how)
    sold("aec-itfwo-a-b", "long", "exit_half", -0.42)             # sold at half, and it went on to lose
    sold("aec-itfwo-c-d", "short", "exit_half", -0.42)            # sold at half, and it came back to win
    sold("aec-itfwo-e-f", "long", "exit", 0.30)                   # not finished yet
    sold("aec-itfwo-g-h", "long", "settle", -0.82)
    v.settled = {"aec-itfwo-a-b": 0.0, "aec-itfwo-c-d": 0.0}
    asked = []
    real = v.settlement
    v.settlement = lambda slug: asked.append(slug) or real(slug)
    s._finals(T0 + 60)
    s._finals(T0 + 120)
    assert sorted(asked) == ["aec-itfwo-a-b", "aec-itfwo-c-d", "aec-itfwo-e-f"]      # once, then every ten minutes
    r = report(store, "live", 50.0)["sold_early_or_held"]
    assert r["exit_half"] == {"sold": 2, "result_known": 2, "would_have_won": 1, "pnl_as_sold": -0.84,
                              "pnl_if_held": pytest.approx(-0.82 + 1.18)}
    assert r["exit"]["result_known"] == 0 and "settle" not in r
    v.settled["aec-itfwo-e-f"] = 1.0
    s._finals(T0 + 700)
    p = [p for p in store.positions("live") if p["market"] == "aec-itfwo-e-f"][0]
    assert p["raw"]["final"] == 1.0 and p["raw"]["tags"] == {"dog": True} and p["pnl"] == 0.30 and v.bought == []
