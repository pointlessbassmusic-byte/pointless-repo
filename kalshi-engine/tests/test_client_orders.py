"""Live order route (dry-run engine; pinned so the route cannot rot again).

Kalshi removed POST /portfolio/orders (410 Gone); orders go to Create Order
V2, POST /portfolio/events/orders, in YES terms with fixed-point strings."""

from src.client import KalshiClient


class _Recording(KalshiClient):
    def __init__(self):
        super().__init__(demo=True)
        self.calls = []

    def _request(self, method, path, auth=False, **kwargs):
        self.calls.append((method, path, auth, kwargs.get("json")))
        return {"order_id": "o1", "fill_count": "0"}


def test_buy_yes_is_a_bid_at_the_yes_price_on_the_v2_route():
    c = _Recording()
    resp = c.place_limit_order("KXHIGHNY-26DEC10-B40", "yes", 0.42, 3)
    method, path, auth, body = c.calls[0]
    assert (method, path, auth) == ("POST", "/portfolio/events/orders", True)
    assert body["side"] == "bid" and body["price"] == "0.4200" and body["count"] == "3"
    assert body["time_in_force"] == "good_till_canceled" and body["self_trade_prevention_type"] == "maker"
    assert "action" not in body and "yes_price" not in body
    assert resp["order"]["order_id"] == "o1"          # what the executor reads


def test_buy_no_is_an_ask_at_one_minus_the_no_price():
    c = _Recording()
    c.place_limit_order("KXHIGHNY-26DEC10-B40", "no", 0.30, 2)
    body = c.calls[0][3]
    assert body["side"] == "ask" and body["price"] == "0.7000"
