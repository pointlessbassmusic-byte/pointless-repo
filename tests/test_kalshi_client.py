"""Kalshi client audit regressions: orders reconciliation and retry
semantics. Each test pins a defect found by auditing the client against
the live 2026 API surface."""

import httpx
import pytest

from sportsbot.core.types import OrderStatus, Side
from sportsbot.exchanges.kalshi import KalshiClient, KalshiClientError

# ---------------------------------------------------------------------------
# Audit: orders / retry semantics
# ---------------------------------------------------------------------------
class _FakeOrdersClient(KalshiClient):
    """KalshiClient with the network replaced by a canned payload."""

    def __init__(self, payload):
        super().__init__(api_key_id="k", env="prod")
        self._payload = payload

    def _request(self, *a, **kw):
        return self._payload


def test_open_orders_report_fills_so_the_executor_can_book_them():
    """A resting order that partially filled must come back with
    `filled` set. The executor books a maker fill only when the venue
    reports more filled than it already knows, so a hardcoded 0.0 leaves
    live exposure untracked."""
    c = _FakeOrdersClient({"orders": [{
        "order_id": "o1", "client_order_id": "c1", "ticker": "KXMLBGAME-X",
        "side": "bid", "initial_count_fp": "10.00",
        "remaining_count_fp": "4.00", "yes_price_dollars": "0.4300",
    }]})
    o = c.get_open_orders()[0]
    assert o.size == 10.0
    assert o.filled == 6.0
    assert o.status is OrderStatus.PARTIAL
    assert o.side is Side.YES
    assert o.price == 0.43


def test_open_orders_do_not_invert_the_side_on_a_yes_no_payload():
    """`side` is "bid"/"ask" under Create Order V2, but a payload that
    names the outcome directly must not fall through the bid/ask branch
    and come back as the opposite contract."""
    c = _FakeOrdersClient({"orders": [
        {"order_id": "a", "ticker": "T", "side": "yes", "fill_count_fp": "1.00"},
        {"order_id": "b", "ticker": "T", "side": "no", "fill_count_fp": "1.00"},
        {"order_id": "c", "ticker": "T", "side": "ask", "no_price_dollars": "0.3000"},
    ]})
    a, b, cc = c.get_open_orders()
    assert a.side is Side.YES
    assert b.side is Side.NO
    assert cc.side is Side.NO and cc.price == 0.30


def test_open_orders_warn_rather_than_report_a_silent_zero_fill(caplog):
    c = _FakeOrdersClient({"orders": [{"order_id": "o", "ticker": "T", "side": "bid"}]})
    with caplog.at_level("WARNING"):
        o = c.get_open_orders()[0]
    assert o.filled == 0.0
    assert "cannot be reconciled" in caplog.text


def test_client_errors_are_not_retried():
    """A 404 for a settled ticker is an answer, not a transient failure.
    Retrying it five times with backoff stalls the settlement pass."""
    calls = []

    class C(KalshiClient):
        def _request_once(self, method, path, **kw):
            calls.append(path)
            req = httpx.Request(method, "https://x/y")
            resp = httpx.Response(404, request=req, text="not found")
            raise KalshiClientError("404", request=req, response=resp)

    c = C(env="prod")
    with pytest.raises(KalshiClientError):
        c._request("GET", "/trade-api/v2/markets/GONE")
    assert len(calls) == 1
    assert c.get_resolution("GONE") is None


def test_rate_limits_are_still_retried():
    calls = []

    class C(KalshiClient):
        def _request_once(self, method, path, **kw):
            calls.append(path)
            if len(calls) < 3:
                req = httpx.Request(method, "https://x/y")
                raise httpx.HTTPStatusError(
                    "rate limited", request=req, response=httpx.Response(429, request=req))
            return {"ok": True}

    assert C(env="prod")._request("GET", "/p") == {"ok": True}
    assert len(calls) == 3


