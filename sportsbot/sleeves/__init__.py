"""Small, separately guarded live tests ("sleeves").

Each sleeve is one registered rule run at minimum size on its own sqlite
file, under the same three live gates as the main loop (`bot/livegate.py`),
the same `KILL_SWITCH` file, and a realised-loss stop that latches for good.
They share nothing with the main runner's book, budgets or executor.

- `crypto15`: Kalshi 15-minute crypto streak maker (Mandel T-967).
- `other15`: the same code on every Kalshi 15-minute market that is not a coin,
  on paper only (operator, 2026-12-23).
- `tennis`: Polymarket US in-play tennis micro book (sportsdaytrader SDT-017).
- `tabletennis`: Polymarket US in-play table tennis (sportsdaytrader SDT-018),
  with contrarian versions recorded on paper beside it.

- `pmus15`: the `crypto15` code on Polymarket US, at half the Kalshi bot's bets
  (operator, 2026-12-26; docs/COINS_POLYMARKET_US_2026-12-26.md).

See docs/SLEEVES_2026-12-22.md.
"""

KALSHI15 = ("crypto15", "other15")
SLEEVES = ("crypto15", "other15", "tennis", "tabletennis", "pmus15")
