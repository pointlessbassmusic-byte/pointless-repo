# Kalshi 15-minute markets: does selling early, or switching sides, beat holding? (2026-12-22)

Asked by the operator: the bot on the markets outside BTC, ETH and SOL should be "constantly self improving
and learning, exiting when necessary and rebalancing to opposite or new position if exit is justified".

**Answer so far: no. Holding beats selling early, and the learner that shipped has not yet earned the right to
sell.** It is on, it learns every hour, and it starts selling by itself if its own graded calls begin to pay.

## One number answers both questions

On a binary contract, selling our side at its bid and buying the other side at one minus that bid are the same
trade: each gains `bid - won` a contract over holding, less the fee. So "exit" and "switch" need the same proof,
and a switch is that trade twice, with a second fee.

## Test

29,487 finished windows of 18 series, 2026-12-01 to 22, Kalshi's public one-minute quotes (public reads). Our
side is the reversal of the last window, as the bot bids. Every decision used only windows already finished an
hour earlier. Standard errors are clustered by window. Exploratory, not pre-registered: four bars and one
richer model were tried, so a lone good cell among them would mean little.

| Sell when the table says it pays by more than | Bets sold | Against holding, after the fee | t |
|---|---|---|---|
| 0 standard errors | 11,651 | -1.77c a contract | -3.46 |
| 1 | 3,247 | -1.32c | -2.41 |
| 1.5 | 860 | -2.87c | -2.62 |
| 2 | 118 | -0.84c | -0.33 |

One richer model (price moves over 1 and 3 minutes, Bitcoin, the other coins, run length) was no better: the
slope of the outcome on its prediction was 0.09, and selling, switching and adding to the bet all lost.

Limits: quotes at the minute's close, not our fills; the bets we actually get filled on can be worse than the
average window; three weeks of one market regime.

## What runs

`sportsbot/sleeves/learner.py`, arms `wide15` and `explore` only. The registered BTC/ETH/SOL test always holds.

1. Every hour it reads every newly finished window, traded or not, one read at a time, never near an open.
2. Before it learns from a window it writes down what it would have sold, and grades that on the result.
3. It may sell only while those calls gain over the last 30 days with two standard errors to spare (50 calls,
   30 windows at least), and switch only with three. It loses the right as soon as that stops being true.
4. Its real exits are graded against holding as well; after 20, a losing record turns them into notes.
5. A sale can never open a position (`reduce_only`). A switch stakes at most what the sale brought, never over
   $0.75, is held to the end, and needs room under every stop. One of each per market.

Replayed over the three weeks, it would have sold nothing: its loose reading was at -1.04c a call over 5,125
calls, its strict one at -1.76c over 330.

Sizes learn too: each kind of small bet, the run-of-three bets of the other markets, and any market with 100
graded fills of its own move between $0.10 and $0.75 on their own record.
