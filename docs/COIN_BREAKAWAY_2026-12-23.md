# Kalshi 15-minute coins with no streak: what was found, and what runs (2026-12-23)

The operator: "For non streak signal 15 min markets let's see if we can develop any profitable strategies on those
3 and also on the other crypto 15 min markets (small bets only) $0.5-$0.99 max."

Data: 4,856 windows of nine coins, 2026-11-02 to 12-23, Kalshi's public one-minute quotes. Standard errors are
clustered by window. Code: `research/coin_breakaway/`.

## What does not work

- **Betting against the last window with no streak** (what the bot did until today): at best zero. Even when
  every touch of our price counts as a fill, -0.5c to +0.1c a contract; when only prints through our price
  count, -0.5c to -2.1c.
- **The favourite, the underdog, following or fading the last minute, following Bitcoin's last minute:** no
  version made money in both months.
- **The registered rule** (`docs/COIN_BREAKAWAY_PREREG_2026-12-23.md`: minutes 10-12, gap 25c, buy at the ask):
  **FAIL.** November, which nobody had looked at: +0.29c a contract after the fee, t 0.35, 4,464 bets. The pass
  mark was t 1.65. It sends no real orders.

## What is real, and why the first version failed

When a smaller coin's price of "up" moves away from Bitcoin, Ethereum and Solana, the market leans too far back
toward them. That held in both months: +3.5c a contract at the middle price in December, +2.4c in November
(t 2.9). The fee and half the spread cost about 2.1c. So the idea has to be traded without the fee.

## The rule that runs (arm `breakaway`)

- Two, three and four minutes into a window, the first time a coin's YES mid stands 20c or more from the average
  of BTC, ETH and SOL (of the other two, for one of those). Every book used is no wider than 3c.
- Rest one post-only bid at the best bid on the side it broke away to (ask between 10c and 90c), two minutes, no
  fee. Hold to the end. Never where the window already has an order.
- $0.50; $0.75 after 100 finished bets and $0.99 after 300, only while its own results held to the end are above
  zero with 95% confidence and it has not lost money. Back to $0.50 when they are not.

| Fills counted | November | December | Both | At $0.50 a bet |
|---|---|---|---|---|
| Only prints through our price (worst case) | +1.62c, t 1.65 | +0.68c, t 0.67 | +1.16c, t 1.63 (5,548) | $0.85 a day |
| Any touch of our price (best case) | +2.86c, t 3.07 | +1.62c, t 1.66 | +2.26c, t 3.34 (6,029) | $1.96 a day |

**This is not proof.** The resting version, its minutes and its gap were chosen after both months had been seen,
from dozens of versions. It is a candidate for a small live test, which is what the operator asked for. Only bets
from now on count.

- About 110 bets a day. A day swings by about $5 either way, and the worst run-down in the 51 days was $20.
- It shares the $17 limit with the other coins' streak bets, so bad luck alone could end it before it is judged.
- **Read-out:** 1,500 finished bets (about two weeks): mean result a contract above zero with t >= 1.65,
  clustered by window. Below zero at that point or later: the bot stops it by itself.

The older no-streak bet goes on, on paper, in the markets that are not coins (`other15`).

## Would a smaller gap give Bitcoin and Solana more bets? (2026-12-27, exploratory)

Asked because both win more than 54% of their live no-streak bets. `research/coin_breakaway/btc_sol.py`: each coin alone,
windows with no run of three, the live arm's minutes, books and two-minute bid. November and December had been
searched before, so those cells are a **second look**; 2026-12-23 04:00Z to 12-27 (4.3 days) had not been. Cents a
contract, t clustered by window; "through" counts only prints through our price, "touch" any print at it.

| Rule | Bets a day | Price | Won | Touch, Nov+Dec | Through, Nov+Dec | Through, Nov / Dec | Through, new days |
|---|---|---|---|---|---|---|---|
| BTC 20c or more (live) | 4.6 | 61c | 66% | +5.7c, t 1.9 | +5.4c, t 1.7 | +3.6 / +7.5 | +5.1c (13) |
| BTC 15-20c | 10.4 | 57c | 60% | +2.9c, t 1.4 | +0.8c, t 0.4 | +2.1 / -0.6 | -4.7c (41) |
| BTC 10-15c | 23.9 | 55c | 55% | +0.7c, t 0.5 | -0.6c, t -0.4 | -3.9 / +3.3 | +2.8c (89) |
| SOL 20c or more (live) | 7.6 | 64c | 67% | +3.7c, t 1.6 | +2.9c, t 1.2 | +9.3 / -4.8 | +13.7c (29) |
| SOL 15-20c | 13.4 | 60c | 61% | +0.7c, t 0.4 | -0.4c, t -0.2 | +4.0 / -4.9 | +9.2c (35) |
| SOL 10-15c | 26.3 | 58c | 56% | -1.4c, t -1.1 | -3.0c, t -2.1 | -0.7 / -5.6 | +2.1c (104) |
| BTC favourite, no gap | 72.6 | 63c | 64% | +1.0c, t 1.2 | -0.4c, t -0.5 | -0.7 / 0.0 | +1.8c (291) |
| SOL favourite, no gap | 72.5 | 64c | 62% | -1.6c, t -1.9 | -3.4c, t -4.0 | -2.9 / -3.9 | 0.0c (276) |
| BTC last window's side | 72.6 | 49c | 50% | +1.1c, t 1.4 | -0.6c, t -0.7 | -0.7 / -0.4 | +1.0c (288) |
| SOL last window's side | 72.5 | 49c | 49% | +0.2c, t 0.3 | -1.3c, t -1.5 | -1.3 / -1.3 | -0.1c (283) |

"Bets a day" is orders asked; price and won are for touch fills over the two months. No cell under 20c is reliably above
zero, and the edge shrinks with the gap. **No change to the live rule.** A win rate means little without the price:
these bets cost about 61-64c, so they must win about that often to break even.

**The proposed no-gap bet** (BTC and SOL only; minute 4, on the side the coin leans from the average of the other two, and only
where no 20c gap came at minutes 2-4): 125 bids a day, **50 to 52% won at a 52-53c price**. Nov+Dec: -0.6c a contract on touch
fills (t -1.1), -1.9c on through fills (t -3.4). New days: -2.6c and -3.6c. At $0.50 a bet that is about $0.70 to $2.05 lost a day.
The live win rates (SOL 21 of 28, BTC 9 of 14) come only from 20c gaps and do not carry over.

**Live on the operator's instruction (2026-12-27):** "Make Bitcoin and Solana no-streak bets active even without the 20 cent gap,
on Kalshi and Polymarket ... 50 cents a bet on Kalshi and 25 cents on Polymarket, stop at $10 lost on Kalshi and $5 on Polymarket."
Given after the table above was shown to them, so it is an instruction and not an edge. Arm `lean` (`lean_series`, `lean_usd`,
`lean_stop_usd`): the rule in the paragraph above, never after a run of three or where the run is not known. One fixed size: no
win rate, record or `size_x` changes it, and its bets never count in the 20c rule's record. Its stop is for good and counts what is
open, so it cannot lose more than the limit; its losses also count inside the $17 and $50 limits. Own line in `sportsbot live-report`.

**Off since 2026-12-28 on the operator's instruction** ("Undo these until we have better paper strategy refined for non streak bets.
Keep everything else live"): `lean_series: []` in both coin configs. The code, the bets made and the report line stay.
