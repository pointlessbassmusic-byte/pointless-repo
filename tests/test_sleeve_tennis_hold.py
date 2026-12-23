"""Registration 4 of the tennis sleeve: the price-and-serve model (SDT-027),
every bet held to the end, and the operator's own sale."""
import json
import random
from math import exp, log

import pytest
from test_sleeve_tennis import SLUG, T0, FakePMUS, iso, play

from sportsbot.sleeves import serve_model as sm
from sportsbot.sleeves.base import Guard, SleeveStore
from sportsbot.sleeves.tennis import TennisSleeve, evidence, parse_score, report

# ---------------------------------------- harness/serve_state.py at 43b8bdf, copied: the reference
MIN_GAMES, PER_MATCH, FEE, EDGE = 4, 22.0, 0.0695, 0.03
RANK = {"0": 0, "15": 1, "30": 2, "40": 3, "A": 4, "AD": 4}


def lg(p):
    return log(p / (1 - p))


def sig(z):
    return 1 / (1 + exp(-z))


def points(v: list) -> list:
    """Per tick: running counts for the long side (a) and the other (b). A game's last point goes to its winner."""
    c = {"sa": 0, "sna": 0, "sb": 0, "snb": 0, "ba": 0, "bb": 0}      # points won / played on own serve; break points won by a, by b
    out, prev = [], None
    for r in v:
        s, srv = str(r.get("score") or ""), r.get("srv_a")
        st = parse_score(s)
        if st is None or srv is None:
            out.append(None)
            continue
        part = s.split(",")[-1]
        p = part.partition(":")[2].strip().upper() or "0-0"
        a, _, b = p.partition("-")
        k = (RANK.get(a), RANK.get(b)) if not (st["games_a"] == 6 and st["games_b"] == 6) else (None, None)
        if prev and None not in prev["k"]:
            won = None
            if st["done"] == prev["st"]["done"] and None not in k:
                da, db = k[0] - prev["k"][0], k[1] - prev["k"][1]
                won = [True] * da + [False] * db if da >= 0 and db >= 0 else [da > 0 or db < 0] if abs(da) + abs(db) == 1 else None
            elif st["done"] == prev["st"]["done"] + 1:
                ga = prev["st"]["games_a"], prev["st"]["games_b"], prev["st"]["sets_a"], prev["st"]["sets_b"]
                a_won = st["games_a"] > ga[0] or st["sets_a"] > ga[2]
                lead, trail = prev["k"] if a_won else prev["k"][::-1]
                won = [a_won] * max(1, (4 if trail < 3 else 5) - lead) if lead >= trail else [a_won]
            pa, pb = prev["k"]
            for w in won or []:
                server_a = prev["srv"]
                c["sna" if server_a else "snb"] += 1
                c["sa" if server_a else "sb"] += w == server_a
                rec, sv = (pb, pa) if server_a else (pa, pb)
                if rec >= 3 and rec > sv:                                  # break point
                    c["ba" if w else "bb"] += 1
                pa, pb = pa + w, pb + (not w)
        out.append({**c, "st": st, "srv": srv})
        prev = {"k": k, "st": st, "srv": srv}
    return out


def features(c: dict, m: float, m0: float) -> list:
    """For the long side; each changes sign when the sides are swapped."""
    left = min(1.0, max(0.1, 1 - c["st"]["done"] / PER_MATCH))
    def sh(w, n):
        return (w + 20 * 0.58) / (n + 20)

    n = c["ba"] + c["bb"]
    return [lg(m), (sh(c["sa"], c["sna"]) - sh(c["sb"], c["snb"])) * 10 * left, (c["ba"] - c["bb"]) / (n + 6),
            lg(m) - lg(m0), (1 if c["srv"] else -1) * (1 - left)]


def snapshots(v: list) -> list:
    """(tick index, counts) at the first tick after each completed game, from the fourth on."""
    out, last = [], None
    for i, c in enumerate(points(v)):
        if c is None:
            continue
        d = c["st"]["done"]
        if last is not None and d > last and d >= MIN_GAMES and max(c["st"]["sets_a"], c["st"]["sets_b"]) < 2:
            out.append((i, c))
        last = d if last is None else max(last, d)
    return out


