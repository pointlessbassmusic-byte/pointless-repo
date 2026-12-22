"""Settlement-lag recorder: ESPN final detection, Kalshi/Polymarket US frames,
fee math, team matching, and the pre-registered moment/verdict logic."""
import json
import sqlite3

import pytest

from src import settlement_lag_recorder as sl


def _espn(state="post", completed=True, home_score="3", away_score="1", hw=True, aw=False, period=3,
          home="TOR", away="WSH", home_name="Toronto Maple Leafs", away_name="Washington Capitals"):
    return {"events": [{"id": "401", "date": "2026-12-22T00:00Z", "competitions": [{
        "status": {"period": period, "displayClock": "0:00",
                   "type": {"state": state, "completed": completed, "name": "STATUS_FINAL"}},
        "competitors": [
            {"homeAway": "home", "score": home_score, "winner": hw,
             "team": {"abbreviation": home, "displayName": home_name}},
            {"homeAway": "away", "score": away_score, "winner": aw,
             "team": {"abbreviation": away, "displayName": away_name}}]}]}]}


def test_espn_final_and_winner():
    g = sl.espn_games(_espn(), "nhl")[0]
    assert g["completed"] and g["winner"] == "Toronto Maple Leafs" and not g["tie"]
    assert g["home"] == "Toronto Maple Leafs" and g["away"] == "Washington Capitals"
    assert sl.is_hot(g)


def test_espn_in_progress_is_not_final_and_hot_only_in_last_period():
    g = sl.espn_games(_espn(state="in", completed=False, hw=None, aw=None, period=2), "nhl")[0]
    assert not g["completed"] and g["winner"] is None and not sl.is_hot(g)
    g = sl.espn_games(_espn(state="in", completed=False, hw=None, aw=None, period=3), "nhl")[0]
    assert sl.is_hot(g)
    g = sl.espn_games(_espn(state="in", completed=False, hw=None, aw=None, period=3), "nba")[0]
    assert not sl.is_hot(g)                       # NBA needs Q4


def test_espn_completed_flag_without_post_state_is_not_final():
    g = sl.espn_games(_espn(state="in", completed=True), "nhl")[0]
    assert not g["completed"]


def test_espn_nfl_tie_has_no_winner():
    g = sl.espn_games(_espn(home="PIT", away="BAL", home_name="Pittsburgh Steelers",
                            away_name="Baltimore Ravens", home_score="13", away_score="13",
                            hw=False, aw=False, period=5), "nfl")[0]
    assert g["completed"] and g["winner"] is None and g["tie"]


def test_espn_abbreviations_map_via_aliases():
    g = sl.espn_games(_espn(home="SA", away="NY", home_name="San Antonio Spurs",
                            away_name="New York Knicks"), "nba")[0]
    assert (g["home"], g["away"]) == ("San Antonio Spurs", "New York Knicks")
    g = sl.espn_games(_espn(home="LAC", away="DEN", home_name="LA Clippers",
                            away_name="Denver Nuggets"), "nba")[0]
    assert g["home"] == "Los Angeles Clippers"


def test_kalshi_yes_ask_is_one_minus_best_no_bid():
    ob = {"orderbook_fp": {"yes_dollars": [["0.9500", "100.00"], ["0.9700", "40.00"]],
                           "no_dollars": [["0.0100", "5000.00"], ["0.0200", "250.00"]]}}
    b = sl.kalshi_book(ob)
    assert b["yes_bid"] == 0.97 and b["yes_bid_size"] == 40.0
    assert b["yes_ask"] == 0.98 and b["yes_ask_size"] == 250.0
    assert not b["empty"]
    e = sl.kalshi_book({"orderbook_fp": {"yes_dollars": [], "no_dollars": []}})
    assert e["empty"] and e["yes_ask"] is None and e["yes_bid"] is None


def test_kalshi_fee_is_ceil_to_cent_per_order():
    assert sl.kalshi_taker_fee(0.98, 1) == 0.01            # 0.00137 -> 1c
    assert sl.kalshi_taker_fee(0.98, 100) == 0.14          # 0.1372 -> 14c
    assert sl.kalshi_taker_fee(0.50, 100) == 1.75
    # one contract at 0.98: 1 - 0.98 - 0.01 = 0.01
    assert sl.kalshi_net(0.98, 1) == pytest.approx(0.01)
    assert sl.kalshi_net(0.98, 100) == pytest.approx(0.02 - 0.0014)
    assert sl.kalshi_net(0.98, 0.5) is None                 # less than one contract shown
    # size is capped at 1000 contracts for the fee
    assert sl.kalshi_net(0.97, 50000) == pytest.approx(0.03 - sl.kalshi_taker_fee(0.97, 1000) / 1000)


