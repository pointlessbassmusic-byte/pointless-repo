# NBA touch-maker edge on Kalshi's tape: result (2026-12-22)

Pre-registration: `docs/NBA_TOUCH_PREREG_2026-12-22.md`, committed in
beeda95 before any NBA tape was read. Command:
`sportsbot kalshi-touch --series KXNBAGAME --games 300`.

## Data

* The 300 most recent settled `KXNBAGAME` games from 2026-10-20 (tip-off)
  to 2026-12-21. 299 matched ESPN's schedule and had a tape. One tape was
  lost to a Kalshi 429 (`KXNBAGAME-26NOV10BOSPHI-PHI`).
* 649,811 pre-tip prints in the 9 h before each scheduled tip, all at
  whole cents (Kalshi's NBA tick is 1c, so one tick under a taker is the
  touch).
* 80,000 prints were sampled with seed 0. The maker fee is
  `kalshi_maker_fee_per_share`, flat 0.25c per contract on NBA. Intervals
  are 95%, clustered by game.

## Primary: rests 8 h to 10 min before the tip (the live arm's window)

| deadline | fill rule | fill rate | CLV gross | CLV net of maker fee | games |
|---|---|---|---|---|---|
| 120 s | front of queue | 57.6% | +0.79c [+0.54, +1.04] | **+0.54c [+0.29, +0.79]** | 299 |
| 120 s | strict | 5.6% | +0.07c [−0.54, +0.68] | −0.18c [−0.79, +0.43] | 228 |
| 30 min | front of queue | 95.0% | +0.86c [+0.60, +1.13] | +0.61c [+0.35, +0.88] | 299 |
| 30 min | strict | 24.1% | −0.02c [−0.44, +0.45] | −0.27c [−0.69, +0.20] | 287 |
| to tip | front of queue | 98.0% | +0.85c [+0.59, +1.11] | +0.60c [+0.34, +0.86] | 299 |
| to tip | strict | 50.9% | −0.13c [−0.46, +0.25] | **−0.38c [−0.71, +0.00]** | 290 |

Stability (front of queue, 120 s, net): the earlier 149 games gave
+0.55c [+0.24, +0.88] and the later 150 gave +0.49c [+0.12, +0.86].

Secondary (rests anywhere in the 9 h tape, Result 24's window): front of
queue at 120 s +0.53c [+0.31, +0.75] net. Strict to the tip −0.40c
[−0.76, −0.05]. Same picture.

Robustness (not registered): with the close moved to 10 minutes before
the scheduled tip, front of queue at 120 s is +0.50c [+0.21, +0.77] net.
The edge is not an in-play print leaking into the close.

## Verdict against the bar: PASS (tape, upper bound)

1. Games with a 120 s front-of-queue fill: 299. The bar was ≥ 150.
2. Front of queue, 120 s: the lower bound +0.29c is above 0.
3. Strict to the tip: mean −0.38c. The bar was ≥ −0.5c.
4. Both halves are positive: +0.55c and +0.49c.

## Reading

* **NBA has the touch edge the other winter sports have, on the same
  terms.** Kalshi MLB (Result 24) gave +0.80c front of queue and +0.14c
  strict at 120 s. NBA gives +0.54c and −0.18c. Result 15's pre-season
  "not measured" is now measured: about half a cent per fill at the front
  of the queue.
* **The bracket is as wide as ever.** Strict fills, the ones only a swept
  level guarantees, are zero to slightly negative. They are a little more
  adverse than MLB's, which fits a faster-moving book. Where real fills
  fall between the two rows depends on queue position, and no tape shows
  that.
* **The queue-counted number decides.** Result 29 counted the queue on
  the box's recorded Kalshi books: a $1 join lost −0.60c per fill net of
  the fee, pooled over every sport. Amendment 1 of the pre-registration
  splits that by sport, gross and net of the fee, and removes NBA if its
  gross figure is clearly negative or worse than all three current sports.
  It runs read-only on the box, and its result is recorded here and in
  the ledger when it comes back.
* **Polymarket US is the live venue.** In October its NBA touch held about
  2,500 contracts, against about 59,000 on NHL (`docs/MAKER_TEST.md`).
  A thinner queue puts a new $1 order nearer the front. That favours NBA,
  but it is not a measurement.

## What changes

Nothing trades yet. If the queue-counted check does not remove NBA, adding
`basketball` to the live touch arm at $1 a side is the operator's
decision. It needs no code: `basketball` goes into `touch.sports` in the
local config, the arm gets its own budget line in the local allocation
file, and the service restarts. The ladder holds the new arm at $1 until
it has 200 graded fills of its own.

## Amendment 1: the queue-counted check (box, 2026-12-22) — NBA removed

The operator ran this read-only on the box:
`scripts/queue_fill_model.py data/queue_forward.sqlite --by-sport`, from
5eb523c. The output is exactly as printed. The registered Result 29 lines
came out unchanged.

```
baseball    joins    540  fill share 9.63%  fills    52  games    2  net -2.27c [-2.82, -2.16]  gross -1.85c [-2.39, -1.73]
basketball  joins  41330  fill share 8.48%  fills  3503  games  149  net -0.79c [-1.24, -0.45]  gross -0.43c [-0.88, -0.09]
football    joins  11540  fill share 2.10%  fills   242  games   30  net -0.80c [-1.33, -0.40]  gross -0.41c [-0.94, -0.03]
hockey      joins  39662  fill share 3.31%  fills  1313  games  135  net -0.88c [-1.08, -0.71]  gross -0.47c [-0.67, -0.30]
tennis      joins 284476  fill share 3.56%  fills 10124  games  832  net -0.48c [-0.59, -0.36]  gross -0.33c [-0.45, -0.22]
```

**Against the amendment's rule:**
- `basketball` has 3,503 filled joins in 149 games, so the check counts.
- Its gross CLV per fill is −0.43c [−0.88, −0.09]. The upper bound is
  below zero, which fails the first condition.
- Its point estimate, −0.43c, is not below the lowest current sport
  (baseball, −1.85c, on 2 games). The second condition holds, but both
  are required.
- **The tape PASS is therefore not recommended. NBA stays off the live
  touch arm.**

**Reading.** Count the queue and the touch edge is gone. NBA's tape showed
+0.54c per fill at the front of the queue, but a $1 order that joins
behind the existing queue loses about 0.4c gross per fill on Kalshi's
book. The same holds on every sport with a sample. Hockey shows −0.47c
[−0.67, −0.30] gross and football −0.41c [−0.94, −0.03]. Both live
touch-arm sports would fail this same rule, which was written for NBA
only and is applied to them here for information.

This does not remove those arms. The live $1 test on Polymarket US exists
to measure that venue's own queue (`docs/MAKER_TEST.md`). Polymarket US
charges makers no fee, and its NBA and NHL touches are thinner than
Kalshi's. Its live record so far, 8 graded fills at a mean of −0.37c,
agrees in sign but is far too small to read. The ladder turns an arm off
if its own mean CLV is at or below zero once it has 200 graded fills.