def trade(b, x, q, edge=EDGE):
    """('long'|'short', ask, fair) if the model clears the ask and the fee by the edge."""
    f = sig(sum(u * w for u, w in zip(b, x)))
    for side, a, p in (("long", q[0], f), ("short", q[1], 1 - f)):
        if 0.08 <= a <= 0.92 and q[0] + q[1] <= 1.03 + 1e-9 and p - a - FEE * a * (1 - a) >= edge:
            return side, a, p
    return None


# ------------------------------------------------------------------ helpers
CFG = {"rule": "sdt027", "hold": True, "stake_usd": 1.0, "stop_usd": 50.0, "explore": True, "minimum_only": ["utr"],
       "ladder": {"enabled": True, "max_stake": 8.0}}


def make(tmp_path, live=True, **kw):
    store = SleeveStore(str(tmp_path / "data" / "sleeve_tennis.sqlite"))
    guard = Guard("tennis", store, "paper", 50.0)
    if live:
        guard.armed, guard.mode = True, "live"
    v = FakePMUS()
    v.store = store
    s = TennisSleeve({**CFG, **kw}, store, v, guard)
    s.sleep = lambda x: None
    return s, store, v


def feed(s, v, score, t, bid, ask, srv=True, lg_="itfwo", slug=SLUG):
    v.live = [{"lg": lg_, "slug": slug, "score": score, "srv_a": srv, "state_at": iso(t - 5), "live": True,
               "ended": False, "closed": False}]
    v.q[slug] = {"bid": bid, "ask": ask}
    s.tick(t)


def favourite(s, v, upto=4, bid=0.74, ask=0.75, lg_="itfwo", slug=SLUG, t=T0):
    """A match whose long side is a steady favourite: looks fall due from game 4 on."""
    for g in range(upto + 1):
        feed(s, v, f"{g}-0:0-0", t + 60 * g, bid, ask, srv=g % 2 == 0, lg_=lg_, slug=slug)
    return t + 60 * upto


def bets(store, purpose="entry"):
    return [o for o in store.orders("live", "filled") if o["purpose"] == purpose]


# ------------------------------------------------------------------ the model
@pytest.mark.parametrize("seed", range(12))
def test_the_model_counts_and_prices_exactly_as_the_registered_code(seed):
    rng = random.Random(seed)
    rows = [{"score": sc, "srv_a": None if rng.random() < 0.02 else srv, "t": T0 + 15 * i}
            for i, (sc, srv) in enumerate(play(seed)) if rng.random() > 0.15]        # points missed between ticks
    want, looks = points(rows), dict(snapshots(rows))
    S, due = {}, []
    for i, r in enumerate(rows):
        bid = round(rng.uniform(0.2, 0.75), 2)
        ask = round(bid + rng.choice([0.01, 0.02, 0.03]), 2)
        st = parse_score(r["score"])
        before = S.get("look")
        sm.see(S, r["score"], st, r["srv_a"], bid, ask, r["t"])
        if S.get("look") and S["look"] != before:
            due.append(i)
        if want[i] is None:
            continue
        assert S["c"] == {k: want[i][k] for k in sm.COUNTS}
        mid = (bid + ask) / 2
        x = features(want[i], mid, S["mid0"])
        assert sm.value(S, bid, ask) == pytest.approx(sig(sum(a * b for a, b in zip(sm.COEF, x))), abs=1e-12)
        ref, got = trade(sm.COEF, x, (ask, round(1 - bid, 4))), sm.trade(S, bid, ask)
        assert (ref is None) == (got is None)
        if ref:
            assert got[0] == ref[0] and got[1:] == pytest.approx(ref[1:], abs=1e-9)
        S = json.loads(json.dumps(S))                                                # a restart keeps everything
    assert due == sorted(looks)


def test_the_two_sides_mirror_each_other():
    st = parse_score("4-2:0-0")
    a, b = {}, {}
    sm.see(a, "0-0:0-0", parse_score("0-0:0-0"), True, 0.60, 0.62, T0)
    sm.see(b, "0-0:0-0", parse_score("0-0:0-0"), False, 0.38, 0.40, T0)
    sm.see(a, "4-2:0-0", st, True, 0.70, 0.71, T0 + 60)
    sm.see(b, "2-4:0-0", parse_score("2-4:0-0"), False, 0.29, 0.30, T0 + 60)
    assert sm.value(a, 0.70, 0.71) == pytest.approx(1 - sm.value(b, 0.29, 0.30))


