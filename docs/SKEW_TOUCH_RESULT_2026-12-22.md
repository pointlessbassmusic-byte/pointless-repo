# Skewed touch: result (2026-12-22): FAIL

Pre-registration: `docs/SKEW_TOUCH_PREREG_2026-12-22.md`, committed with
its scorer in 939cd1e before any run. The operator ran it read-only on the
box against `data/queue_forward.sqlite`. Output exactly as printed:

```
primary (Kalshi JOIN-QUEUE, main edge >= 1c, net): joins 155625 fills 2468 games 497 fill share 1.59% CLV/fill -0.24c [-0.64, +0.09] halves -0.09c / -0.39c
VERDICT: FAIL mean / lower bound / halves not all above zero
Kalshi fills, main reference (net of maker fee unless marked gross):
  all joins with a main quote                  joins  541018 fill share  4.10% fills  22197 games 1715  -0.67c [-0.78, -0.57]
  edge >= 1c, gross                            joins  155625 fill share  1.59% fills   2468 games  497  -0.11c [-0.50, +0.23]
  edge >= 0.5c                                 joins  432941 fill share  2.98% fills  12914 games 1401  -0.40c [-0.52, -0.28]
  edge >= 2c                                   joins   26598 fill share  1.73% fills    461 games  124  -0.35c [-1.27, +0.61]
  edge < 1c (complement)                       joins  385393 fill share  5.12% fills  19729 games 1638  -0.72c [-0.82, -0.63]
  edge <= -1c (reference against us)           joins   11766 fill share 10.42% fills   1226 games  324  -1.74c [-2.10, -1.37]
  NEW-PRICE joins, edge >= 1c                  joins    9739 fill share 32.93% fills   3207 games 1223  +0.54c [+0.38, +0.69]
  US mid as reference, edge >= 1c              joins  159763 fill share  1.43% fills   2283 games  523  -0.54c [-0.90, -0.22]
  edge >= 1c, basketball                       joins   15334 fill share  1.26% fills    193 games   55  -2.09c [-4.91, +0.38]
  edge >= 1c, football                         joins    3098 fill share  0.06% fills      2 games    2  -1.41c [-1.90, -0.92]
  edge >= 1c, hockey                           joins   12166 fill share  0.42% fills     51 games   16  -0.32c [-1.16, +0.37]
  edge >= 1c, tennis                           joins  124537 fill share  1.78% fills   2222 games  424  -0.08c [-0.34, +0.20]
Main fills, Kalshi reference (gross; not tradeable from the US):
  all joins with a Kalshi quote                joins  535688 fill share  4.48% fills  23976 games 1806  -0.67c [-0.86, -0.52]
  edge >= 1c                                   joins  156033 fill share  2.36% fills   3680 games  730  -1.76c [-2.88, -0.84]
  edge < 1c                                    joins  379655 fill share  5.35% fills  20296 games 1715  -0.47c [-0.64, -0.29]
Polymarket US fills on its coarse tape (swept levels only, no fee):
  kalshi reference: all joins                  joins  560274 fill share  4.43% fills  24845 games 1844  -0.75c [-0.88, -0.64]
  kalshi reference: edge >= 1c                 joins  149944 fill share  1.43% fills   2144 games  505  -0.54c [-0.91, -0.20]
  kalshi reference: edge < 1c                  joins  410330 fill share  5.53% fills  22701 games 1798  -0.77c [-0.90, -0.66]
  pm reference: all joins                      joins  761154 fill share  4.47% fills  34000 games 2494  -0.72c [-0.82, -0.63]
  pm reference: edge >= 1c                     joins  200418 fill share  1.63% fills   3268 games  685  -0.41c [-0.65, -0.18]
  pm reference: edge < 1c                      joins  560736 fill share  5.48% fills  30732 games 2425  -0.75c [-0.85, -0.67]
```

## Verdict: FAIL

The sample passed (2,468 fills in 497 games). The other two conditions
failed: the mean is −0.24c per fill with an interval [−0.64, +0.09] that
does not clear zero, and both halves are negative (−0.09c and −0.39c).

## Reading

* **The filter sorts fills correctly, but not into profit.** On Kalshi,
  net of the fee:
  * reference a cent or more in our favour: −0.24c;
  * everything else: −0.72c;
  * reference a cent or more against us: −1.74c.

  A second venue's price does say which side of the touch is the worse
  one to rest on. Resting only on the better side still loses, and
  before the fee it is −0.11c [−0.50, +0.23], which is zero within error.
* **The filter costs most of the fills.** The filtered joins fill 1.59%
  of the time against 4.10% overall. The side the reference favours is
  the side takers are not hitting.
* **Polymarket US agrees in sign.** On its swept-level fills the
  filtered side is −0.41c (main reference) or −0.54c (Kalshi
  reference), against −0.75c and −0.77c unfiltered. That is less bad,
  not good.
* **Main as the fill venue is worse with the filter** (−1.76c against
  −0.47c), so "rest on Polymarket in the direction Kalshi moved" does
  not survive a queue-counted check on main's own tape either.
* **Team sports are thin here.** Of the 2,468 filtered fills, 2,222 are
  tennis. Basketball has 193 fills, hockey 51, football 2.

## The one positive row, and why it is not a finding

`NEW-PRICE joins, edge >= 1c` shows +0.54c [+0.38, +0.69] on 3,207 fills
in 1,223 games. It was a reported row, not the bar, and it is one of 22
rows printed. It also assumes **nothing is ahead of us** at a price level
the 30 s recorder saw only after it had formed, so it is a front-of-queue
upper bound like Result 24's. The same assumption gave NBA +0.54c on the
tape and −0.43c once the queue was counted. It is a lead for a separately
registered test, with the displayed size at the new level counted as the
queue. Nothing is funded from it.

## What changes

Nothing is built and nothing trades differently. The ledger row is added.
