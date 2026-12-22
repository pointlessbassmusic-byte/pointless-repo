"""Table tennis sleeve: the paper book's decisions tick for tick, live entries
only on live prices, and contrarian versions that can never send an order."""
import random
from pathlib import Path

import pytest
import yaml

from sportsbot.sleeves.base import Guard, SleeveStore
from sportsbot.sleeves.run import build, preflight
from sportsbot.sleeves.run import report as run_report
from sportsbot.sleeves.tabletennis import (SHADOW_NAMES, SLUG_RE, TableTennisSleeve, fair, fee, parse_score,
                                           report, solve_p)
from test_sleeve_tennis import FakePMUS, iso  # pytest puts tests/ on the path

T0 = 1_797_900_000
SLUG = "aec-setkameua-id123"


def make(tmp_path, live=False, **cfg):
    store = SleeveStore(str(tmp_path / "data" / "sleeve_tabletennis.sqlite"))
    conf = {"stake_usd": 0.5, "stop_usd": 10.0, **cfg}
    guard = Guard("tabletennis", store, "paper", conf["stop_usd"])
    if live:
        guard.armed, guard.mode = True, "live"
    v = FakePMUS()
    v.store = store
    return TableTennisSleeve(conf, store, v, guard), store, v


def m(score, t):
    return {"lg": "setkameua", "slug": SLUG, "score": score, "state_at": iso(t - 5)}


def see(s, v, t, score, bid, ask, src="live"):
    v.q[SLUG] = {"bid": bid, "ask": ask, "src": src}
    s._one(m(score, t), t)


def stream(seed):
    """Odd seeds: a noisy price around the model. Even seeds: a price that stays 7c cheap for the long
    side after the anchor (the market never pays the model), so the stop and the clock are what sell."""
    rng = random.Random(seed)
    stuck, skill = seed % 2 == 0, (0.51 if seed % 4 else 0.44)
    games, a, b, t, rows = [], 0, 0, T0, []
    while max(sum(x > y for x, y in games), sum(y > x for x, y in games)) < 3:
        score = ", ".join([f"{x}-{y}" for x, y in games] + [f"{a}-{b}"])
        t += 15
        st = parse_score(score)
        mid = min(0.96, max(0.04, fair(0.51, st) + rng.choice([0, 0, 0.03, -0.03, 0.08, -0.08, 0.12, -0.12])))
        half = rng.choice([0.005, 0.01, 0.015, 0.04])
        if stuck:
            mid, half = min(0.96, max(0.04, fair(0.51, st) - (0.07 if len(rows) > 2 else 0))), 0.01
        rows.append({"t": t, "score": score, "bid": round(mid - half, 2), "ask": round(mid + half, 2),
                     "state_at": t - rng.choice([5, 20, 150])})
        for _ in range(rng.choice([0, 1, 1] if stuck else [0, 1, 2, 3])):
            a, b = (a + 1, b) if rng.random() < skill else (a, b + 1)
            if max(a, b) >= 11 and abs(a - b) >= 2:
                games.append((a, b))
                a = b = 0
                break
    return rows