def test_venue_positions_carry_their_cost():
    class C(KalshiClient):
        def _request(self, *a, **kw):
            return {"market_positions": [
                {"ticker": "T", "position_fp": "-20.00",
                 "market_exposure_dollars": "7.0000"}]}

    p = C(env="prod").get_positions()[0]
    assert p.side is Side.NO and p.size == 20.0
    assert p.avg_price == 0.35
    assert p.cost == 7.0


# ---------------------------------------------------------------------------
# Audit: occurrence_datetime is the expected END, not the start
# ---------------------------------------------------------------------------
def _raw(ticker, series_hint=None):
    return {"ticker": ticker, "title": "x", "yes_sub_title": "A", "no_sub_title": "A",
            "event_ticker": ticker.rsplit("-", 1)[0],
            "occurrence_datetime": "2026-09-21T06:00:00Z",
            "expected_expiration_time": "2026-09-21T06:00:00Z",
            "close_time": "2026-10-05T03:00:00Z", "status": "active"}


def test_tennis_has_no_start_time_because_kalshi_gives_none():
    """occurrence_datetime == expected_expiration_time on tennis, and the
    tape shows in-play action hours before it. Claiming it as the start
    points the pre-match guard at the END of the match."""
    from sportsbot.core.types import Sport
    c = KalshiClient(env="prod")
    mi = c._to_market_info(_raw("KXWTAMATCH-26SEP20YAOJOI-YAO"), Sport.TENNIS, "KXWTAMATCH")
    assert mi.start_time is None
    assert mi.close_time is not None          # settle bound still recorded


def test_mlb_has_a_start_time():
    from sportsbot.core.types import Sport
    c = KalshiClient(env="prod")
    mi = c._to_market_info(_raw("KXMLBGAME-26SEP222210SDLAD-SD"), Sport.BASEBALL, "KXMLBGAME")
    assert mi.start_time is not None


def test_mlb_first_pitch_is_the_ticker_time_in_eastern():
    """occurrence_datetime is first pitch + 3h on 250/250 settled markets;
    the ticker's HHMM in US Eastern is the only real start Kalshi gives."""
    from datetime import datetime, timezone
    from sportsbot.exchanges.kalshi import mlb_first_pitch
    fp = mlb_first_pitch("KXMLBGAME-26SEP222210SDLAD-SD")
    # Sep 22 22:10 EDT == Sep 23 02:10Z; occurrence on that market was 05:10Z
    assert fp == datetime(2026, 9, 23, 2, 10, tzinfo=timezone.utc)


def test_mlb_first_pitch_respects_dst():
    from datetime import datetime, timezone
    from sportsbot.exchanges.kalshi import mlb_first_pitch
    # January is EST (UTC-5): 19:05 ET -> 00:05Z next day
    assert (mlb_first_pitch("KXMLBGAME-26JAN151905NYYBOS-NYY")
            == datetime(2026, 1, 16, 0, 5, tzinfo=timezone.utc))


def test_mlb_first_pitch_never_guesses():
    from sportsbot.exchanges.kalshi import mlb_first_pitch
    assert mlb_first_pitch("KXATPMATCH-26SEP22HARGAL-HAR") is None
    assert mlb_first_pitch("KXMLBGAME-26XXX222210SDLAD-SD") is None
    assert mlb_first_pitch("") is None


def test_mlb_start_time_comes_from_the_ticker_not_occurrence():
    from datetime import datetime, timezone
    from sportsbot.core.types import Sport
    c = KalshiClient(env="prod")
    raw = _raw("KXMLBGAME-26SEP222210SDLAD-SD")
    raw["occurrence_datetime"] = "2026-09-23T05:10:00Z"   # end, 3h later
    mi = c._to_market_info(raw, Sport.BASEBALL, "KXMLBGAME")
    assert mi.start_time == datetime(2026, 9, 23, 2, 10, tzinfo=timezone.utc)


