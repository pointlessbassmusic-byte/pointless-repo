"""The one registered read of T-967: our rows into Mandel's scorer, amendment 4, once, and nothing private printed."""
import json
from datetime import datetime, timezone

import pytest

from sportsbot.sleeves import fill_read as fr
from sportsbot.sleeves import t967_read as t9
from sportsbot.sleeves.base import SleeveStore

BASE = 1797897600 - 1797897600 % 900
COINS = ("KXBTC15M", "KXETH15M", "KXSOL15M")


def iso(t):
    return datetime.fromtimestamp(t, timezone.utc).isoformat().replace("+00:00", "Z")


class Kalshi:
    """Kalshi's own fills, two parts an order, in pages."""
    def __init__(self):
        self.fills, self.asked = [], []

    def __call__(self, method, path, params=None):
        assert (method, path) == ("GET", "/portfolio/fills")
        self.asked.append(dict(params))
        i = int(params.get("cursor") or 0)
        return {"fills": self.fills[i:i + 100], "cursor": str(i + 100) if i + 100 < len(self.fills) else ""}


def book(tmp_path, n=150, move=lambda i: 0.02 + 0.01 * (i % 2), size=lambda i: 6.0, extra=()):
    """`n` filled orders of the registered arm (three coins a window), with other arms and paper beside them."""
    path = str(tmp_path / "sleeve_crypto15.sqlite")
    store, k = SleeveStore(path), Kalshi()
    store.log("start", ts=BASE - 100, mode="live", stake=3.0)
    for i in range(n):
        w = BASE + 900 * (i // 3)
        ser, side = COINS[i % 3], ("yes", "no")[i % 2]
        mkt, t = f"{ser}-{w}", w + 12.0
        won = i % 4 < 2
        res = side if won else {"yes": "no", "no": "yes"}[side]
        raw = {"arm": "t967", "streak": 3 + i % 3, "window_open": w, "window_close": w + 900}
        store.put_order(client_id=f"c-{mkt}", ts=w + 8.0, mode="live", market=mkt, grp=ser, side=side, purpose="entry",
                        price=0.50, size=size(i), filled=size(i), fill_price=0.50, status="filled", order_id=f"SECRET{i}", raw=raw)
        store.open_position("live", mkt, side, size(i), 0.50, 0.5 * size(i), t, grp=ser, raw=raw)
        store.update_position(i + 1, closed=w + 905, pnl=1.0, how=f"settled {res}", raw={**raw, "final": res})
        for j, part in enumerate((1.0, size(i) - 1.0)):
            k.fills.append({"fill_id": f"f{i}-{j}", "order_id": f"SECRET{i}", "count_fp": f"{part:.2f}",
                            "created_time": iso(t + j), "fee_cost": "0.0000"})
        for rel, m in ((5, 0.0), (60, move(i)), (300, 0.3 if won else -0.3)):
            mid = 0.50 + m if side == "yes" else 0.50 - m
            store.log("book", market=mkt, ts=t + rel + 0.2, yes_bid=round(mid - 0.005, 4), no_bid=round(1 - mid - 0.005, 4))
    for j, (arm, mode) in enumerate((("wide15", "live"), ("breakaway", "live"), ("t967", "paper"))):
        store.put_order(client_id=f"x{j}", ts=BASE + 9, mode=mode, market=f"KXBNB15M-{j}", grp="KXBNB15M", side="yes", purpose="entry",
                        price=0.5, size=1, filled=1, fill_price=0.5, status="filled", order_id=f"OTHER{j}", raw={"arm": arm, "streak": 1})
    store.put_order(client_id="late", ts=BASE + 9, mode="live", market="KXBTC15M-none", grp="KXBTC15M", side="yes", purpose="entry",
                    price=0.5, size=1, status="done", order_id="SECRETx", raw={"arm": "t967", "streak": 3, "window_close": BASE + 900})
    return path, k


def take(path, k, tmp_path):
    return t9.take(path, k, str(tmp_path / "read.json"), sleep=lambda s: None)


def test_a_pass_is_read_once_from_the_venues_record_and_kept(tmp_path):
    path, k = book(tmp_path)
    got = take(path, k, tmp_path)
    assert (got["verdict"], got["scorer_verdict"], got["amendment_4"]["passes"]) == ("PASS", "PASS", True)
    first = got["first"]
    assert first["filled_orders"] == 150 and first["contracts"] == 900 and first["clusters"] == 50
    assert first["fill_times_from_the_venue"] == 150 and first["unmarked_60s"] == 0
    assert first["markout_60s_c"]["mean"] == pytest.approx(2.5) and first["settle_profit_c"]["floor_ok"]
    assert got["amendment_4"]["markout_60s_per_fill_c"]["marks_as_given"]["mean"] == pytest.approx(2.5)
    assert len(k.asked) == 3 and first["fill_share"]["ended_orders"] == 151
    assert "SECRET" not in json.dumps(got) and "OTHER" not in json.dumps(got)          # the server's reports are public
    kept = tmp_path / "read.json"
    assert "SECRET0" in kept.read_text() and oct(kept.stat().st_mode & 0o777) == "0o600"

    def never(*a, **kw):
        raise AssertionError("a second read")
    again = t9.take(path, never, str(kept))
    assert again["verdict"] == "PASS" and "recorded" in again
    # the kept file is one Mandel's scorer accepts as the frozen list
    saved = json.loads(kept.read_text())
    assert fr.read(saved["rows"], frozen=saved["frozen"])["verdict"] == "PASS"


def test_nothing_but_the_count_before_150_and_no_venue_read(tmp_path):
    path, k = book(tmp_path, n=149)
    assert take(path, k, tmp_path) == {"verdict": None, "filled_orders": 149, "needed": 150}
    assert not k.asked and not (tmp_path / "read.json").exists()


def test_a_mean_carried_by_a_few_big_bets_fails_amendment_4(tmp_path):
    """Per contract it passes; with every fill counted once it does not."""
    big = lambda i: i % 3 == 0                                                       # noqa: E731
    path, k = book(tmp_path, move=lambda i: 0.05 + 0.01 * (i % 2) if big(i) else -0.03, size=lambda i: 15.0 if big(i) else 6.0)
    got = take(path, k, tmp_path)
    assert (got["scorer_verdict"], got["amendment_4"]["passes"], got["verdict"]) == ("PASS", False, "FAIL")
    a = got["amendment_4"]
    assert a["multiplied_size"]["fills"] == 50 and a["normal_size"]["fills"] == 100
    assert a["multiplied_size"]["markout_60s_per_fill_c"]["mean"] > 0 > a["normal_size"]["markout_60s_per_fill_c"]["mean"]


def test_a_losing_markout_fails(tmp_path):
    path, k = book(tmp_path, move=lambda i: -0.01 + 0.005 * (i % 2))
    got = take(path, k, tmp_path)
    assert got["verdict"] == got["scorer_verdict"] == "FAIL" and (tmp_path / "read.json").exists()


@pytest.mark.parametrize("damage, reason", [
    ("missing", "fee_unreadable"), ("size", "fill_size_unreadable")])
def test_a_fill_the_venue_does_not_confirm_blocks_the_verdict_and_nothing_is_kept(tmp_path, damage, reason):
    path, k = book(tmp_path)
    if damage == "missing":
        k.fills = [f for f in k.fills if f["order_id"] != "SECRET7"]
    else:
        k.fills[0]["count_fp"] = "9.00"
    got = take(path, k, tmp_path)
    assert got["verdict"] is None and reason in got["blocks"]
    assert not (tmp_path / "read.json").exists()                                     # it is tried again at the next report


def test_an_unreadable_venue_answer_raises_and_no_key_says_so(tmp_path):
    path, k = book(tmp_path)
    del k.fills[3]["fee_cost"]
    with pytest.raises(KeyError):
        take(path, k, tmp_path)
    assert "no Kalshi key" in t9.take(path, None, str(tmp_path / "read.json"))["why"]


def test_the_live_database_is_opened_read_only(tmp_path):
    import sqlite3
    path, _ = book(tmp_path, n=1)
    with pytest.raises(sqlite3.OperationalError):
        t9._db(path).execute("DELETE FROM orders")