# ------------------------------------------------------------------ entries
def test_it_buys_after_the_fourth_game_on_the_live_price_and_once_a_match(tmp_path):
    s, store, v = make(tmp_path)
    t = favourite(s, v, 3)
    assert not v.bought                                                              # three games: no look yet
    t = favourite(s, v, 4)
    assert v.bought == [(SLUG, "long", 0.75, 1)]
    o = bets(store)[0]
    assert o["raw"]["signal"]["rule"] == "sdt027" and o["raw"]["signal"]["fair"] > 0.75 + 0.03
    for g in range(5, 7):
        feed(s, v, f"{g}-0:0-0" if g < 6 else "6-0, 0-0:0-0", t + 60 * g, 0.74, 0.75)
    assert len(v.bought) == 1


def test_the_price_is_tested_again_and_a_bargain_that_went_is_not_bought(tmp_path):
    for i, (bid2, ask2) in enumerate([(0.50, 0.51), (0.74, 0.79), (None, None)]):     # fell to a fair price, too wide, gone
        s, store, v = make(tmp_path / str(i))
        favourite(s, v, 3)
        v.q2 = [{"bid": 0.74, "ask": 0.75}, {"bid": bid2, "ask": ask2}]
        feed(s, v, "4-0:0-0", T0 + 240, 0.74, 0.75)
        assert not v.bought and store.logs("miss")[-1]["data"]["why"] == "no longer cheap"


def test_a_match_joined_late_or_priced_from_the_old_copy_is_not_bet_by_the_rule(tmp_path):
    s, store, v = make(tmp_path / "late")
    for g in range(3, 7):
        feed(s, v, f"{g}-0:0-0" if g < 6 else "6-0, 0-0:0-0", T0 + 60 * g, 0.74, 0.75)
    assert not bets(store)
    s, store, v = make(tmp_path / "old")
    v.bbo = lambda slug: {"bid": 0.74, "ask": 0.75, "src": "public"}
    favourite(s, v, 5)
    assert not v.bought


def test_utr_gets_the_one_share_order_only(tmp_path):
    s, store, v = make(tmp_path)
    slug = "aec-utr-aaa-bbb-2026-12-22"
    t = favourite(s, v, 5, lg_="utr", slug=slug)
    assert not v.bought
    feed(s, v, "6-0, 0-0:0-0", t + 60, 0.74, 0.75, lg_="utr", slug=slug)
    assert len(bets(store, "explore")) == 1 and v.bought[0][3] == 1 and not bets(store)


def test_no_match_is_skipped_the_one_share_order_comes_three_games_into_set_two(tmp_path):
    s, store, v = make(tmp_path)
    for i, sc in enumerate(["0-0:0-0", "1-0:0-0", "6-4, 0-0:0-0", "6-4, 1-1:0-0"]):
        feed(s, v, sc, T0 + 60 * i, 0.49, 0.50)
    assert not v.bought
    feed(s, v, "6-4, 2-1:0-0", T0 + 300, 0.49, 0.50)
    assert len(bets(store, "explore")) == 1
    feed(s, v, "6-4, 3-1:0-0", T0 + 360, 0.79, 0.80)                                 # the match has had its bet
    assert len(v.bought) == 1


# ------------------------------------------------------------------ holding
def test_nothing_sells_but_the_operator(tmp_path):
    s, store, v = make(tmp_path)
    t = favourite(s, v)
    for i, bid in enumerate((0.60, 0.37, 0.10, 0.05, 0.95)):                         # past half, and past any model exit
        feed(s, v, "5-0:0-0", t + 60 * (i + 1), bid, bid + 0.01)
    assert len(v.bought) == 1 and store.positions("live", open_only=True)
    v.live = []
    v.settled[SLUG] = 1.0
    s.tick(t + 900)
    p = store.positions("live")[0]
    assert p["how"] == "settle" and p["pnl"] == pytest.approx(1 - 0.75 - 0.01)