def test_team_sport_start_is_occurrence_minus_3h30_and_never_late():
    """NHL/NFL/NBA: occurrence_datetime is the scheduled end, 3.0 h after
    the start on 69 of 69 games checked against Polymarket US (2026-10-14).
    The estimate is 3.5 h before it, i.e. half an hour EARLY: a late
    estimate would let the pre-match guards quote in play."""
    from datetime import datetime, timedelta, timezone

    from sportsbot.core.types import Sport
    c = KalshiClient(env="prod")
    occ = datetime(2026, 9, 21, 6, 0, tzinfo=timezone.utc)
    true_start = occ - timedelta(hours=3)
    for ticker, sport, series in (("KXNHLGAME-26SEP21BOSSJ-SJ", Sport.HOCKEY, "KXNHLGAME"),
                                  ("KXNFLGAME-26SEP21BUFLAR-LAR", Sport.FOOTBALL, "KXNFLGAME"),
                                  ("KXNBAGAME-26SEP21MEMCHI-CHI", Sport.BASKETBALL, "KXNBAGAME")):
        mi = c._to_market_info(_raw(ticker), sport, series)
        assert mi.start_time == occ - timedelta(hours=3, minutes=30)
        assert mi.start_time < true_start                    # early, never late
        assert mi.meta["start_source"] == "occurrence-3.5h"
    # no occurrence -> still unknown (the risk layer then refuses the entry)
    raw = {k: v for k, v in _raw("KXNHLGAME-26SEP21BOSSJ-SJ").items() if k != "occurrence_datetime"}
    assert c._to_market_info(raw, Sport.HOCKEY, "KXNHLGAME").start_time is None
    # tennis keeps no start, MLB keeps the ticker's first pitch
    assert c._to_market_info(_raw("KXATPMATCH-26SEP20ABCDEF-ABC"), Sport.TENNIS,
                             "KXATPMATCH").start_time is None
    mlb = c._to_market_info(_raw("KXMLBGAME-26SEP222210SDLAD-LAD"), Sport.BASEBALL, "KXMLBGAME")
    assert mlb.meta["start_source"] == "ticker"


# ---------------------------------------------------------------------------
# Cancel Order V2 (2026-12-10): the legacy DELETE /portfolio/orders/{id}
# returns 410 Gone, and V2 auto-routes only with market_ticker.
# ---------------------------------------------------------------------------
class _Recording(KalshiClient):
    def __init__(self, reads=None):
        super().__init__(api_key_id="k", env="prod")
        self.calls, self.reads = [], reads or {}

    def _request_once(self, method, path, params=None, json_body=None, auth=False):
        self.calls.append((method, path, params))
        if method == "POST":
            return {"order_id": "o1", "fill_count": "0"}
        if method == "GET":
            return self.reads[path]
        return {"order_id": path.rsplit("/", 1)[1], "reduced_by": "1"}


def test_cancel_uses_the_v2_route_with_the_placed_orders_ticker():
    from sportsbot.core.types import Order
    c = _Recording()
    placed = c.place_order(Order(market_id="KXNHLGAME-26DEC14VANSJ-SJ", side=Side.YES, price=0.42, size=2.38))
    assert c.cancel_order(placed.order_id)
    method, path, params = c.calls[-1]
    assert (method, path) == ("DELETE", "/trade-api/v2/portfolio/events/orders/o1")
    assert params == {"market_ticker": "KXNHLGAME-26DEC14VANSJ-SJ"}
    assert not any(p == "/trade-api/v2/portfolio/orders/o1" and m == "DELETE" for m, p, _ in c.calls)


