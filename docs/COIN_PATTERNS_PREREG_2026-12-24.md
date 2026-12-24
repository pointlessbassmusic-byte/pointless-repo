# Kalshi 15-minute coins: a search for new patterns (written 2026-12-24, before any result was read)

The operator: "What other patterns can we find". Nine coins, 45 days of settled windows, Kalshi's own start and end
price of each window and its one-minute quotes. Code: `research/coin_patterns/`.

**The bet.** At the end of a window's first minute, rest a bid at the best bid on the chosen side for three minutes,
no fee, held to the end. Fills are counted two ways: *touch* (any print at our price, the best case) and *through*
(only prints past our price, the worst case). Only bids from 10c to 90c on a spread of 3c or less. The result is
won minus price, in cents a contract, clustered by window.

**What is tried.** "Fade" bets against the last window's direction, "follow" bets with it. Both are scored.

1. Run length: 1, 2, 3, 4, 5 or more windows the same way.
2. Run of three or more, by how many of the nine coins ended the last window the same way: 8-9, or 6 or fewer.
3. Size of the last move, against the coin's own last 96 windows: over 1.5 sd, or under 0.5 sd.
4. The last four windows' total move: over 2 sd of a four-window move.
5. Bitcoin moved over 1 sd in the last window and this coin went the other way: follow Bitcoin, or not.
6. Run of three or more, by time of day (UTC): 00-08, 08-14, 14-21, 21-24.
7. Run of three or more, weekday or weekend.
8. Run of three or more, by the last 16 windows' volatility: above or below the coin's own median.

**How it is judged.** Search on the first 30 days. A cell goes on only with at least 150 *through* fills, a mean above
zero on both fill rules, and t >= 2 on *touch*. Whatever goes on is read once on the last 15 days. It passes with
a mean above zero on *through* fills and t >= 1.65 on *touch*, with the bar raised for the number of cells read
(Bonferroni). About 38 cells are tried, so one or two will clear the first step by luck alone.

A pass is a proposal for a small test, never a size. The last 15 days are not wholly fresh: the reversal rule and the
breakaway rule were built with some of them in view.
