"""`sportsbot live-report`: everything that holds real money, on one page, with warnings."""
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest

from sportsbot.data.store import Store
from sportsbot.sleeves import live_report as lr
from sportsbot.sleeves.base import SleeveStore

NOW = datetime(2026, 12, 27, 12, 0, tzinfo=timezone.utc).timestamp()      # a Sunday
ROOT = Path(__file__).resolve().parents[1]


def sleeve(tmp_path, name, live=True, looked=NOW - 60, ms=900):
    s = SleeveStore(str(tmp_path / "data" / f"sleeve_{name}.sqlite"))
    s.log("start", ts=NOW - 7200, mode="live" if live else "paper", reason="armed" if live else "not armed")
    if looked:
        s.log("decision", ts=looked, mode="live", action="order")
    for i in range(6):
        bet(s, i, 0.2 if i % 2 else -0.1, ms=ms)
    return s


def bet(s, i, pnl, arm="t967", ms=900, ts=NOW - 5000):
    m, raw = f"m{i}", {"arm": arm, "window_close": ts + 900 * i, "placed_ms": ms}
    s.put_order(client_id=f"c{i}", ts=ts, mode="live", market=m, grp="KXBTC15M", side="yes", purpose="entry", price=0.5, size=1.0,
                filled=1.0, fill_price=0.5, fee=0.0, status="filled", order_id=f"o{i}", raw=raw)
    s.update_position(s.open_position("live", m, "yes", 1.0, 0.5, 0.5, ts, "KXBTC15M", raw), closed=ts + 900, pnl=pnl)
    s.log("book", market=m, ts=ts + 65, yes_bid=0.50, no_bid=0.48)


def refused(s):
    for i in range(5):
        s.put_order(client_id=f"r{i}", ts=NOW - 100 + i, mode="live", market=f"r{i}", grp="KXBTC15M", side="yes", purpose="entry",
                    price=0.5, size=1.0, status="rejected", raw={"arm": "t967", "response": {"error": "400 unknown field"}})


def sport(m, pnl, arm=None):
    m.conn.execute("INSERT INTO bets (ts, market_id, sport, side, pnl, mode, arm) VALUES (?, 'x', 'hockey', 'yes', ?, 'live', ?)",
                   (f"2026-12-26T05:00:{len(m.conn.execute('SELECT id FROM bets').fetchall()):02d}+00:00", pnl, arm))
    m.conn.commit()


@pytest.fixture
def box(tmp_path):
    (tmp_path / "config").mkdir()
    for n in ("crypto15", "pmus15"):
        (tmp_path / "config" / f"sleeve_{n}.yaml").write_text(f"db: data/sleeve_{n}.sqlite\nstop_usd: 50.0\nwide_stop_usd: 17.0\n")
    (tmp_path / "config" / "maker_test.yaml").write_text(
        "risk:\n  count_from: '2026-12-23T04:15:00Z'\n  max_drawdown: 100.0\n  max_drawdown_fraction: 0.5\nallocation: {path: config/a.yaml}\ndata:\n  sqlite_path: data/maker_test.sqlite\n")
    (tmp_path / "config" / "a.yaml").write_text("arms:\n  hockey/underdog/maker: {budget_usd: 5, loss_limit_usd: 10}\n")
    k, p = sleeve(tmp_path, "crypto15"), sleeve(tmp_path, "pmus15")
    m = Store(str(tmp_path / "data" / "maker_test.sqlite"))
    for ts, sport, pnl, mode in (("2026-12-20T00:00:00+00:00", "hockey", -30.0, "live"), ("2026-12-26T00:00:00+00:00", "hockey", 1.5, "live"),
                                 ("2026-12-26T01:00:00+00:00", "soccer", None, "live"), ("2026-12-26T02:00:00+00:00", "soccer", -9.0, "paper")):
        m.conn.execute("INSERT INTO bets (ts, market_id, sport, side, pnl, mode) VALUES (?, 'x', ?, 'yes', ?, ?)", (ts, sport, pnl, mode))
    m.conn.execute("INSERT INTO equity_snapshots (ts, account, equity) VALUES ('2026-12-27T11:58:00+00:00', 'real', 100.0)")
    m.conn.commit()
    return tmp_path, k, p, m


def get(tmp_path, now=NOW):
    return lr.collect(str(tmp_path), now)


def test_three_books_on_one_page_and_nothing_to_warn_of(box):
    r = get(box[0])
    assert r["warnings"] == [] and list(r["books"]) == ["Kalshi coins", "Polymarket coins", "Polymarket sports"]
    k, m = r["books"]["Kalshi coins"], r["books"]["Polymarket sports"]
    assert k["pnl"] == 0.3 and k["filled_24h"] == 6 and k["order_answer_ms"] == 900
    assert k["arms"]["streaks, BTC/ETH/SOL"] == {"orders": 6, "filled": 6, "won": 3, "finished": 6, "pnl": 0.3, "paid_cents": 50, "after_60s_cents": 1.0}
    assert m["pnl"] == 1.5 and m["filled"] == 2 and m["finished"] == 1           # since the fresh start, live bets only
    t = lr.text(r)
    assert "All together $+2.10" in t and "No warnings." in t