def paper_book(rows):
    """harness/tt_paper.one at c59eea5, with the ledger in memory."""
    M, pos, out = {}, None, []
    for r in rows:
        t, bid, ask, st = r["t"], r["bid"], r["ask"], parse_score(r["score"])
        ok = 0 < ask - bid <= 0.03 + 1e-9
        f = None
        if "p" not in M and ok and 0.10 <= (bid + ask) / 2 <= 0.90:
            M.update(p=solve_p(st, (bid + ask) / 2), pts0=st["ta"] + st["tb"])
        if "p" in M:
            f = fair(M["p"], st)
        want = M.pop("want", None)
        if f is None:
            continue
        if pos:
            lg = pos["side"] == "long"
            value = (bid - fee(bid)) if lg else ((1 - ask) - fee(ask))
            fv = f if lg else 1 - f
            why = ("exit_model" if value >= fv else "exit_stop" if fv <= pos["price"] / 2
                   else "exit_time" if t - pos["t"] >= 480 else None)
            if why:
                out.append((t, why, pos["side"], pos["shares"], round(pos["shares"] * value - pos["cost"], 4)))
                M["exit_t"], pos = t, None
            continue
        mid = (bid + ask) / 2
        if not ok or st["ta"] + st["tb"] - M["pts0"] < 5 or not 0.08 <= mid <= 0.92:
            continue
        if t - r["state_at"] > 120 or t - M.get("exit_t", 0) < 60:
            continue
        side = "long" if f - ask - fee(ask) >= 0.03 else "short" if bid - f - fee(bid) >= 0.03 else None
        if side is None:
            continue
        price = ask if side == "long" else 1 - bid
        if not want or want["side"] != side or price > want["price"] + 1e-9:
            M["want"] = {"side": side, "price": price}
            continue
        n = max(1, int(0.5 // price))
        pos = {"side": side, "shares": n, "price": price, "cost": n * (price + fee(price)), "t": t}
        out.append((t, "enter", side, n, None))
    return out


@pytest.mark.parametrize("seed", range(1, 25))
def test_paper_mode_makes_exactly_the_registered_books_trades(tmp_path, seed):
    s, store, v = make(tmp_path)
    rows = stream(seed)
    for r in rows:
        v.q[SLUG] = {"bid": r["bid"], "ask": r["ask"], "src": "live"}
        s._one({**m(r["score"], r["t"]), "state_at": iso(r["state_at"])}, r["t"])
    got = [(int(e["ts"]), "enter", e["data"]["side"], e["data"]["shares"], None) for e in store.logs("enter")]
    for how in ("exit_model", "exit_stop", "exit_time"):
        got += [(int(e["ts"]), how, e["data"]["side"], int(e["data"]["shares"]), e["data"]["pnl"])
                for e in store.logs(how)]
    want = paper_book(rows)
    assert [g[:4] for g in sorted(got, key=str)] == [w[:4] for w in sorted(want, key=str)]
    for g, w in zip(sorted(got, key=str), sorted(want, key=str)):
        assert w[4] is None or g[4] == pytest.approx(w[4], abs=1e-3)


def test_the_replay_is_not_vacuous_and_reaches_every_exit():
    kinds = [x[1] for seed in range(1, 25) for x in paper_book(stream(seed))]
    assert kinds.count("enter") >= 15 and {"exit_model", "exit_stop", "exit_time"} <= set(kinds)


def test_the_model_reproduces_the_anchor_and_a_match_past_best_of_five_is_left_alone(tmp_path):
    st = parse_score("11-5, 2-4")
    assert fair(solve_p(st, 0.7), st) == pytest.approx(0.7, abs=1e-3)
    assert parse_score("15-13, 11-8, 12-11")["ga"] == 2 and parse_score("x") is None
    s, store, v = make(tmp_path)
    for i in range(3):
        see(s, v, T0 + 15 * i, "11-5, 11-5, 11-5, 3-2", 0.5, 0.52)   # a best of seven
    assert store.positions("paper") == [] and "p" not in s.S["m"][SLUG]


def cheap(s, v, src, t=T0):
    """Anchored at 0.50, then ahead by six points with the price unmoved: two ticks of an edge."""
    see(s, v, t, "0-0", 0.49, 0.51, src)
    see(s, v, t + 15, "6-0", 0.49, 0.51, src)
    see(s, v, t + 30, "6-0", 0.49, 0.51, src)


def test_a_real_entry_needs_the_live_price(tmp_path):
    s, store, v = make(tmp_path, live=True)
    cheap(s, v, "public")
    assert v.bought == [] and report(store, "live", 10.0)["skipped_for_old_price"] == 1
    s, store, v = make(tmp_path / "b", live=True)
    cheap(s, v, "live")
    assert v.bought == [(SLUG, "long", 0.51, 1)]                  # $0.50 flat, at least one share
    assert store.orders("live")[0]["raw"]["signal"]["rule"] == "sdt018"
    see(s, v, T0 + 45, "6-0", 0.97, 0.98, "public")               # an exit never waits for the live price
    assert v.bought[-1][1] == "short" and store.positions("live")[0]["how"] == "exit_model"


def test_ten_dollars_is_the_whole_budget_and_the_size_never_moves(tmp_path):
    s, store, v = make(tmp_path, live=True)
    store.open_position("live", "aec-ttcup-x", "long", 20, 0.485, 9.7, T0, raw={})
    cheap(s, v, "live")
    assert v.bought == [] and store.logs("skip")[0]["data"]["why"] == "no room under the cap"
    for i, bad in enumerate(({"stop_usd": 11.0}, {"stake_usd": 1.0}, {"explore": True}, {"rule": "sdt007"},
                             {"ladder": {"enabled": True, "max_stake": 8.0}})):
        with pytest.raises(ValueError):
            make(tmp_path / str(i), **bad)


def shadow(store, name):
    return store.positions(f"shadow:{name}")


def test_contrarian_versions_follow_the_money_on_paper_and_never_order(tmp_path):
    s, store, v = make(tmp_path, live=True)
    see(s, v, T0, "0-0", 0.49, 0.51)                              # anchored at 0.50
    see(s, v, T0 + 15, "0-0", 0.65, 0.67)                         # +16c, no point played, away from the model
    assert store.logs("jump")[0]["data"]["away"] is True
    see(s, v, T0 + 30, "1-0", 0.66, 0.68)
    assert [len(shadow(store, n)) for n in ("away15_next", "away15", "away10")] == [1, 0, 0]
    see(s, v, T0 + 45, "1-1", 0.68, 0.70)
    p = shadow(store, "away15")[0]
    assert p["side"] == "long" and p["price"] == 0.70 and len(shadow(store, "away10")) == 1
    assert shadow(store, "toward15") == [] and v.bought == [] and store.orders("live") == []
    assert store.open_cost("live") == 0 and s.guard.room(9.99)    # and none of it touches the $10
    v.settled[SLUG] = 1.0
    s._settle_shadows(T0 + 1000)
    r = report(store, "live", 10.0)["contrarian_paper_only"]
    assert set(r) == set(SHADOW_NAMES) and r["away15"]["won"] == 1
    assert r["away15"]["pnl"] == pytest.approx(0.30 - fee(0.70), abs=1e-3) and store.realised_pnl("live") == 0


def test_a_move_toward_the_model_is_the_control_and_a_scored_point_is_no_jump(tmp_path):
    s, store, v = make(tmp_path)
    see(s, v, T0, "0-0", 0.49, 0.51)
    see(s, v, T0 + 15, "4-0", 0.33, 0.35)                         # the score changed: not a jump
    assert store.logs("jump") == []
    see(s, v, T0 + 30, "4-0", 0.52, 0.54)                         # no point, back toward the model
    assert store.logs("jump")[0]["data"]["away"] is False
    see(s, v, T0 + 60, "4-0", 0.52, 0.54)
    assert len(shadow(store, "toward15")) == 1 and shadow(store, "away15") == []


def test_every_normal_entry_has_its_opposite_on_paper(tmp_path):
    s, store, v = make(tmp_path, live=True)
    cheap(s, v, "live")
    p = shadow(store, "inverse")[0]
    assert p["side"] == "short" and p["price"] == pytest.approx(0.51) and len(v.bought) == 1


def test_wiring_config_unit_and_slugs(tmp_path, monkeypatch):
    monkeypatch.delenv("SPORTSBOT_LIVE", raising=False)
    root = Path(__file__).resolve().parents[1]
    cfg = yaml.safe_load((root / "config" / "sleeve_tabletennis.yaml").read_text())
    assert cfg["mode"] == "paper" and cfg["stake_usd"] == 0.5 and cfg["stop_usd"] == 10.0
    cfg.update(db=str(tmp_path / "data" / "sleeve_tabletennis.sqlite"), mode="live")
    p = tmp_path / "c.yaml"
    p.write_text(yaml.safe_dump(cfg))
    s = build("tabletennis", str(p), venue=object())
    assert isinstance(s, TableTennisSleeve) and s.mode == "paper"
    assert run_report("tabletennis", str(p))["contrarian_paper_only"]["away15"]["trades"] == 0
    assert preflight("tabletennis", str(p), offline=True)
    assert "sleeve-run tabletennis\n" in (root / "deploy" / "sportsbot-sleeve-tabletennis.service").read_text()
    assert SLUG_RE.match(SLUG) and not any(SLUG_RE.match(x) for x in ("aec-wtt-a", "aec-ittf-a", "aec-atp-a-b"))
