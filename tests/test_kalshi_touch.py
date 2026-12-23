"""Kalshi touch-maker baseline: rest placement on both sides, the
front-of-queue vs strict-through fill bounds, the rail-refused close, and
CLV net of the maker fee."""
from datetime import datetime, timezone

from sportsbot.backtest.kalshi_market import MarketGame
from sportsbot.backtest.kalshi_touch import Print, close_yes, filled, rest_for, run
from sportsbot.core.types import Side

S = 10_000.0


def test_rest_one_tick_under_the_taker_on_its_side():
    assert rest_for(Print(0, 0.55, True)) == (Side.YES, 0.54)
    # a NO taker at YES 0.55 paid 0.45 for NO; the rest is a NO bid at 0.44
    assert rest_for(Print(0, 0.55, False)) == (Side.NO, 0.44)


def test_front_of_queue_fills_at_the_level_strict_needs_a_print_through_it():
    tape = [Print(0, 0.55, True), Print(10, 0.54, False), Print(20, 0.53, False)]
    assert filled(tape, 0, S, Side.YES, 0.54, None, strict=False)
    assert filled(tape, 0, S, Side.YES, 0.54, None, strict=True)        # 0.53 went through
    assert not filled(tape[:2], 0, S, Side.YES, 0.54, None, strict=True)
    assert not filled(tape, 0, S, Side.YES, 0.54, 5.0, strict=False)    # past the deadline
    assert not filled(tape, 0, 10, Side.YES, 0.54, None, strict=False)  # game started
    # NO bid at 0.44 = YES ask at 0.56: met by YES prints at or above it
    up = [Print(0, 0.55, False), Print(5, 0.56, True), Print(6, 0.57, True)]
    assert filled(up, 0, S, Side.NO, 0.44, None, strict=False)
    assert filled(up, 0, S, Side.NO, 0.44, None, strict=True)
    assert not filled(up[:2], 0, S, Side.NO, 0.44, None, strict=True)


def test_close_is_the_last_pre_start_print_refused_at_the_rail():
    tape = [Print(0, 0.50, True), Print(5, 0.60, True), Print(20, 0.99, True)]
    assert close_yes(tape, 10) == 0.60
    assert close_yes(tape, 30) is None


def test_run_scores_fills_against_the_close_net_of_the_fee():
    g = MarketGame(date=datetime(2026, 9, 1, tzinfo=timezone.utc), home="h", away="a",
                   home_ticker="T", close_ts=int(S), home_won=True, start_ts=100)
    tape = [Print(0, 0.55, True), Print(10, 0.54, False), Print(20, 0.53, False),
            Print(30, 0.58, True)]
    res = run([g], {"T": tape}, lambda p, t: 0.001)
    front = res[("rest to start", "front")]
    # three rests fill: the YES bid at 0.54 earns +0.04 to the 0.58 close;
    # the two NO bids (YES asks 0.55 / 0.54) are run over by the rally and
    # lose 0.03 / 0.04 -- adverse selection is in the number
    assert res["prints"] == 4 and front["fill_rate"] == 0.75
    assert abs(front["gross"]["mean"] - (0.04 - 0.03 - 0.04) / 3) < 1e-9
    assert abs(front["net"]["mean"] - (front["gross"]["mean"] - 0.001)) < 1e-12


def test_start_is_the_earlier_of_ticker_and_schedule_and_unmatched_games_drop():
    from sportsbot.backtest.kalshi_touch import anchor_starts

    def g(home, away, ts):
        return MarketGame(date=datetime(2026, 10, 12, tzinfo=timezone.utc), home=home,
                          away=away, home_ticker=home, close_ts=ts + 99_999,
                          home_won=True, start_ts=ts)

    t = 1_791_849_600    # the ticker's 20:00 ET
    sched = [{"pk": 1, "ts": t - 3 * 3600, "home": "milwaukee brewers",
              "away": "los angeles dodgers"}]
    out = anchor_starts([g("milwaukee brewers", "los angeles dodgers", t),
                         g("boston red sox", "chicago cubs", t)], sched)
    assert [(x.home, x.start_ts) for x in out] == [("milwaukee brewers", t - 3 * 3600)]
    # a schedule later than the ticker never moves the anchor later
    late = [{**sched[0], "ts": t + 600}]
    assert anchor_starts([g("milwaukee brewers", "los angeles dodgers", t)], late)[0].start_ts == t


# --- NBA (docs/NBA_TOUCH_PREREG_2026-12-22.md) --------------------------------

def _nba_market(team, result):
    return {"ticker": f"KXNBAGAME-26DEC21INDLAL-{team}", "event_ticker": "KXNBAGAME-26DEC21INDLAL",
            "result": result, "close_time": "2026-12-22T05:25:51Z",
            "occurrence_datetime": "2026-12-22T06:00:00Z"}


