# Two venues, one game: result (2026-12-23)

Pre-registration: `docs/TWO_VENUE_PREREG_2026-12-23.md` (bars committed in a6b6f79, Amendment 1 in dace9e8,
both before any run). Scorer: `scripts/two_venue.py` at dace9e8, run once by the operator on the box's
`data/queue_forward.sqlite`.

**(a) Best price: FAIL.** Taking the cheaper of Kalshi and Polymarket US instead of always Polymarket US saves
0.20c a share [0.19, 0.22] after both fees, on 2,378 games. The bar was 0.30c. The saving is real but small,
and the interval excludes the bar, so more games will not change the answer. Kalshi is the cheaper venue on
17% of quotes.

**(b) Locked pairs: FAIL.** 2 episodes in 42 recorded days; the bar was one a day. One football, one tennis,
15 one-pair gaps besides, 14,945 pairs in 321 games set aside for mids 10c or more apart.

**Second reading (Amendment 1), quotes read again:** (a) 0.19c, (b) the same 2 episodes. Old copies of the
Polymarket US book do not explain the result either way.

**Reading.** Both fail in every sport and in every window the bars cover. The largest saving is 8-24 h before
the start, 0.41c [0.36, 0.47]; it is one of 12 information rows, was not the registered window, and routes a
TAKER order, which no live arm here places. It is not a strategy: it makes an entry cheaper only when there is
already a reason to enter. (b) repeats the 2026-10-14 FAIL on 20 times the games.

## Output

```
games on both venues 2378, pairs 820392, days 42 (last 3 h before start; cut 2026-12-23)
set aside, mids 10c+ apart: 14945 pairs in 321 games (all hours)
(a) best price saves +0.20c [+0.19, +0.22] a share over 2378 games; Kalshi cheaper on 284832/1640784 quotes
VERDICT (a): FAIL
(b) episodes 2 in 2 games, one-pair gaps 15, median edge 1.87c/share, only one venue moved 0, still there after a US re-read 2
VERDICT (b): FAIL
for information (Polymarket US quotes are cached copies up to 30 s old; no quote age is stored):
  (a) still there on re-read games 2378  +0.19c [+0.18, +0.21]
  (a) 10+ shares shown       games 2376  +0.21c [+0.19, +0.24]
  (a) Kalshi fee rounded up  games 2378  +0.19c [+0.18, +0.21]
  baseball                   games    5  +0.09c [+0.01, +0.17]  episodes 0 in 0 games, one-pair gaps 0
  basketball                 games  300  +0.11c [+0.10, +0.12]  episodes 0 in 0 games, one-pair gaps 0
  football                   games   88  +0.06c [+0.01, +0.14]  episodes 1 in 1 games, one-pair gaps 0, median edge 2.78c/share, only one venue moved 0, still there after a US re-read 1
  hockey                     games  295  +0.11c [+0.09, +0.13]  episodes 0 in 0 games, one-pair gaps 0
  tennis                     games 1690  +0.24c [+0.22, +0.26]  episodes 1 in 1 games, one-pair gaps 15, median edge 0.97c/share, only one venue moved 0, still there after a US re-read 1
  under 1 h                  games 2351  +0.19c [+0.18, +0.20]  episodes 1 in 1 games, one-pair gaps 11, median edge 0.97c/share, only one venue moved 0, still there after a US re-read 1
  1-3 h                      games 2361  +0.21c [+0.18, +0.25]  episodes 0 in 0 games, one-pair gaps 4
  3-8 h                      games 2379  +0.22c [+0.21, +0.24]  episodes 1 in 1 games, one-pair gaps 6, median edge 5.04c/share, only one venue moved 0, still there after a US re-read 1
  8-24 h                     games 2352  +0.41c [+0.36, +0.47]  episodes 0 in 0 games, one-pair gaps 4
```