def test_pmus_fee_and_net():
    assert sl.pmus_net(0.98) == pytest.approx(0.02 - 0.0695 * 0.98 * 0.02)
    assert sl.pmus_net(0.5) == pytest.approx(0.5 - 0.0695 * 0.25)


def _pm_book(bids, offers, state="MARKET_STATE_OPEN"):
    row = lambda p, q: {"px": {"value": f"{p:.4f}", "currency": "USD"}, "qty": f"{q:.4f}"}  # noqa: E731
    return {"marketData": {"bids": [row(*b) for b in bids], "offers": [row(*o) for o in offers], "state": state}}


def test_pmus_book_and_winner_frame():
    top = sl.pmus_book(_pm_book([(0.02, 500), (0.01, 900)], [(0.04, 30), (0.05, 10)]))
    assert top["yes_bid"] == 0.02 and top["yes_ask"] == 0.04 and top["state"] == "MARKET_STATE_OPEN"
    # winner is the SHORT side (long = loser trades at 0.02/0.04): buy short at 1 - YES bid
    assert sl.pmus_winner_quote(top, winner_is_long=False) == (0.98, 500)
    # winner is the LONG side: the YES offer
    assert sl.pmus_winner_quote(top, winner_is_long=True) == (0.04, 30)
    empty = sl.pmus_book(_pm_book([], [], state="MARKET_STATE_EXPIRED"))
    assert empty["empty"] and sl.pmus_winner_quote(empty, False) == (None, 0.0)


def test_team_matching_kalshi_and_pmus():
    ev = {"markets": [{"ticker": "KXNHLGAME-26DEC21UTAVAN-VAN"}, {"ticker": "KXNHLGAME-26DEC21UTAVAN-UTA"}]}
    assert sl.kalshi_event_teams(ev, "nhl") == {"Vancouver Canucks": "KXNHLGAME-26DEC21UTAVAN-VAN",
                                                 "Utah Mammoth": "KXNHLGAME-26DEC21UTAVAN-UTA"}
    ev = {"markets": [{"ticker": "KXNBAGAME-26DEC21NYKCLE-NYK"}, {"ticker": "KXNBAGAME-26DEC21NYKCLE-XXX"}]}
    assert sl.kalshi_event_teams(ev, "nba") == {}
    m = {"sportsMarketTypeV2": sl.MONEYLINE, "outcomes": json.dumps(["Golden Knights", "Hurricanes"]),
         "marketSides": [{"long": True, "team": {"name": "Vegas Golden Knights", "abbreviation": "veg"}},
                         {"long": False, "team": {"name": "Carolina Hurricanes", "abbreviation": "car"}}]}
    assert sl.pmus_market_teams(m, "nhl") == ("Vegas Golden Knights", "Carolina Hurricanes")
    m_bad = dict(m, outcomes=json.dumps(["Hurricanes", "Golden Knights"]))   # outcomes[0] is not long
    assert sl.pmus_market_teams(m_bad, "nhl") is None
    assert sl.canonical("nba", "Los Angeles") is None        # ambiguous city -> skip
    assert sl.canonical("nfl", "NE Patriots") == "New England Patriots"
    assert sl.canonical("nhl", "Panthers") == "Florida Panthers"
    assert sl.canonical("nfl", "Panthers") == "Carolina Panthers"


def test_t0_needs_an_observed_transition():
    rec = sl.Recorder(":memory:", session=object(), clock=lambda: 0.0, sleep=lambda s: None)
    live = sl.espn_games(_espn(state="in", completed=False, hw=None, aw=None), "nhl")[0]
    final = sl.espn_games(_espn(), "nhl")[0]
    gk = sl.game_key("nhl", final["home"], final["away"])
    rec.conn.execute("INSERT INTO games (gkey, league, espn_id, home, away) VALUES (?,?,?,?,?)",
                     (gk, "nhl", "401", final["home"], final["away"]))
    rec.update_t0(live, 100.0)
    rec.update_t0(final, 115.0)
    assert rec.conn.execute("SELECT t0, winner FROM games").fetchone() == (115.0, "Toronto Maple Leafs")
    # a game already final when first seen is excluded, never given a t0
    rec2 = sl.Recorder(":memory:", session=object(), clock=lambda: 0.0, sleep=lambda s: None)
    rec2.conn.execute("INSERT INTO games (gkey, league, espn_id, home, away) VALUES (?,?,?,?,?)",
                      (gk, "nhl", "401", final["home"], final["away"]))
    rec2.update_t0(final, 115.0)
    assert rec2.conn.execute("SELECT t0, excluded FROM games").fetchone() == (None, "final when first seen")


