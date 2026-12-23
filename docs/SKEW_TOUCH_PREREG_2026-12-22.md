# Skewed touch: quote only the side a second venue favours (pre-registered, 2026-12-22)

Committed with its scorer (`scripts/skew_touch.py`) before anyone has run
it on the data.

## Why this candidate

Every taker test in this repo has failed, the latest today (Polymarket US
against main, −0.94c). The unfiltered touch maker also loses once the
queue is counted: Result 29 gives −0.60c per fill on Kalshi, and today's
per-sport split gives −0.41c to −0.47c gross on NBA, NHL and NFL.

One maker experiment is still unscored. CLAUDE.md calls it "the
best-evidenced experiment": rest only on the side a second venue's price
says is cheap. A market maker does this by default, skewing quotes toward
a fair value. The live arm does not: it alternates sides blindly.

The data exists. The box's queue recorder (`data/queue_forward.sqlite`)
holds 30 s books for Kalshi, Polymarket main and Polymarket US on the same
games since 2026-10-20, plus Kalshi's tape. So Kalshi fills can be scored
with the queue in front counted, as in Result 29.

## Construction

* **Joins.** The `JOIN-QUEUE` joins of `scripts/queue_join.py`,
  unchanged. Each is a $1 order at Kalshi's touch behind the displayed
  size, at most one per side per game every 5 minutes, with a 30 minute
  deadline that never runs past the start. It fills once later prints at
  or through it exceed the size in front. Its CLV is the last pre-start
  Kalshi mid minus the fill price, minus Kalshi's maker fee.
* **Sample.** Every game with a Kalshi ticker and every sample before
  2026-12-22 00:00Z. The cut is fixed.
* **Reference.** Polymarket main's mid from its sample nearest the join,
  within 15 s, two-sided, with spread ≤ 0.03. All venues are stored in
  the same frame.
* **Edge at the join.** For a bid, reference mid minus our price. For an
  ask, our price minus reference mid.
* **Filter (primary).** Keep a join only when its edge is at least 0.01:
  the reference's fair value is a full cent better than the price we
  would rest at.
* **Intervals.** 95% game-clustered bootstrap, 2,000 draws, seed 19.

## The bar (primary: Kalshi fills, main reference, edge ≥ 0.01, net of fee)

**PASS** needs all three:

1. At least 300 filled joins in at least 60 games.
2. Mean net CLV per fill > 0, with the 95% lower bound > 0.
3. Both halves of the fills, split at the median fill time, have
   mean > 0.

Anything else is a **FAIL**.

## Reported, not part of the bar

* The same joins gross of the maker fee. Polymarket US makers pay none.
* Edge thresholds 0.005 and 0.02.
* The complement (edge below 0.01) and the joins the reference is
  against (edge ≤ −0.01), to show whether the filter separates anything.
* Polymarket US's mid as the reference in place of main's.
* Results per sport.
* `NEW-PRICE` joins under the same filter.
* **Main as the fill venue, Kalshi's mid as the reference.** This is the
  direction the lead-lag samples support. A US account cannot trade
  main, so it is information only, gross of fee, and only where the
  recorder has main's tape.
* **Polymarket US as the fill venue**, on its coarse tape. A join at the
  US touch counts as filled when a later sample within 30 minutes shows
  the venue's trade counter up and its last print strictly through the
  level. These are swept-level fills, the adverse bound, and queue
  position cannot matter. They are split by edge against Kalshi's mid
  and against main's mid, with no fee.

## What a verdict does

* **PASS.** A proposal to the operator only: a side filter on a
  touch-maker arm. The filter can only remove quotes. On Kalshi it would
  be a new $1 arm, needing the `pre-live-gate` checklist and a new
  approval. Applying it to the live Polymarket US arm would first need
  the US rows above to agree.
* **FAIL.** A ledger row, and nothing is built.
