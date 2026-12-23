# Kalshi 15-minute coins with no streak: the breakaway rule (registered 2026-12-23, before its data was read)

The operator, 2026-12-23: "For non streak signal 15 min markets let's see if we can develop any profitable
strategies on those 3 and also on the other crypto 15 min markets (small bets only)."

**Search data:** every settled coin window of 2026-12-01 to 23, Kalshi's public one-minute quotes (2,003 windows,
9 coins). Nine rules at up to eight minutes were scored there (72 cells: last window's reversal and momentum, favourite, underdog,
follow and fade the last minute, follow and fade Bitcoin's last minute, toward and away from the big three), then
one was refined over minutes, gaps, prices, coins and anchors. So December proves nothing.

**The idea found:** late in a window, when a smaller coin's price of "up" has moved away from the average of
Bitcoin, Ethereum and Solana, the market leans too far back toward the big three. The coin's own direction wins
more often than its price says.

**The rule (primary, one bet a coin a window):**
- coins XRP, DOGE, NEAR, ZEC, BNB, HYPE (every listed coin that is not BTC, ETH or SOL)
- at the end of minutes 10, 11 and 12, first time it holds: gap = the coin's YES mid minus the mean YES mid of
  BTC, ETH and SOL; |gap| >= 0.25; every book used is two-sided with a spread of 3c or less
- buy the coin's own side (YES if gap > 0, else NO) at the ask, ask between 0.10 and 0.90; hold to settlement
- cost: Kalshi's taker fee, 0.07 x p x (1 - p)

On December: +1.52c a contract after the fee, t 1.73, 3,595 bets.

**Confirmation data:** 2026-11-02 to 11-30, the oldest Kalshi still serves. Not downloaded when this was committed.

**Pass:** mean above zero after the fee, t >= 1.65 clustered by window, and both halves of November above zero.
**Read but not decisive:** gap >= 0.15; XRP/DOGE/BNB alone; minutes 5-7; resting at the bid with no fee.
**If it passes:** a small live arm, $0.50 to $0.99 a bet, inside the existing limits. It still has to show the
same on real fills. **If it fails:** no real orders; it may run on paper.
