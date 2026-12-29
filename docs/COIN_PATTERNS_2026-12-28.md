# Other patterns in the 15-minute coin markets, and two tests registered from them (2026-12-28)

The operator asked for patterns other than streaks, then for signals from one coin to another, from groups of coins, and
between the 5- and the 15-minute markets. Exploratory search on public prices; code in `research/coin_patterns/`.

Data: nine coins on Kalshi, one-minute quotes, 2026-11-02 to 12-28 16:15Z (56 days; the last 5.4 were in no earlier study).
A bet is a no-fee bid at the best price for two minutes, held to the end. "Touch" counts every order the price reached,
"through" only those it traded past (the strict count). Cents a contract, t clustered by window.

## Nothing to use

| Idea | Result |
|---|---|
| 17 patterns in windows with no streak (69 versions): size of the last move, last hour, late flips, runs of two, zigzags, always up or down, lopsided opens, 20c jumps, volume bursts, lost leads, late favourites | None passes both ways of counting. The best (the big three moved, the coin did not) is the live 20c gap bet: without those bets +1.4c, t 0.6 |
| One coin predicts another: 72 pairs, four rules | 45 pairs stood out in November, 6 of them again in December. How good a pair was in November says almost nothing about December (correlation -0.07 to +0.20) |
| A model that sees all nine coins' prices, moves and last results, scored on days it never saw | -0.1c to -1.4c on strict fills |
| Big coins against small ones, two camps, all agree, snapping back to the group, how tightly coins are linked | Zero, or the sign flips between months |
| Direction of the first or second 5 minutes of a window | Already in the price |

## Two splits of the live bets that look better

| Live bet | November | December | Newest 5 days | All, touch | All, through |
|---|---|---|---|---|---|
| Streak, STEADY: the last three 5-minute windows all went with it | +6.3 | +0.4 | +9.0 | +4.1c, t 2.6 | +2.6c, t 1.6 |
| Streak, CHOPPY: one went back | +0.7 | -0.7 | +7.6 | +0.8c, t 0.9 | -0.5c, t -0.6 |
| No streak, gap 20-30c, no other coin 20c+ away on that side | +0.5 | +0.2 | +2.1 | +0.5c, t 0.5 | -0.2c, t -0.2 |
| No streak, gap 30c+ | | | | +4.9c to +7.0c | +3.1c to +6.2c |
| No streak, gap 20-30c, another coin with it | +5.2 | +1.3 | +3.8 | +3.2c, t 2.5 | +2.0c, t 1.5 |

(Streaks: eight coins, BNB missing. Gaps: the seven live coins.) These are the best of dozens of cuts, so they prove
nothing yet. The newest five days were far above average for every streak bet (+7.8c against +1.4c over the whole period).

## The 5-minute streak inside a 15-minute streak

Real results of BTC, ETH and SOL 5-minute markets (international Polymarket), 2026-11-02 to 12-28:

| Bet against a 5-minute run of three or more | Bets | Won | t against 50% |
|---|---|---|---|
| with a 15-minute streak the same way | 2,067 | **56.9%** (Nov 56.4, Dec 55.8, newest 66.3) | 5.3 |
| with no 15-minute streak | 8,794 | 52.3% | 3.3 |

The price already holds much of it. A random 600 of the bets up to December 20 won 55.5% at an average 53.7c: +1.8c, t 0.8, about what
a taker's fee and spread cost. The last eight days gave +11c (t 3.2) on 215 bets. Without the 15-minute streak those
days gave -3.8c (t -2.0) on 1,138 bets. Coinbase minutes overstate the reversal: its single prices at a boundary are shared
by both windows, and averaging three minutes takes 54.4% down to 51.3%. Only real market results are used above.

## Registered now: two tests, neither bets money

Both count only from **2026-12-29T02:00:00Z**, after everything above.

**1. On paper: the 5-minute streak inside a 15-minute streak** (`signals/updown_combo.py`).
- The orders are the ones T-1068 already writes down on Polymarket US: after three or more 5-minute windows the same way, one
  contract at the other side's best bid, cancelled at 40 s, filled only behind the queue shown, held to the end.
- An order counts here when the last three or more finished 15-minute windows went the same way as the run. No price cap (most
  of these bids are above T-1068's).
- **Read once at 600 fills**, about a month: `sportsbot updown-paper --combo-read`. Until then `--status` shows counts only.
- **Pass:** the price 60 s after the fill above what was paid with t 2.5 or more and both halves positive, and the settled
  result above zero; all of it with trades of unknown side counted either way. Void on lost records as T-1068.
- A pass is a candidate for a minimum-size live test that only the operator can start. T-1068 and its core are unchanged.

**2. On the live bets: do the two splits hold?** (`sleeves/bet_groups.py`, in every `sportsbot live-report --notify`).
- Steady against choppy streaks; and gaps of 30c or more, or with another coin 20c+ away on the same side at that minute, against
  the rest. Labelled afterwards from public prices, into `data/bet_groups.sqlite`. The bots never read it: **no bet changes**.
- **Judged once each**, on Kalshi (the other venue bets the same windows), when the smaller group has 800 finished bets.
- **Holds up:** the first group is above the second with t 1.65 or more, a contract, clustered by window. Then the operator may
  move money from the weak group to the strong one. Otherwise the split is dropped.
- Bets from before the start are shown for information and judge nothing.
