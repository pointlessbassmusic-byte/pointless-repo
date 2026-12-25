# Kalshi coins: bet size by kind of bet (operator, 2026-12-24)

The operator's words: "For the no streak rule, let's 1.5X the bet size since we are winning so far, for smaller coin
streaks let's 0.5X the bet size until we optimize that strategy".

| Kind of bet | Arm | Times | At today's $0.50 step | With the win-rate sizes on top |
|---|---|---|---|---|
| No streak | `breakaway` | 1.5 (`breakaway_x`) | $0.75 | up to $1.88 ($3.71 only if its own record reaches the $0.99 step) |
| Smaller coins after a run of three | `wide15` | 0.5 (`wide_x`) | $0.25 | up to $0.62 ($1.24 at the $0.99 step) |
| BTC, ETH, SOL after a run of three | `t967` | unchanged | $3.00 | up to $7.50 |

The loss limits do not change: $50 in all, $17 for everything outside the BTC/ETH/SOL streak test. A bet that would
not fit under them is not placed. The code refuses more than 1.5 and more than 1. Neither number moves by itself.

**This is an instruction, not a finding.** At 2026-12-25 01:34Z the no-streak rule had 150 filled bets and +$8.87 (at
00:24Z, over 143 graded bets: +4.3c a bet, 95% one-sided lower bound -2.4c, so not proven). Its read-out stays at
1,500 bets. The smaller-coin streaks had 286 filled bets and -$17.47.

## A first look at a better smaller-coin streak rule

51 days of one-minute quotes (4,856 windows, November and December, read apart), bid at the end of minute one, two
minutes to fill, held to the end. "Strict" counts a fill only when the price trades through the bid, "touch" when it
reaches it. Per contract, clustered by window. The live bot bids about 15 seconds in, so this is an approximation.
Code: `research/coin_breakaway/streak.py`, `streak2.py`.

| Smaller coins after a run of three | Strict | t | Touch | t |
|---|---|---|---|---|
| All | -0.90c (5,947) | -1.0 | +0.43c (6,404) | +0.5 |
| BTC, ETH and SOL all moved the same way in the last window | -1.99c (3,649) | -1.7 | -0.57c (3,939) | -0.5 |
| At least one of the three moved the other way | +0.84c (2,298) | +0.7 | +2.04c (2,465) | +1.7 |

- The rule as it stands has no edge: strict fills lose in both months.
- The one split that points the same way in both months is the last row (strict -0.03c in November, +1.81c in
  December). It was found by looking at about 30 splits, so it is a **candidate**, not a result. It can only be judged on
  windows after 2026-12-25.
- Coin, price, hour of day and run length gave nothing that held in both months. Runs of six or more made 6.2c in
  November and lost 5.5c in December.
- The same rule on BTC, ETH and SOL: strict -0.16c (3,057, t -0.2), +2.00c in November and -2.79c in December. The live
  test's own registered read at 150 fills decides that one.
