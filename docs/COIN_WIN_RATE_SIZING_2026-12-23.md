# Kalshi coins: bet size by win rate (operator, 2026-12-23)

The operator: "2x the bet size for the kalshi coins where we are winning more than 54% of the time, and 4x the bet
size for any coins where we are winning 75% of the time". Shown the evidence below, they first chose
"4x the 75% and over group, 1.5X the others", then, before anything went live: **"do 1.25x for 54% and 2.5X for 75% or
more"**. This is an instruction, not a finding: the evidence does not support it.

## The rule

- For each coin and each kind of bet (streak, breakaway) apart: the share of this book's own finished live bets that won.
- Over 54%: 1.25 times that kind's normal size. 75% or more: 2.5 times. Otherwise the normal size, never less.
- All live history counts. There is no least number of bets: the operator had seen that the 75% group stood on one
  and two bets. The rate is read at every order, so a coin falls back by itself, and a loss can only lower a size.

| Kind of bet | Normal | Over 54% | 75% or more |
|---|---|---|---|
| BTC, ETH, SOL after a run of three | $3 (chosen at go-live, $1 to $3) | $3.75 | $7.50 |
| Other coins after a run of three | $0.50 (to $0.99 if proven) | about $0.62 | $1.25 |
| Breakaway, any coin | $0.50 (to $0.99 if proven) | about $0.62 | $1.25 |

Unchanged: the $50 stop, the $17 stop on everything outside the BTC/ETH/SOL streak test, one order a coin a window,
maker only, coins only. A bet that does not fit under a stop is not sent. `config/sleeve_crypto15.yaml` `win_x_54`,
`win_x_75`; the code refuses more than 1.25 and 2.5. `sleeve-status` prints `win_rate_sizes`.

The registered streak read (T-967, 150 fills) goes on. Its size is no longer one fixed cost, so read it on
`markout60_per_fill`, where every fill counts the same, not per contract.

## What the evidence says (`research/coin_win_rate/`, exploratory, not pre-registered)

All nine coins, 45 days to 2026-12-23 21:15Z, 9,213 bets against a run of three or more: 52.4% won (+- 1.8).
Each bet grouped by the same coin's 20 bets before it:

| Last 20 bets of the coin | Bets | Won next (95%) |
|---|---|---|
| 54% or less | 4,496 | 52.9% +- 2.2 |
| Over 54%, under 75% | 4,275 | 51.7% +- 2.2 |
| 75% or more | 262 | 49.2% +- 6.5 |

The last 50 and the last 100 say the same. On 4,273 of them with a price (the 21 days to 12-23, bid at the end of the
first minute, every bid counted as filled, no fee) the gain a contract was +1.62c +- 3.00, +1.63c +- 3.03 and
+0.34c +- 8.20. A coin that has been winning is no better on its next bet than one that has not.

A win rate also says nothing without the price paid: the streak fills seen cost 54c on average, so 54% is break-even.

The live record behind the choice, from the 40% of fills telemetry kept: BTC streak 8 of 12, SOL streak 9 of 14,
DOGE streak 6 of 11, BNB streak 6 of 10; breakaway BTC 1 of 1, SOL 2 of 2, DOGE 2 of 2, BNB 1 of 1, NEAR 3 of 4,
ZEC 4 of 6. The bot counts all of its own, so its groups may differ.

## Changed 2026-12-26: 1.5 times, for every bet winning over 55%

The operator: **"Let's double the kalshi bet size for all markets that are winning more than 55% of the time"**, and on seeing the
table of sizes: **"2x the bet size of any that show >55% in the won so far column"**, then, before it merged: **"let's 1.5X instead of 2x"**.
Both steps go up 1.5 times: over 55% is 1.875 times the normal size (was 1.25 over 54%), 75% or more is 3.75 times (was 2.5). The normal sizes, the $50 and $17 limits and one order a coin
a window stay. `win_x_55` and `win_x_75` in `config/sleeve_crypto15.yaml`; the code refuses more. An instruction, not a finding:

- The evidence above has not changed: a coin's win rate did not predict its next bet.
- The BTC/ETH/SOL streak rule failed its one registered read on the same day (`docs/T967_READ_2026-12-25.md`), and in that read
  the larger fills did worse at 60 s (-4.20c) than normal ones (-1.11c).

At the 2026-12-26 01:31Z record (won / finished):

| Bet | Win rate | Before | Now |
|---|---|---|---|
| BTC streak | 62% of 68 | $3.75 | $5.62 |
| ETH streak | 59% of 63 | $3.75 | $5.62 |
| SOL streak | 52% of 56 | $3.00 | $3.00 |
| NEAR, ZEC, BNB streak | 62% to 67% | $0.31 | $0.47 |
| HYPE streak | 44% of 68 | $0.25 | $0.25 |
| No streak: BTC, NEAR, ZEC, HYPE | 62% to 69% | $0.94 | $1.41 |
| No streak: SOL, BNB | 80% of 25 and 10 | $1.88 | $2.81 |
| No streak: ETH | 50% of 6 | $0.75 | $0.75 |

A BTC, ETH or SOL streak record of 75% or more would bet $11.25. Both limits count from the 2026-12-23 fresh start, gains included:
the book stood at +$98.83, so the $50 stop came only after a loss of about $149 from there.
