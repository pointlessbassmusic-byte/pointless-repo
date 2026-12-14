"""Suite-wide isolation.

Kalshi's per-series fee multiplier is looked up live (`/series/{ticker}`)
and cached for the process in `kalshi._FEE_MULTIPLIERS`. Unisolated, a test
on a machine with network fetched today's value (MLB 1.0 since late 2026,
0.5 before) and every later test read it from the cache, so four fee tests
failed outside CI (2026-12-14). Every test now starts with an empty cache,
and the series lookup is offline: it falls back to the known-values table,
exactly as when the API is unreachable.
"""

import pytest


@pytest.fixture(autouse=True)
def _offline_kalshi_fee_multipliers(monkeypatch):
    from sportsbot.exchanges import kalshi

    monkeypatch.setattr(kalshi, "_FEE_MULTIPLIERS", {})

    real = kalshi.KalshiClient.fee_multiplier

    def offline(self, market_id):
        """The real method, with its /series lookup failing as it does with
        no network, unless the test gave the client its own _request."""
        if "_request" in vars(self) or type(self)._request is not kalshi.KalshiClient._request:
            return real(self, market_id)

        def unreachable(*a, **kw):
            raise ConnectionError("tests are offline")

        self._request = unreachable
        try:
            return real(self, market_id)
        finally:
            del self._request

    monkeypatch.setattr(kalshi.KalshiClient, "fee_multiplier", offline)