def test_the_operators_request_sells_on_a_live_two_sided_book_and_never_re_enters(tmp_path, monkeypatch):
    from sportsbot.sleeves import run
    s, store, v = make(tmp_path)
    t = favourite(s, v)
    cfg = tmp_path / "c.yaml"
    cfg.write_text(f"mode: paper\ndb: {store.path}\n")
    held, asked = run.ask_to_sell("tennis", None, str(cfg))
    assert len(held) == 1 and asked is None
    with pytest.raises(ValueError):
        run.ask_to_sell("tennis", "nobody", str(cfg))
    assert run.ask_to_sell("tennis", "AAA", str(cfg))[1] == SLUG
    feed(s, v, "4-0:15-0", t + 15, 0.40, 0.80)                                       # nobody is really buying: wait
    assert len(v.bought) == 1
    feed(s, v, "4-0:30-0", t + 30, 0.60, 0.62)
    assert v.bought[1] == (SLUG, "short", 0.40, 1.0)
    p = store.positions("live")[0]
    assert p["how"] == "manual" and p["closed"]
    favourite(s, v, 5, t=t + 100)
    assert len(v.bought) == 2                                                        # never bet on again


def test_a_sale_in_the_app_is_followed_and_does_not_stop_the_bot(tmp_path):
    s, store, v = make(tmp_path)
    t = favourite(s, v)
    v.own_view = True
    v.venue_positions = {}                                                           # sold by hand
    feed(s, v, "4-0:15-0", t + 61, 0.60, 0.62)
    assert store.positions("live", open_only=True)                                   # one read proves nothing
    feed(s, v, "4-0:30-0", t + 122, 0.60, 0.62)
    p = store.positions("live")[0]
    assert p["how"] == "manual_app" and p["pnl"] == pytest.approx(0.60 - 0.0695 * 0.24 - 0.76) and p["raw"]["estimated"]
    feed(s, v, "4-0:40-0", t + 183, 0.60, 0.62)
    assert s.guard.mismatch is None and s.guard.blocked() is None


def test_a_position_the_venue_cleared_at_the_end_is_not_taken_for_a_sale(tmp_path):
    s, store, v = make(tmp_path)
    t = favourite(s, v)
    v.own_view = True
    for i in range(4):                                                               # won, priced at the rail, still listed
        feed(s, v, "6-0, 5-0:40-0", t + 61 * (i + 1), 0.98, 0.99)
    assert store.positions("live", open_only=True)


# ------------------------------------------------------------------ sizing and reports
def test_the_ladder_reads_only_this_rules_finished_bets(tmp_path):
    s, store, _ = make(tmp_path)

    def bet(i, rule, how, pnl, **raw):
        cid = f"{rule}{i}"
        store.put_order(client_id=cid, ts=T0 + i, mode="live", market=f"m{cid}", side="long", purpose="entry", price=0.75,
                        size=1, filled=1, fill_price=0.75, fee=0.01, status="filled", raw={"signal": {"rule": rule}})
        pid = store.open_position("live", f"m{cid}", "long", 1, 0.75, 0.76, T0 + i, raw={"client_id": cid, **raw})
        if how:
            store.update_position(pid, closed=T0 + i + 1, proceeds=0, pnl=pnl, how=how)

    for i in range(5):
        bet(i, "sdt007", "exit_half", -0.4)
    bet(1, "sdt027", "settle", 0.24)
    bet(2, "sdt027", "manual", -0.30, final=1.0)                                     # sold by hand, would have won
    bet(3, "sdt027", "manual", -0.30)                                                # result not known yet
    bet(4, "sdt027", None, 0)
    ev = evidence(store, "live", rule="sdt027")
    assert ev["n_clv"] == 2 and ev["mean_clv"] == pytest.approx(0.24)
    assert s.bet_size(T0)[0] == 1.0 and s.bet_size(T0)[1] == "base"
    r = report(store, "live", 50.0, CFG)
    assert r["graded_fills"] == 2 and r["result_per_share_held"] == 0.24
    assert r["by_rule"]["sdt007"] == {"filled": 5, "finished": 5, "pnl": -2.0} and r["by_rule"]["sdt027"]["finished"] == 3


def test_the_tracked_config_is_this_registration_and_contradictions_are_refused(tmp_path):
    from sportsbot.sleeves.base import load_sleeve_config
    cfg = load_sleeve_config("config/sleeve_tennis.yaml")
    assert (cfg["mode"], cfg["rule"], cfg["hold"], cfg["half_stop"], cfg["minimum_only"]) == ("paper", "sdt027", True, False, ["utr"])
    assert (cfg["stake_usd"], cfg["stop_usd"], cfg["ladder"]["max_stake"]) == (1.0, 50.0, 8.0)
    with pytest.raises(ValueError):
        make(tmp_path / "a", half_stop=True)
    with pytest.raises(ValueError):
        make(tmp_path / "b", hold=False)
