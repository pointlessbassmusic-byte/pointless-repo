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
