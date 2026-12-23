# Fresh start of the live tests (2026-12-23)

The operator, 2026-12-23: "reset all tests so if we lost yesterday it doesn't
count", "for all profitable or seemingly profitable strategies, reset loss
limits or assign a loss limit if we haven't gone live yet", "start live trading
over again from scratch for as many models as possible. Assume I have $500".

Start it with one command on the server: `bash /opt/sportsbot/deploy/fresh_start.sh`.

## How a restart works

`count_from`, a dated line in the tracked config (`bot/fresh.py`). Every loss
limit reads only bets opened at or after it: the kill switch, drawdown, the
daily limit, a sleeve's permanent stop, an arm's own limit. A stop latched
before it no longer holds; one after it does. Nothing is deleted: the bets,
the account's equity, and the evidence (closing-line value, markouts, the
bet-size ladder) keep their whole history. A date in the future is refused.
Running a go-live script again restarts nothing: a restart is a commit.

## What runs, and what each may lose

| Test | State | Stops for good at |
|---|---|---|
| Maker, hockey / football / basketball / soccer | live | $25 each |
| Maker, college football / cricket / baseball | live (baseball out of season) | $20 each |
| Underdog maker, hockey / football | live, $0.50 | $10 each |
| All maker arms together | | $100 below the best point (or half the account) |
| Kalshi 15-minute, coins | live | $50, of which $17 outside the BTC/ETH/SOL streak test |
| Kalshi 15-minute, every other market | paper (`other15`) | no real orders possible |
| Tennis, price and serve | paper | $50 once it earns its way live |
| Table tennis | paper | no real orders; it lost $9.75 of its $10 on 202 bets |

At most $150 now, $200 with tennis. The rest of the $500 is not assigned.

## What was and was not the operator's own trading

The bots book only orders they placed, so the operator's hand bets are in none
of these results. What the hand bets did was pause the bots (a venue mismatch)
until the own-bets fix (PR 183). The losses to that date were the bots' own:
Kalshi -$20.57 (BTC/ETH/SOL test -$2.56, everything else -$18.01), tennis
-$5.71, table tennis -$9.75. The maker test was up $13.50 on 19 bets.

## Kalshi: coins live, the rest on paper

The operator, later the same night: "make crypto live but all other 15 min markets paper for now", and for
windows with no streak on any coin, "small bets only, $0.5-$0.99 max".

Live fills to 04:23Z (775, all by the bot) agree with the split:

| Group | Fills | Result |
|---|---|---|
| Nine coins | 270 | -$0.92 |
| Commodities, currencies, stock indices, yields | 505 | -$21.10 |

- `crypto15` lists the coins only, and refuses to start live, or to send an order, on anything else.
- `other15` is the same code on the other 38 markets, in its own process and book, paper only. It starts by
  itself when `crypto15` goes live.
- Sizes: BTC, ETH and SOL after a run of three keep the operator's $1 to $3. Every other coin order is $0.50,
  $0.75 at 100 graded fills and $0.99 at 300, while that group's own fills are proven to gain.

- With no streak, the coins no longer bet against the last window. They rest a bid behind a coin that breaks away
  from Bitcoin, Ethereum and Solana: `docs/COIN_BREAKAWAY_2026-12-23.md`.

So the Kalshi arms outside the registered test, which do not look profitable,
keep what was left of their $35 ($17) instead of a new $35.

## Why these sports

The $100 paper book's touch arm, $1 orders, to 2026-11-01:

| Sport | Bets | Result | Closing-line gain a share |
|---|---|---|---|
| Soccer | 93 | +$9.95 | +0.38c |
| Cricket | 50 | +$8.19 | +0.47c |
| Hockey | 66 | +$3.84 | +0.67c |
| College football | 36 | +$2.57 | +0.43c |
| Basketball | 77 | +$2.32 | +0.47c |
| Esports | 74 | -$0.30 | +0.18c |
| Baseball | 27 | -$1.82 | +1.81c |
| Football | 24 | -$3.27 | +0.50c |
| MMA | 12 | -$3.49 | +0.13c |
| Tennis | 120 | -$11.23 | +0.74c |

A reason to test, not a proven profit. The paper book fills an order whenever
the tape prints through it, a front-of-queue assumption; the live test fills 3%
of what that rule would, at a closing-line value of -0.2c so far (17 fills).
Tennis (a ledger FAIL), esports and MMA stay out.

Basketball stays in by the operator's decision, 2026-12-23, made after being told
of its ledger FAIL (NBA touch, Amendment 1: -0.43c a fill gross once Kalshi's queue
is counted, `docs/NBA_TOUCH_RESULT_2026-12-22.md`). This is an exception to "nothing
with a FAIL gets funded", capped at the arm's $25 loss limit. The FAIL was measured on
Kalshi's book; hockey and football read about the same there and were already live.

That paper book had been halted since 2026-11-01 by its own $25 drawdown limit.
It restarts with this change, so all ten sports gather paper evidence again.

## Two faults fixed on the way

- **Old prices.** The venue's public book is a copy up to 30 s old, and 29 of 69
  first reads on 2026-12-23 were 15 s or older, most on the busiest games. The
  resting arms now quote from the live stream (the tennis sleeve's checked
  feed); without it, only from a copy at most 10 s old.
- **A stop meant for models.** The book paused when its last 50 bets scored a
  Brier above 0.26. The touch arms claim no probability (they record the
  market's own mid), so that number only says how close the games were. They
  are no longer in it; model arms still are.

Soccer on Polymarket US is one Yes/No market per result (90 minutes plus
stoppage time). The leagues are the paper book's: Premier League, Champions
League, La Liga, Championship, AFC Champions League Elite.
