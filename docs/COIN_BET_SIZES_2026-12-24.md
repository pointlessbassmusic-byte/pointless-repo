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

## XRP and Dogecoin on paper (operator, 2026-12-24)

"Move XRP and Dogecoin to paper on the Kalshi coin bot. Keep Bitcoin, Ethereum and Solana live."

- Live from the next go-live: BTC, ETH, SOL, NEAR, ZEC, BNB and HYPE (the operator named no change for the last four).
  `crypto15.PAPER_COINS` refuses a real order on XRP or Dogecoin, at the start and again at the order.
- Both go on in the paper run `other15` with the two rules they had with real money: the bid after a run of three, and
  the no-streak rule against BTC, ETH and SOL (`breakaway_series`), at the plain size without the multipliers.
- Their real bets so far (XRP 91 filled, -$2.36; Dogecoin 68, -$1.73, at 2026-12-25 02:25Z) stay in the record and
  still count against the $17 and $50 limits. A bet open at the change is settled as before.

## 2026-12-28: four coins doubled, and both loss limits

Operator: "Double the loss limit in both Polymarket and kalshi for cryptocurrency, 2x bet size in the Polymarket venue for BNB SOLANA
ZCASH AND BITCOIN so it matches current kalshi, then 2x the kalshi bet size for those so it is 2x its current. Do this for both no
streak and streak".

- `coin_x` in both configs: Bitcoin, Solana, Zcash and BNB bet twice what every other rule gives them, streak and no streak.
  Polymarket US still bets half of Kalshi's, so on these coins it bets what Kalshi bet until now. ETH, HYPE and NEAR do not change.
- Limits, on each venue: $50 to $100 in all, and the $17 inside it to $34. Both still count from the same start date.
- An instruction, not an edge: when it was made, BTC/ETH/SOL streaks had moved 1.8c against us after 60 s and T-967 had failed.

Same day: "Raise all on both Polymarket and kalshi to 2.81 minimum if over 60% win rate (unless already higher than that) for both
sports and crypto". `floor_usd: 2.81`, `floor_win: 0.60` in both configs: a coin that has won over 60% of one kind of bet on Kalshi
bets at least $2.81 on that kind, on both venues (not halved on Polymarket US). Read at every order, so it ends when the rate falls
to 60%. No sport was over 60% that day (football 58%), so no sports setting changed. A win rate did not predict the next bet when
tested, and the smaller coins' streaks had no edge in history: an instruction, not an edge.

Later that day, with $150 more in the accounts: "increase anything with >60% win rate to the 11.4 on Kalshi and 5.57 on
Polymarket, set stop loss to $250 on Kalshi, $150 on Polymarket", then "only do that increase for things over 65%". `floor_top_usd`
11.14 on Kalshi (the figure in the table they answered) and 5.57 on Polymarket US, over `floor_top_win` 0.65; between 60% and 65% the
$2.81 stays. `stop_usd` 250 and 150. The $34 inside both limits would have held only
three $11.14 bets at a time, so with the operator's yes it rose in step: `wide_stop_usd` $85 on Kalshi and $51 on Polymarket US. Still
an instruction, not an edge.

Then "keep approved sizes and add the $150 cap": the most both venues together may lose in one 15-minute window. `window_usd` $100 on
Kalshi and $50 on Polymarket US, fixed shares so that neither bot has to read the other. It counts everything open or resting in that
window at full cost; an order past it is not sent (`window_full`). At today's sizes a full round is about $64 and $31, so it changes no
bet: it is there for the day win rates push the sizes up. The coins' streak bets win and lose together (Mandel T-1036: 0.56).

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