@pytest.mark.parametrize("break_it,said", [
    (lambda t, k, p, m: p.log("start", ts=NOW, mode="paper", reason="code changed"), "Polymarket coins: NOT live (code changed)"),
    (lambda t, k, p, m: bet(p, 9, -41.0), "Polymarket coins: down $40.70 of its $50 limit"),
    (lambda t, k, p, m: bet(p, 9, -14.0, arm="wide15"), "outside the BTC/ETH/SOL streaks are down $14.00 of their $17 limit"),
    (lambda t, k, p, m: p.set_kv("stopped", {"at": "2026-12-27T10:00:00Z", "realised_loss": 50.2}), "STOPPED for good at $50.2 lost"),
    (lambda t, k, p, m: p.set_kv("mismatch", "x"), "Polymarket coins: paused"),
    (lambda t, k, p, m: p.set_kv("feed", {"stream": {"connected": False}}), "the live price connection is down"),
    (lambda t, k, p, m: p.set_kv("feed", {"stream": {"connected": True}, "results_wrong": 1, "results_checked": 9}), "1 of 9 published"),
    (lambda t, k, p, m: p.set_kv("own_check:live", {"t967": {"times": 0.5, "pnl": -4, "after_60s_cents": -3}}), "BTC/ETH/SOL cut to half size"),
    (lambda t, k, p, m: [bet(p, 20 + i, 0.0, ms=5015) for i in range(10)], "orders take 5.0 s to be answered"),
    (lambda t, k, p, m: (m.set_kv("kill_switch_tripped", {"reason": "drawdown"})), "Polymarket sports: STOPPED by its loss limit (drawdown)"),
    (lambda t, k, p, m: refused(p), "its last 5 orders were all refused (400 unknown field)"),
    (lambda t, k, p, m: p.set_kv("cash_by_index", {"0": "LOW: under the $9.00 a full window can need"}), "not enough cash"),
    (lambda t, k, p, m: p.log("key_refused", ts=NOW - 60, detail="401"), "refused the key"),
    (lambda t, k, p, m: ([p.conn.execute("DELETE FROM log WHERE kind = 'decision'")] +
                         [p.log("decision", ts=NOW - 60 * i, mode="live", action="no_live_book_in_time") for i in range(6)]),
     "no coin could be judged for an hour (no_live_book_in_time)"),
    (lambda t, k, p, m: m.set_kv("last_cycle:live", {"ts": "2026-12-27T11:59:00+00:00", "blocked": "daily new-risk cap (32.36)"}),
     "Polymarket sports: placing no bets now (daily new-risk cap (32.36))"),
    (lambda t, k, p, m: [sport(m, x) for x in (60.0, -41.0)], "has fallen $41.00 from its best point, of the $50 that stops it"),
    (lambda t, k, p, m: sport(m, -8.5, arm="hockey/underdog/maker"), "hockey/underdog has been down $8.50 of its $10 limit"),
    (lambda t, k, p, m: [sport(m, x, arm="hockey/underdog/maker") for x in (-10.0, 20.0)], "hockey/underdog is stopped for good"),
    (lambda t, k, p, m: [m.conn.execute("INSERT INTO orders (client_id, ts, status) VALUES (?, 't', 'rejected')", (str(i),))
                         for i in range(5)] + [m.conn.commit()], "Polymarket sports: its last 5 orders were all refused"),
    (lambda t, k, p, m: (t / "data" / "KILL_SWITCH").write_text(""), "every bot is halted by hand"),
    (lambda t, k, p, m: (t / "config" / "maker_test.yaml").write_text("data: {sqlite_path: data/none.sqlite}"), "its book could not be read"),
])
def test_what_needs_a_person_is_said(box, break_it, said):
    break_it(*box)
    w = get(box[0])["warnings"]
    assert len(w) == 1 and said in w[0], w


def test_a_bot_that_stopped_looking_is_said_but_not_kalshis_weekly_closing(box):
    w = get(box[0], NOW + 3600)["warnings"]
    assert [x.split(":")[0] for x in w] == ["Kalshi coins", "Polymarket coins", "Polymarket sports"]
    thursday = datetime(2026, 12, 31, 9, 0, tzinfo=timezone.utc).timestamp()
    assert not any(x.startswith("Kalshi") for x in get(box[0], thursday)["warnings"])


