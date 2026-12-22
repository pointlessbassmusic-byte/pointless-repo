# New-price joins with the queue counted (pre-registered, 2026-12-22)

Committed with its scorer (`scripts/new_price.py`) before anyone has run
it on the data.

## Why this test

The skewed-touch run (`docs/SKEW_TOUCH_RESULT_2026-12-22.md`) printed one
positive row out of 22: `NEW-PRICE joins, edge >= 1c`, +0.54c [+0.38,
+0.69] per fill on 3,207 fills. That row assumes nothing is ahead of us
at a price level the 30 s recorder saw only after it had formed. The same
assumption turned NBA's +0.54c on the tape into −0.43c once the queue was
counted. This test counts the queue.

## Construction

* **Joins.** The `NEW-PRICE` joins of `scripts/queue_join.py`, with
  timing unchanged. Each is a $1 order on one side of a game's Kalshi
  book, placed at a sample whose touch on that side moved to a new price.
  There is at most one per side per game every 5 minutes, and the
  deadline is 30 minutes, never past the start.
* **Queue (the change).** The size displayed at the new level in that
  same sample is ahead of us. The join fills once later prints at or
  through the level exceed that size. A sample with no displayed size is
  dropped, not treated as an empty queue.
* **Sample, reference, edge, CLV, fee, intervals.** As in
  `docs/SKEW_TOUCH_PREREG_2026-12-22.md`:
  * every game with a Kalshi ticker, samples before 2026-12-22 00:00Z;
  * the edge is measured against Polymarket main's mid within 15 s;
  * CLV is taken against the last pre-start Kalshi mid, net of Kalshi's
    maker fee;
  * 95% game-clustered bootstrap, 2,000 draws, seed 19.

## The bar (primary: queued new-price joins, main edge ≥ 0.01, net of fee)

**PASS** needs all three:

1. At least 300 filled joins in at least 60 games.
2. Mean net CLV per fill > 0, with the 95% lower bound > 0.
3. Both halves of the fills, split at the median fill time, have
   mean > 0.

Anything else is a **FAIL**.

## Reported, not part of the bar

* The same joins gross of the fee.
* Queued new-price joins without the edge filter, and with edge below
  0.01.
* The primary split by direction: the touch **improved** (a new, better
  price, so the size there is fresh) or **retreated** (the old level
  went, and the next level's standing queue is now the touch).
* The front-of-queue version (nothing ahead) with edge ≥ 0.01. This must
  reproduce the earlier row: 3,207 fills, +0.54c.
* **We make the new price.** At a sample whose spread is two ticks or
  wider, rest one tick inside it (bid + 0.01, or ask − 0.01), with
  nothing ahead. It fills on any later print at or through that price.
  This is the live arm's `improve: true` setting. Shown for all such
  joins and for edge ≥ 0.01, net and gross.
* The primary per sport.

## What a verdict does

* **PASS.** A proposal to the operator only: a touch-maker variant that
  joins when the touch has just moved and the reference agrees. It would
  need the `pre-live-gate` checklist and a new approval, at $1.
* **FAIL.** A ledger row, and nothing is built.