def test_cancel_of_a_previous_process_order_reads_its_ticker_first():
    c = _Recording(reads={"/trade-api/v2/portfolio/orders/o9": {"order": {
        "order_id": "o9", "ticker": "KXNBAGAME-26DEC11SASBOS-BOS", "status": "resting",
        "outcome_side": "yes", "initial_count_fp": "1.00", "remaining_count_fp": "1.00",
        "fill_count_fp": "0.00", "yes_price_dollars": "0.4100"}}})
    assert c.cancel_order("o9")
    assert c.calls[0][:2] == ("GET", "/trade-api/v2/portfolio/orders/o9")
    assert c.calls[-1] == ("DELETE", "/trade-api/v2/portfolio/events/orders/o9",
                           {"market_ticker": "KXNBAGAME-26DEC11SASBOS-BOS"})


@pytest.mark.parametrize("kind", ["rsa", "ed25519"])
def test_signature_verifies_for_both_key_types(tmp_path, kind):
    """RSA-PSS/SHA-256 for RSA; Ed25519 signs the message directly (Kalshi
    takes Ed25519 API keys since 2026-09-24). Message: ts + METHOD + path
    without the query string."""
    import base64

    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ed25519, padding, rsa

    key = (rsa.generate_private_key(public_exponent=65537, key_size=2048) if kind == "rsa"
           else ed25519.Ed25519PrivateKey.generate())
    pem = tmp_path / "k.pem"
    pem.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                      serialization.NoEncryption()))
    c = KalshiClient(api_key_id="kid", private_key_path=str(pem), env="prod")
    h = c._auth_headers("delete", "/trade-api/v2/portfolio/events/orders/o1?market_ticker=T")
    msg = f"{h['KALSHI-ACCESS-TIMESTAMP']}DELETE/trade-api/v2/portfolio/events/orders/o1".encode()
    sig = base64.b64decode(h["KALSHI-ACCESS-SIGNATURE"])
    if kind == "rsa":
        key.public_key().verify(sig, msg, padding.PSS(mgf=padding.MGF1(hashes.SHA256()),
                                                      salt_length=padding.PSS.DIGEST_LENGTH), hashes.SHA256())
    else:
        key.public_key().verify(sig, msg)
    assert h["KALSHI-ACCESS-KEY"] == "kid"


def test_trade_side_reads_the_new_field_and_falls_back_to_the_deprecated_one():
    from sportsbot.exchanges.kalshi import trade_taker_side
    assert trade_taker_side({"taker_outcome_side": "yes", "taker_side": "no"}) == "yes"
    assert trade_taker_side({"taker_side": "NO"}) == "no"
    assert trade_taker_side({"taker_outcome_side": "no"}) == "no"       # once taker_side is gone
    assert trade_taker_side({}) is None


def test_a_scalar_settlement_is_a_payout_not_a_result():
    """Kalshi settles a market with no yes/no winner as result "scalar" with
    settlement_value_dollars: an NFL tie (KXNFLGAME-26DEC20BALPIT, 0.50) and
    tennis walkovers at a fair price (5-10% of settled ATP/WTA markets). The
    client answered None and had no payout, so the bet stayed open for good."""
    markets = {
        "TIE": {"status": "finalized", "result": "scalar", "settlement_value_dollars": "0.5000"},
        "WO": {"status": "finalized", "result": "scalar", "settlement_value_dollars": "0.3400"},
        "WON": {"status": "finalized", "result": "yes", "settlement_value_dollars": "1.0000"},
        "OPEN": {"status": "active", "result": "", "settlement_value_dollars": None},
        "BAD": {"status": "finalized", "result": "scalar", "settlement_value_dollars": None},
    }

    class C(KalshiClient):
        def _request_once(self, method, path, **kw):
            return {"market": markets[path.rsplit("/", 1)[-1]]}

    c = C(env="prod")
    assert c.get_resolution("TIE") is None
    assert c.get_payout("TIE") == pytest.approx(0.5)
    assert c.get_payout("WO") == pytest.approx(0.34)
    assert c.get_payout("WON") is None and c.get_resolution("WON") is True
    assert c.get_payout("OPEN") is None
    assert c.get_payout("BAD") is None                     # unreadable: the bet stays open
