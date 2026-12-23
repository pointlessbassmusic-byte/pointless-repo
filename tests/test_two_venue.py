"""Two-venue scorer (docs/TWO_VENUE_PREREG_2026-12-23.md): pairing, fees, both
bars, consecutive episodes, and that it never reads past the start."""
import importlib.util
import sqlite3
from pathlib import Path

import pytest

from sportsbot.substrate_bridge.queue_study import SCHEMA

_spec = importlib.util.spec_from_file_location(
    "two_venue", Path(__file__).resolve().parents[1] / "scripts" / "two_venue.py")
tv = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tv)


def q(ts, bid, ask, size=100.0):
    return (ts, bid, ask, size, size)


def test_pairs_take_the_nearest_within_a_minute_and_set_aside_far_mids():
    got, aside = tv.pairs([q(1000, .49, .51), q(2000, .49, .51), q(3000, .49, .51)],
                          [q(990, .48, .50), q(1050, .40, .42), q(2061, .49, .51), q(3000, .59, .61)])
    assert [(u[0], k[0]) for u, k in got] == [(1000, 990)] and aside == 1


def test_saving_is_the_us_cost_less_the_cheaper_venue_fees_included():
    long, short = tv.savings(q(0, .49, .51), q(0, .48, .50))
    assert long == pytest.approx((.51 + .0695 * .51 * .49) - (.50 + .07 * .25))
    assert short == 0.0                                    # 0.52 on Kalshi vs 0.51: stay on the US venue
    # a thin Kalshi quote saves nothing once ten shares are required
    assert tv.savings(q(0, .49, .51), q(0, .48, .50, 5), min_qty=10)[0] == 0.0
    assert tv.k_cost_rounded(.50) == pytest.approx(.518)   # 17.5c on ten shares -> 18c


def test_lock_needs_both_fees_covered_and_ten_shares_on_each_leg():
    assert tv.locks(q(0, .48, .50), q(0, .53, .54)) == {}   # 3c gross, about 3.5c of fees
    got = tv.locks(q(0, .48, .50), q(0, .55, .56))
    assert got["us"] == pytest.approx(1 - (.50 + .0695 * .25) - (.45 + .07 * .45 * .55))
    assert set(tv.locks(q(0, .55, .56), q(0, .48, .50))) == {"kalshi"}
    assert tv.locks(q(0, .48, .50), q(0, .55, .56, 9)) == {}


def test_episodes_split_on_gaps_and_flag_a_single_mover():
    flat, up = q(0, .48, .50), (.55, .56)
    k = lambda ts, p=up: q(ts, *p)                          # noqa: E731
    u = lambda ts: q(ts, *flat[1:3])                        # noqa: E731
    prs = [(u(0), k(0, (.49, .51))), (u(30), k(30)), (u(60), k(60)), (u(90), k(90, (.49, .51))), (u(120), k(120)),
           (u(400), k(400))]
    eps = tv.episodes(prs)
    assert [(e["ts"], e["n"], e["moved"]) for e in eps] == [(30, 2, 1), (120, 1, 1), (400, 1, None)]
    assert tv.verdict_b(eps, 14) == ("FAIL", 1)
    assert tv.verdict_b(eps, 1)[0] == "NOT ENOUGH DAYS"
    assert tv.verdict_b(eps[:1] * 14, 14)[0] == "PASS"


def test_a_gap_is_fresh_only_when_the_us_quote_was_read_again():
    """The public US book is a copy up to 30 s old: the same quote 20 s later may
    be the same read; 30 s later, or changed, it cannot be."""
    k = lambda ts: q(ts, .55, .56)                          # noqa: E731
    def fresh(*us):
        (e,) = tv.episodes([(u, k(u[0])) for u in us])
        return e["fresh"]
    assert not fresh(q(0, .48, .50))
    assert not fresh(q(0, .48, .50), q(20, .48, .50))
    assert fresh(q(0, .48, .50), q(30, .48, .50))
    assert fresh(q(0, .48, .50), q(20, .48, .50, 90))
    # a saving gone at the re-read counts as nothing; one with no later read is left out
    prs = [(q(0, .49, .51), q(0, .48, .50)), (q(30, .48, .50), q(30, .48, .50)), (q(400, .49, .51), q(400, .48, .50))]
    assert tv.lasting_savings(prs) == [0.0, 0.0]
    assert tv.lasting_savings([prs[0], (q(20, .49, .51), q(20, .48, .50))]) == []


def test_bar_a_needs_the_games_the_mean_and_the_bound():
    assert tv.verdict_a({i: [.004] for i in range(200)})[0] == "PASS"
    assert tv.verdict_a({i: [.002] for i in range(200)})[0] == "FAIL"
    assert tv.verdict_a({i: [.004] for i in range(199)})[0] == "NOT ENOUGH GAMES"


def test_score_reads_only_the_window_before_the_start_and_the_cut(tmp_path, capsys):
    db = tmp_path / "q.sqlite"
    c = sqlite3.connect(db)
    c.executescript(SCHEMA)
    start = tv.CUT_TS - 1000
    c.execute("INSERT INTO games (game_id, sport, us_slug, us_long, us_short, start_ts, created_ts) "
              "VALUES (1, 'hockey', 's', 'a', 'b', ?, 0)", (start,))
    for ts, kb, ka in ((start - 5 * 3600, .55, .56), (start - 600, .48, .50), (start + 30, .55, .56)):
        for venue, b, a in (("us", .48, .51), ("kalshi", kb, ka)):
            c.execute("INSERT INTO samples (ts, game_id, venue, bid, ask, bid_qty, ask_qty) VALUES (?,1,?,?,?,50,50)",
                      (ts, venue, b, a))
    c.commit()
    r = tv.score(c)
    assert (r["games"], r["pairs"], len(r["eps"]), len(r["eps_all"])) == (1, 1, 0, 1)
    assert set(r["bucket"]) == {"under 1 h", "3-8 h"}
    assert tv.score(c, cut_ts=start - 3600)["games"] == 0
    tv.main([str(db)])
    assert "VERDICT (b): NOT ENOUGH DAYS" in capsys.readouterr().out
