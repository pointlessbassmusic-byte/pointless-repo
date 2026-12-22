"""Kalshi perps, paper only: the tested rule, honest costs, and no way to send an order."""
from pathlib import Path

import pytest
import yaml

from sportsbot.sleeves import perps
from sportsbot.sleeves.base import SleeveStore
from sportsbot.sleeves.perps import DAY, PerpsSleeve, PerpsVenue, bounce_signal, in_maintenance, report

D0 = 20809 * DAY                                                  # Tuesday 2026-12-22, 00:00 UTC
DOGE, SHIB = "KXDOGEPERP", "KXKSHIBPERP"


def closes(last=(0.90, 0.95, 1.04)):
    """150 quiet days, then a fall and a bounce."""
    c = [1.0]
    for i in range(150):
        c.append(c[-1] * (1.005 if i % 2 else 0.995))
    for f in last:
        c.append(c[-1] * f)
    return c


class Fake:
    def __init__(self, series=None):
        self.c = {"DOGE-USD": series or closes(), "SHIB-USD": closes((1.0, 1.0, 1.0))}
        self.q = {t: {"bid": 0.999, "ask": 1.001} for t in set(perps.TREND) | set(perps.FUNDING) | {DOGE, SHIB}}
        self.f, self.up, self.asked = {}, {}, 0

    def quotes(self, tickers):
        self.asked += 1
        return {t: dict(v) for t, v in self.q.items() if t in tickers}

    def daily_closes(self, coin, now):
        c, today = self.c[coin], int(now // DAY) * DAY
        return [(today - (len(c) - i) * DAY, x) for i, x in enumerate(c)]

    def hourly_closes(self, t, now, hours):
        return [(int(now) - 169 * 3600, 1.0), (int(now) - 60, 1.0 + self.up.get(t, 0.01))]

    def funding(self, t, since, until):
        return [(until - 1 - i, self.f.get(t, 0.0)) for i in range(3)]


def make(tmp_path, v=None, **cfg):
    store = SleeveStore(str(tmp_path / "sleeve_perps.sqlite"))
    return PerpsSleeve({"mode": "paper", "notional_usd": 25.0, **cfg}, store, v or Fake()), store


def bounce(store, **k):
    return store.positions("paper:bounce_short", **k)


def test_the_signal_is_a_strong_day_after_a_weak_three_days_on_its_own_history():
    assert bounce_signal(closes())["fires"]
    assert not bounce_signal(closes((1.0, 1.0, 1.04)))["fires"]   # a strong day alone
    assert not bounce_signal(closes((0.90, 0.95, 0.99)))["fires"]  # still falling
    assert bounce_signal([1.0] * 100) is None                     # not enough history


@pytest.mark.parametrize("ask,days,how,px", [(1.10, 3, "stop", 1.10), (0.79, 3, "target", 0.79), (1.0, 14, "time", 1.0)])
def test_one_short_a_signal_closed_by_stop_target_or_time_after_every_cost(tmp_path, ask, days, how, px):
    v = Fake()
    s, store = make(tmp_path, v)
    s.tick(D0 + 300)
    s.tick(D0 + 360)
    p = bounce(store)
    assert len(p) == 1 and p[0]["side"] == "short" and p[0]["price"] == 0.999 and p[0]["size"] == 25.03
    v.c["DOGE-USD"] = closes((1.0, 1.0, 1.0))
    v.f[DOGE] = 0.0001
    v.q[DOGE] = {"bid": ask - 0.002, "ask": ask}
    s.tick(D0 + days * DAY + 400)
    d = bounce(store)[0]
    want = 25.03 * ((0.999 - px) - perps.TAKER_FEE * (0.999 + px)) + 25.03 * 0.999 * 0.0003     # shorts are paid
    assert d["how"] == how and d["pnl"] == pytest.approx(want, abs=1e-3)


def test_a_second_signal_inside_two_weeks_and_a_late_one_are_not_traded(tmp_path):
    s, store = make(tmp_path)
    s.tick(D0 + 300)
    s.tick(D0 + DAY + 300)
    assert len(bounce(store)) == 1 and "within 14 days" in store.get_kv("signal:DOGE-USD")["result"]
    s2, store2 = make(tmp_path / "late")
    s2.tick(D0 + 5 * 3600)
    assert bounce(store2) == [] and "too late" in store2.get_kv("signal:DOGE-USD")["result"]


def test_maintenance_and_wide_quotes_decide_nothing(tmp_path):
    """Thursday 2026-12-17 09:00Z the DOGE quote showed 6.59 on a 4.56 market."""
    thu = D0 + 2 * DAY + 9 * 3600
    assert in_maintenance(thu) and not in_maintenance(thu + 3 * 3600) and not in_maintenance(thu - DAY)
    s, store = make(tmp_path)
    s.tick(D0 + 300)
    n = s.venue.asked
    s.tick(thu)
    assert s.venue.asked == n
    v = PerpsVenue(http=object())
    v._get = lambda url, params=None: {"markets": [
        {"ticker": "A", "status": "active", "bid": "4.0", "ask": "9.2"}, {"ticker": "B", "status": "active", "bid": "1.000", "ask": "1.001"},
        {"ticker": "C", "status": "active", "bid": None, "ask": "1"}, {"ticker": "E", "status": "inactive", "bid": "1.000", "ask": "1.001"}]}
    assert set(v.quotes(["A", "B", "C", "E"])) == {"B"}


def test_challengers_hold_what_their_rule_says_once_a_day(tmp_path):
    v = Fake()
    v.f = {"KXBTCPERP": 0.0005, "KXETHPERP": -0.0005}
    s, store = make(tmp_path, v)
    s.tick(D0 + 300)
    assert {p["market"]: p["side"] for p in store.positions("paper:funding")} == {"KXBTCPERP": "short", "KXETHPERP": "long"}
    assert {p["side"] for p in store.positions("paper:trend_7d")} == {"long"}
    v.up["KXBTCPERP"], v.f["KXBTCPERP"] = -0.01, 0.0
    s.tick(D0 + 900)
    assert len(store.positions("paper:trend_7d")) == 4            # same day: nothing changes
    s.tick(D0 + DAY + 300)
    btc = [p for p in store.positions("paper:trend_7d") if p["market"] == "KXBTCPERP"]
    assert [(p["side"], p["how"]) for p in btc] == [("long", "flip"), ("short", None)]
    assert [p["how"] for p in store.positions("paper:funding") if p["market"] == "KXBTCPERP"] == ["flat"]
    r = report(store)
    assert r["candidate"] == "bounce_short" and r["rules"]["trend_7d"]["trades"] == 5 and r["marked_at"]


def test_a_failed_read_is_tried_again_and_never_traded_on(tmp_path):
    v = Fake()
    real = v.daily_closes

    def down(*a):
        raise RuntimeError("unread")
    v.daily_closes = down
    s, store = make(tmp_path, v)
    s.tick(D0 + 300)
    assert bounce(store) == [] and "bounce" in store.get_kv("last_error") and store.positions("paper:trend_7d")
    v.daily_closes = lambda c, now: real(c, now)[:-1]             # yesterday's candle is not out yet
    s.tick(D0 + 360)
    assert store.get_kv("signal:DOGE-USD") is None
    v.daily_closes = real
    s.tick(D0 + 420)
    assert len(bounce(store)) == 1


def test_it_cannot_be_live(tmp_path):
    root = Path(__file__).resolve().parents[1]
    with pytest.raises(ValueError, match="paper only"):
        make(tmp_path, mode="live")
    src = (root / "sportsbot" / "sleeves" / "perps.py").read_text()
    assert ".post(" not in src and "/orders" not in src and "sign" not in src.replace("signal", "").replace("assign", "")
    assert yaml.safe_load((root / "config" / "sleeve_perps.yaml").read_text())["mode"] == "paper"
    sh = (root / "deploy" / "golive_sleeve.sh").read_text()
    assert sh.index("perps is PAPER ONLY") < sh.index("cp config/sleeve_$N.yaml $C\n")
