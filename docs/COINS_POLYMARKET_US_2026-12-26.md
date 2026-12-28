# The coin bot on Polymarket US, at half the Kalshi bets (sleeve `pmus15`)

Operator, 2026-12-26: "Go live with it on Polymarket with 1/2 bet sizes of current kalshi to start, now we should have
maker sports and the 15 min coins live on Polymarket".

On 2026-12-27, told that the streak bets read negative on this venue: "Put $50 loss limit on polymarket coins and go live
with 15 min same strategies as current kalshi live, once those are implemented then merge 194". So both kinds of bet, and
the Kalshi bot's own limits. The bet stays at half of Kalshi's.

## What it is

`sportsbot/sleeves/coins_us.py`: the Kalshi coin bot's own code (`crypto15.py`) with another venue under it. Both rules
are the same: after three or more windows the same way, a no-fee bid on the other side for two minutes; with no such run, a
no-fee bid behind a coin 20c or more away from the BTC/ETH/SOL average, two to four minutes in. Held to the end.

| | Kalshi (`crypto15`) | Polymarket US (`pmus15`) |
|---|---|---|
| Coins | BTC, ETH, SOL, NEAR, ZEC, BNB, HYPE | the same without NEAR (not listed there) |
| Bet | its own record | half of the Kalshi bot's bet on that coin and kind at that moment, read from its book |
| Loss limit | $50, of which $17 outside the BTC/ETH/SOL streaks | the same: $50, of which $17; since 2026-12-28 $150, of which $34 (Kalshi: $250, of which $34) |
| Result of the last window | Kalshi's settlement | the settlement index one second before the boundary |
| Prices | public order book | the authenticated markets stream only |
| Maker fee | none | none |

## What is known against it

- **The streak rule failed its one registered read** on Kalshi (T-967, `docs/T967_READ_2026-12-25.md`). The operator knows
  and runs it anyway.
- **It read negative on this venue too, on paper** (PS-016, the prediction desk, repo `polymarket-arbitrage`, commit
  3cb4d16, read once on 2026-12-26 at 303 orders). The 96 bids a trade went through stood at -6.36c after 60 s (t -4.9);
  held to the end -6.5c (t -1.2, not settled). Bids nobody touched would have made +19c: the good ones are missed. Its
  books were public copies up to 30 s old and 19c wide at the median, which flatters nothing and may overstate the loss.
  T-1069, on the live stream, is the cleaner test and is still running.
- **Because of that**, a streak bid here waits up to 20 s for a book no wider than 3c (`max_spread`, the no-streak rule's
  own limit), else the window is skipped and counted (`wide_book`). `streaks: false` turns the streak bets off and leaves
  the no-streak rule alone. Neither exists on Kalshi, and both only take bets away.
- **It is not a second, independent bet.** Both venues settle on the same number, and both bots see the same signal in the
  same window: when both fill, they win or lose together. In all, half as much again is at risk on each signal.
- The paper test of the streak rule on this venue (T-1069) goes on beside it and is still read once, at 300 fills. A FAIL
  there is a reason to stop this.

## Safety, and what was checked before it could send an order

- The three live gates, `KILL_SWITCH`, its own database, and both loss limits are the shared sleeve code. `size_x` over
  0.5, a stop over $150 (first $50) or a coin outside the six is refused at the start.
- Post-only with an expiry at the venue. The row is written before the order goes out. The venue does not return our order
  id, so an order whose answer is lost is looked for among the open orders by market, side, price and size, then by the
  position it left. Unread is never "not filled".
- The operator's own bets do not pause it. In a market where it also holds a bet, the difference is the operator's only
  when the venue confirms every order of ours at exactly the fills on record.
- The index against the published result, 2026-12-26 05:50Z: 40 of 40 values equal and 20 of 20 windows right for SOL, BNB,
  ZEC and HYPE; the paper test had 66 of 66 for BTC, ETH and SOL. Each bet is compared again; `results_wrong` counts them.
- If the Kalshi bot's book cannot be read, the smallest base sizes are used, and it is logged once.
- An independent review before the first order found no duplicate, wrong-side or over-limit order. It did find, all fixed with
  a test: one missing price value could hold up every settlement read; a dead connection's book could still be used for a
  no-streak bid; the size could drift from half of Kalshi's; a lost order could be written off after a long outage.

Not tested before the first live window: its own stream on the box (the same class has run in the paper test since
2026-12-26 01:30Z) and the first real order in a coin market there (sports orders of the same form are live since
2026-12-21).

## Running it

    bash /opt/sportsbot/deploy/golive_sleeve.sh pmus15          # lists today's sizes in dollars, then asks for LIVE
    bash /opt/sportsbot/deploy/golive_sleeve.sh pmus15 paper    # no orders
    bash /opt/sportsbot/deploy/golive_sleeve.sh pmus15 stop

It uses the cash of the Polymarket US account, which the sports maker test uses too.

## First live windows and what they changed (2026-12-27)

Live since 2026-12-27T11:12:31Z. The first order (ZEC, 11:15:13Z) took 5,015 ms and its answer was lost; the bot found
the order again five seconds later. The cause is not the coin bot's own: `synchronousExecution` makes the venue hold the
answer to a resting order for its block time, and the sports bot's log shows 5.0 to 5.1 s for every order too. The coin
bot's client gave up at 5 s, so every order looked lost, and the coins behind it in the same pass waited.

* Every Polymarket US order now asks for `maxBlockTime: "1"` (seconds). Fills at once and post-only refusals still come
  back with the answer; a later fill is read from the order, as before. Whether the venue keeps to one second is to be
  read from `placed_ms` on the first orders.
* **Its own results can cut its bets.** The sizes come from the Kalshi bot's record. Every five minutes this bot also reads
  its own: when one kind of bet has lost money here AND its price after 60 s is below what was paid with one-sided 95%
  confidence, over 40 graded fills in 25 windows, that kind is halved until either stops being true. It never raises a bet.
* `sportsbot live-report` puts both coin bots and the sports maker on one page with warnings; it is part of the export,
  which is now asked for hourly (`telemetry/latest/live_report.txt`; GitHub can start it hours late). The box runs it itself
  every 15 minutes (`sportsbot-livecheck.timer`) and sends new warnings to Discord when a webhook is set.

A running bot keeps the code it was started with: `deploy/golive_sleeve.sh pmus15` (and `deploy/golive.sh` for sports) picks
these up. The two start separately.

**2026-12-27, arm `lean`:** Bitcoin and Solana in a no-streak window where no 20c gap came, $0.25 a bet flat (not times `size_x`),
stopped for good at $5 lost. The operator's instruction; it loses in Kalshi's history (docs/COIN_BREAKAWAY_2026-12-23.md, last section).