def test_a_stop_from_before_the_fresh_start_is_not_news(box):
    box[1].set_kv("stopped", {"at": "2026-12-22T10:00:00Z", "realised_loss": 50.2})
    box[1].set_kv("wide_stopped:live", {"ts": NOW - 5 * 86400, "stop_usd": 17.0})
    box[2].set_kv("wide_stopped:live", {"ts": NOW, "stop_usd": 5.0})                    # hit at a smaller limit, since raised
    box[3].set_kv("kill_switch_tripped", {"at": "2026-12-22T10:00:00+00:00", "reason": "drawdown"})
    f = box[0] / "config" / "sleeve_crypto15.yaml"
    f.write_text(f.read_text() + "count_from: '2026-12-23T04:15:00Z'\n")
    assert get(box[0])["warnings"] == []


def test_it_writes_nothing_into_a_running_bots_book(box):
    before = {f: f.read_bytes() for f in (box[0] / "data").glob("*.sqlite")}
    lr.text(get(box[0]))
    assert before == {f: f.read_bytes() for f in (box[0] / "data").glob("*.sqlite")} and len(before) == 3


def test_the_same_trouble_is_sent_once_and_its_end_too(tmp_path, monkeypatch):
    path, sent = str(tmp_path / "sent.json"), []
    send = lambda t: sent.append(t) or True                                       # noqa: E731
    r = {"warnings": ["down $40.10 of its $50 limit"]}
    lr.notify(r, path, send)
    lr.notify({"warnings": ["down $41.90 of its $50 limit"]}, path, send)
    assert sent == r["warnings"]
    lr.notify({"warnings": []}, path, send)
    assert len(sent) == 2 and "all clear" in sent[1]
    assert "refused" in lr.notify(r, path, lambda t: False) and json.load(open(path)) == []      # tried again next time
    monkeypatch.delenv("SPORTSBOT_DISCORD_WEBHOOK", raising=False)
    assert "OFF" in lr.notify(r, path)


def test_the_box_runs_it_every_quarter_hour_and_it_holds_no_live_switch():
    unit, timer, up = ((ROOT / "deploy" / f).read_text() for f in
                       ("sportsbot-livecheck.service", "sportsbot-livecheck.timer", "update_sportsbot.sh"))
    assert "live-report --notify" in unit and "SPORTSBOT_LIVE" not in unit and "*:10,25,40,55" in timer
    assert "enable -q --now sportsbot-livecheck.timer" in up


def test_it_runs_with_the_hourly_export():
    assert "live-report --notify" in (ROOT / "deploy" / "export_reports.sh").read_text()
    wf = (ROOT / ".github" / "workflows" / "telemetry.yml").read_text()
    assert '"17 * * * *"' in wf and "concurrency:" in wf


def test_the_bets_without_a_gap_have_their_own_line_price_and_warning(box):
    t, k, p, m = box
    f = t / "config" / "sleeve_crypto15.yaml"
    f.write_text(f.read_text() + "lean_series: [KXBTC15M]\nlean_stop_usd: 10.0\n")
    bet(k, 50, -0.5, arm="lean")
    k.set_kv("lean_stopped:live", {"realised_loss": 9.7, "stop_usd": 10.0, "ts": NOW - 100})
    r = get(t)
    a = r["books"]["Kalshi coins"]["arms"]["no streak, no 20c gap"]
    assert (a["filled"], a["finished"], a["won"], a["pnl"], a["paid_cents"]) == (1, 1, 0, -0.5, 50)
    assert any("without a 20c gap are stopped at $9.7 lost" in w for w in r["warnings"])
    assert "paid 50c" in lr.text(r)


def test_the_tracked_groups_are_shown_and_broken_labels_never_cost_the_report(box, monkeypatch):
    from sportsbot.sleeves import bet_groups as bg
    tmp, k, _, _ = box
    w = bg.COUNT_FROM + 9000
    raw = {"arm": "t967", "window_open": w, "window_close": w + 900, "series": "KXBTC15M", "direction": "yes"}
    k.update_position(k.open_position("live", "g", "no", 1.0, 0.5, 0.5, w, "KXBTC15M", raw), closed=w + 900, pnl=0.5)
    monkeypatch.setattr(bg, "_get", lambda *a: (_ for _ in ()).throw(OSError("no route")))
    monkeypatch.setattr(bg.time, "sleep", lambda _: None)
    lr.label_bets(str(tmp))
    assert "1 bets not sorted yet" in lr.text(get(tmp))
    known = bg._open(str(tmp / bg.DB))
    known.execute("INSERT INTO seen VALUES (?, ?, 1)", (f"path:KXBTC15M:{w}", json.dumps(["yes"] * 3)))
    known.commit()
    r = get(tmp)
    assert r["books"]["Kalshi coins"]["groups"]["steady streak"]["since"]["finished"] == 1
    assert "judged" in r["books"]["Kalshi coins"] and "judged" not in r["books"]["Polymarket coins"]      # one venue is judged
    t = lr.text(r)
    assert "steady streak against choppy streak: judged once at 800 bets" in t
    (tmp / bg.DB).write_text("not a database")
    assert get(tmp)["warnings"] == r["warnings"]