class _Client:
    def __init__(self, pages):
        self.pages, self.calls = list(pages), []

    def _request(self, method, url, params=None):
        self.calls.append(dict(params or {}))
        return self.pages.pop(0)


def test_settled_nba_games_resolve_teams_and_take_the_occurrence_start():
    from sportsbot.backtest.kalshi_market import fetch_settled_games

    client = _Client([{"markets": [_nba_market("LAL", "yes"), _nba_market("IND", "no")]}])
    gs = fetch_settled_games(client, "KXNBAGAME")
    assert len(gs) == 1
    g = gs[0]
    assert (g.home, g.away, g.home_ticker, g.home_won) == (
        "Los Angeles Lakers", "Indiana Pacers", "KXNBAGAME-26DEC21INDLAL-LAL", True)
    # occurrence (the scheduled end) minus 3.5 h
    assert g.start_ts == int(datetime(2026, 12, 22, 2, 30, tzinfo=timezone.utc).timestamp())


def test_nba_start_is_the_schedule_tip_even_when_later_than_the_estimate():
    from sportsbot.backtest.kalshi_touch import anchor_on_schedule

    est = int(datetime(2026, 12, 22, 2, 30, tzinfo=timezone.utc).timestamp())
    g = MarketGame(date=datetime(2026, 12, 21, tzinfo=timezone.utc), home="Los Angeles Lakers",
                   away="Indiana Pacers", home_ticker="T", close_ts=est + 9999, home_won=True,
                   start_ts=est)
    other = MarketGame(date=g.date, home="Boston Celtics", away="Miami Heat", home_ticker="U",
                       close_ts=1, home_won=True, start_ts=est)
    sched = [{"pk": "1", "ts": est + 1800, "home": "Los Angeles Lakers", "away": "Indiana Pacers"},
             {"pk": "2", "ts": est + 2 * 86400, "home": "Los Angeles Lakers",
              "away": "Indiana Pacers"}]
    out = anchor_on_schedule([g, other], sched)
    assert [(x.home_ticker, x.start_ts) for x in out] == [("T", est + 1800)]


def test_window_keeps_only_rests_the_live_arm_could_place():
    g = MarketGame(date=datetime(2026, 12, 1, tzinfo=timezone.utc), home="h", away="a",
                   home_ticker="T", close_ts=99_999, home_won=True, start_ts=10_000)
    tape = [Print(1_000, 0.55, True),     # 9,000 s out: outside an 8,000 s window
            Print(5_000, 0.55, True),     # inside
            Print(9_700, 0.54, False),    # 300 s out: inside 10 min, so no rest here
            Print(9_900, 0.58, True)]
    full = run([g], {"T": tape}, lambda p, t: 0.0)
    win = run([g], {"T": tape}, lambda p, t: 0.0, window=(8_000, 600))
    assert full["prints"] == 4 and win["prints"] == 1


def test_windowed_tape_is_fetched_server_side_and_cached_apart(tmp_path, monkeypatch):
    from sportsbot.backtest import kalshi_touch as kt

    monkeypatch.setattr(kt, "TAPE_CACHE", str(tmp_path))
    row = {"yes_price_dollars": "0.55", "taker_side": "yes",
           "created_time": "2026-12-22T01:00:00Z"}
    client = _Client([{"trades": [row], "cursor": ""}])
    tape = kt.fetch_tape(client, "T", min_ts=100, max_ts=200)
    assert len(tape) == 1 and tape[0].taker_yes
    assert client.calls[0]["min_ts"] == 100 and client.calls[0]["max_ts"] == 200
    assert (tmp_path / "T_100_200.json").exists() and not (tmp_path / "T.json").exists()


def test_espn_nicknames_map_to_canonical_full_names():
    from sportsbot.backtest.kalshi_touch import nba_schedule

    class Resp:
        def __init__(self, payload):
            self.payload = payload

        def raise_for_status(self):
            pass

        def json(self):
            return self.payload

    def comp(home, away):
        return {"id": "9", "date": "2026-12-22T03:00Z", "competitions": [{"competitors": [
            {"homeAway": "home", "team": {"name": home}},
            {"homeAway": "away", "team": {"name": away}}]}]}

    class Http:
        def get(self, url, params=None):
            return Resp({"events": [comp("Lakers", "Pacers"), comp("Trail Blazers", "76ers")]})

    d = datetime(2026, 12, 21, tzinfo=timezone.utc)
    out = nba_schedule(d, d, Http())
    assert {(r["home"], r["away"]) for r in out} == {
        ("Los Angeles Lakers", "Indiana Pacers"), ("Portland Trail Blazers", "Philadelphia 76ers")}
    assert out[0]["ts"] == datetime(2026, 12, 22, 3, 0, tzinfo=timezone.utc).timestamp()
