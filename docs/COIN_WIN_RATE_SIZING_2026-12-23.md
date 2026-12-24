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