def _db_with_game(tmp_path):
    db = str(tmp_path / "r.sqlite")
    conn = sqlite3.connect(db)
    conn.executescript(sl.SCHEMA)
    tickers = {"Toronto Maple Leafs": "K-TOR", "Washington Capitals": "K-WSH"}
    conn.execute("INSERT INTO games (gkey, league, espn_id, home, away, start, t0, winner, tie, kalshi_tickers, "
                 "pmus_slug, pmus_long) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                 ("g", "nhl", "1", "Toronto Maple Leafs", "Washington Capitals", 0, 1000.0,
                  "Toronto Maple Leafs", 0, json.dumps(tickers), "pm", "Washington Capitals"))
    for ts, ask, size, status in ((1000, 0.97, 500, "active"), (1035, 0.98, 2000, "active"),
                                  (1125, 0.99, 10, "active"), (1610, None, 0, "closed")):
        conn.execute("INSERT INTO kalshi_snap (ts, gkey, ticker, team, status, yes_ask, yes_ask_size, empty, book) "
                     "VALUES (?,?,?,?,?,?,?,?,?)", (ts, "g", "K-TOR", "Toronto Maple Leafs", status, ask, size,
                                                    int(ask is None), '{"src": "event"}'))
        conn.execute("INSERT INTO kalshi_snap (ts, gkey, ticker, team, status, yes_bid, yes_bid_size, empty, book) "
                     "VALUES (?,?,?,?,?,?,?,?,?)", (ts, "g", "K-WSH", "Washington Capitals", status, 0.01, 5,
                                                    int(ask is None), '{"src": "event"}'))
    # a failed read from the first recorder version (book NULL) is ignored, not read as a halt
    conn.execute("INSERT INTO kalshi_snap (ts, gkey, ticker, team, status, empty) VALUES (?,?,?,?,?,?)",
                 (1031, "g", "K-TOR", "Toronto Maple Leafs", "active", 1))
    # Polymarket US: long = Washington (the LOSER); the winner is bought at 1 - YES bid
    for ts, bid, bsz in ((1000, 0.03, 400), (1031, 0.02, 1000), (1121, 0.01, 50)):
        conn.execute("INSERT INTO pmus_snap (ts, gkey, slug, state, yes_bid, yes_bid_size, yes_ask, yes_ask_size, "
                     "empty) VALUES (?,?,?,?,?,?,?,?,?)", (ts, "g", "pm", "MARKET_STATE_OPEN", bid, bsz, 0.05, 10, 0))
    conn.execute("INSERT INTO settle VALUES (?,?,?,?,?,?)", (2000, "g", "kalshi", "K-TOR", "yes", "{}"))
    conn.execute("INSERT INTO settle VALUES (?,?,?,?,?,?)", (2000, "g", "kalshi", "K-WSH", "no", "{}"))
    conn.execute("INSERT INTO settle VALUES (?,?,?,?,?,?)", (2000, "g", "pmus", "pm", "0", "{}"))
    conn.commit()
    return db


def test_report_moments_frames_and_settlement(tmp_path):
    r = sl.report(_db_with_game(tmp_path))
    obs = {(o["venue"], o["moment"]): o for o in r["observations"]}
    k30 = obs[("kalshi", "+30s")]
    assert k30["ask"] == 0.98 and k30["size"] == 2000 and k30["open"] and sl.qualifies(k30)
    assert obs[("kalshi", "+2m")]["ask"] == 0.99
    assert not obs[("kalshi", "+10m")]["open"] and not sl.qualifies(obs[("kalshi", "+10m")])
    assert obs[("pmus", "+10m")]["missing"]              # last snapshot 1121 is never carried forward
    p30 = obs[("pmus", "+30s")]
    assert p30["ask"] == 0.98 and p30["size"] == 1000 and sl.qualifies(p30)
    assert obs[("pmus", "t0")]["ask"] == 0.97
    s = r["settlement"][0]
    assert s["kalshi"] == "Toronto Maple Leafs" and s["pmus"] == "Toronto Maple Leafs" and s["disagree"] == []
    assert r["verdict"]["kalshi"]["verdict"] == "INCONCLUSIVE"     # one game < 10 observed
    h = r["halts"][0]
    assert h["kalshi_last_open_dt"] == 125 and h["kalshi_halt_dt"] == 610
    assert h["pmus_last_open_dt"] == 121 and h["pmus_halt_dt"] is None
    path = {w["venue"]: w for w in r["winner_ask_path"]}
    assert path["kalshi"]["post_asks"][0] == (0, 0.97, 500)
    assert path["pmus"]["post_asks"][1] == (31, 0.98, 1000)


