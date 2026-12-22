"""Small, separately guarded live tests ("sleeves").

Each sleeve is one registered rule run at minimum size on its own sqlite
file, under the same three live gates as the main loop (`bot/livegate.py`),
the same `KILL_SWITCH` file, and a realised-loss stop that latches for good.
They share nothing with the main runner's book, budgets or executor.

- `crypto15`: Kalshi 15-minute crypto streak maker (Mandel T-967).
- `tennis`: Polymarket US in-play tennis micro book (sportsdaytrader SDT-017).
- `tabletennis`: Polymarket US in-play table tennis (sportsdaytrader SDT-018),
  with contrarian versions recorded on paper beside it.
- `perps`: Kalshi perpetual futures, PAPER ONLY (no order path).

See docs/SLEEVES_2026-12-22.md.
"""

SLEEVES = ("crypto15", "tennis", "tabletennis", "perps")