def test_verdict_rules():
    def obs(venue, n, q):
        out = []
        for i in range(n):
            ok = i < q
            out.append({"venue": venue, "moment": "+30s", "missing": False, "open": True,
                        "ask": 0.97 if ok else 1.0, "usd": 100, "net": 0.02 if ok else -0.01})
        return out
    assert sl.verdict(obs("kalshi", 12, 8) + obs("pmus", 12, 0))["overall"] == "PASS"
    assert sl.verdict(obs("kalshi", 12, 2) + obs("pmus", 11, 1))["overall"] == "FAIL"
    assert sl.verdict(obs("kalshi", 12, 2) + obs("pmus", 9, 0))["overall"] == "INCONCLUSIVE"
    assert sl.verdict(obs("kalshi", 12, 5) + obs("pmus", 12, 0))["overall"] == "INCONCLUSIVE"


def test_trades_after_final_use_the_winner_frame(tmp_path):
    db = _db_with_game(tmp_path)
    conn = sqlite3.connect(db)
    conn.executescript(sl.TRADES_SCHEMA)
    rows = [("a", 990.0, "Toronto Maple Leafs", 0.95, 10), ("b", 1010.0, "Toronto Maple Leafs", 0.99, 5),
            ("c", 1020.0, "Washington Capitals", 0.03, 7)]          # loser at 0.03 = winner at 0.97
    for tid, ts, team, px, n in rows:
        conn.execute("INSERT INTO kalshi_trades VALUES (?,?,?,?,?,?,?,?)", (tid, "g", "K", team, ts, px, n, "yes"))
    conn.commit()
    t = sl.trades_after_final(conn)[0]
    assert t["prints_before_t0_15m"] == 1 and t["prints_after_t0"] == 2
    assert t["contracts_after_t0"] == 12 and t["contracts_after_t0_le98"] == 7
    assert t["min_winner_px_after_t0"] == 0.97 and t["last_print_dt"] == 20.0


def test_kalshi_event_top_treats_zero_and_one_as_no_quote():
    m = {"yes_bid_dollars": "0.9800", "yes_bid_size_fp": "120.00", "yes_ask_dollars": "0.9900",
         "yes_ask_size_fp": "35.50"}
    t = sl.kalshi_event_top(m)
    assert (t["yes_bid"], t["yes_bid_size"], t["yes_ask"], t["yes_ask_size"], t["empty"]) == (0.98, 120.0, 0.99, 35.5, False)
    gone = sl.kalshi_event_top({"yes_bid_dollars": "0.0000", "yes_ask_dollars": "1.0000"})
    assert gone["empty"] and gone["yes_bid"] is None and gone["yes_ask"] is None


def test_winner_filled_when_espn_flags_it_a_poll_after_final():
    rec = sl.Recorder(":memory:", session=object(), clock=lambda: 0.0, sleep=lambda s: None)
    live = sl.espn_games(_espn(state="in", completed=False, hw=None, aw=None), "nhl")[0]
    final_noflag = sl.espn_games(_espn(hw=None, aw=None), "nhl")[0]
    final = sl.espn_games(_espn(), "nhl")[0]
    gk = sl.game_key("nhl", final["home"], final["away"])
    rec.conn.execute("INSERT INTO games (gkey, league, espn_id, home, away) VALUES (?,?,?,?,?)",
                     (gk, "nhl", "401", final["home"], final["away"]))
    rec.update_t0(live, 100.0)
    rec.update_t0(final_noflag, 115.0)
    assert rec.conn.execute("SELECT t0, winner FROM games").fetchone() == (115.0, None)
    rec.update_t0(final, 130.0)
    assert rec.conn.execute("SELECT t0, winner FROM games").fetchone() == (115.0, "Toronto Maple Leafs")
