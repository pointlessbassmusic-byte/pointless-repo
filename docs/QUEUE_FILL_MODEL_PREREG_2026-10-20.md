# Pre-registration: predicting which touch joins fill (2026-10-20)

Committed before any of its data exists. The idea came from a peer
research session (model "K-queue-markov-fill").

## Why

Every touch-maker measurement agrees on the price side: +0.3 to +0.9¢
per fill at the front of the queue, nothing behind it. The decision
variable is the fill share. On 2026-10-19 a new $1 order behind the
queue filled 1.0% of the time
(`docs/QUEUE_ADJUSTED_TOUCH_RESULT_2026-10-19.md`), at every queue
depth. If the joins that fill can be predicted, the live test could
post only those. If they cannot, or if the predictable fills are the
adverse ones, the touch arm stays a $1 measurement for good.

## Data (forward only)

`deploy/sportsbot-queuelog.service` (`sportsbot queue-log`, 30 s Kalshi
books and Kalshi's public tape for every US game within 12 h) writes to
`data/queue_forward.sqlite`. It needs the operator to enable it.

- The test window is the **30 calendar days** from the first recorded
  day.
- Rates for day D are fitted only on days before D. The first 7 days are
  burn-in and are fitted only, never scored.

## Model (fixed now)

A birth-death view of the touch (Cont, Stoikov & Talreja, 2010),
reduced to what 30 s snapshots and a tape can identify:

- **Execution rate λ:** size printed at or through the touch per
  second, for that game's sport, in the trailing 30 minutes of the
  same game. Fall back to that sport's rate over earlier days.
- **Touch lifetime τ:** the median time the touch price survives at
  that sport, from earlier days.
- **Predicted fill probability for a back-of-queue join with Q ahead:**
  P(Poisson(λτ / s̄) ≥ Q / s̄ + 1), where s̄ is that sport's mean print
  size. This treats executions as a compound process in units of a
  typical print, with cancellations ahead ignored (conservative).

Joins are built exactly as in `scripts/queue_join.py`: JOIN-QUEUE,
30-minute deadline, never past the start.

## Decision

All scored joins over the 30 days are ranked by predicted fill
probability.

- **PASS:** the top quintile's realised fill share is **> 3×** the
  overall share, **and** its net CLV per fill (game-clustered 95%
  interval) is **not worse** than the overall net CLV per fill. That
  means its mean is ≥ the overall mean, or the two intervals overlap
  with the top quintile's lower bound ≥ the overall lower bound.
- **FAIL:** anything else.

A PASS does not change the live test by itself. It goes to the operator
as a proposal: post only where the predicted fill probability clears
the top-quintile threshold, at $1.

## Rule variants counted

This is one model and one decision. It is the 18th rule variant this
session has tried; the count is in the weekly status.

## Amendment 1 (before any data): the scoring script

`scripts/queue_fill_model.py` (tests `tests/test_queue_fill_model.py`)
is the analysis, committed before `data/queue_forward.sqlite` exists. It
fixes the details the text above leaves open:

- Days are UTC calendar days. Day 0 is the UTC date of the first Kalshi
  book sample. Days 0–6 are burn-in, and joins on day 30 or later are
  outside the window.
- **λ from the game itself** is used only when the game has at least
  30 minutes of book before the join. "At or through the touch" means
  the touch prevailing at each print (the last sample at or before it).
  Otherwise λ is the sport's earlier-day through-size divided by its
  observed touch-seconds (sample gaps capped at 90 s).
- **τ** is the median completed lifetime of a touch price. A run cut by
  a book gap over 90 s, or still alive at the last sample, is dropped.
- **Fill threshold:** a join needs ⌈Q/s̄ + 1⌉ typical prints. A sport
  with no earlier days uses all sports' earlier days; a join with
  neither is not scored.
- **Top quintile** is the ⌈20%⌉ highest predicted probabilities. Ties
  keep their recording order.
- **CLV** is net of the Kalshi maker fee, as in `scripts/queue_join.py`.
  Intervals are game-clustered bootstraps, 2,000 draws, seed 19.

## Amendment (2026-12-10, operator's choice, before the scorer has run): the holed window

**What happened to the window.** The recorder ran from 2026-10-20 until the
host shut down at **2026-11-17 17:47Z** (box journal). The server was then
off until 2026-12-10, when it was restored from an image. So of the fixed
window (days 0–29, 2026-10-20 → 2026-11-18):
- days 0–27 are complete;
- day 28 is partial, recorded up to 17:47Z;
- day 29 was never recorded.

**The operator's choice:** (a) score the window **as recorded**. This is
written down on 2026-12-10, before `scripts/queue_fill_model.py` has run on
this data and before anyone has seen a fill share, a quintile or a CLV from
it.

**What this changes:** nothing in the model, the join construction, the
burn-in, the fitting rule, the quintile, the CLV definition, the intervals
(2,000 draws, seed 19) or the PASS/FAIL rule.
- The scored days are days 7–28, as recorded.
- Day 28 contributes only the joins recorded before the shutdown.
- Day 29 contributes nothing.
- The scorer already excludes joins on day 30 or later, so everything
  recorded after the 2026-12-10 restore (day 51 onward) stays out without
  any code change.

**What it costs:** about 1.3 of the 23 scored days are missing, roughly 6%
of the planned scoring sample. Both the PASS and the FAIL bar stay where
they were. A smaller sample widens the intervals, which can only make the
CLV leg of PASS harder to meet, never easier.

**What is run and recorded:**
1. The operator runs, read-only, from `/opt/sportsbot`:
   `sudo -u sportsbot .venv/bin/python scripts/queue_fill_model.py data/queue_forward.sqlite`
2. The printed verdict and its numbers go into `docs/research_ledger.json`
   as a new row, with a note in `docs/EDGE_VERDICT_2026-09-23.md`, exactly
   as printed.
3. A PASS remains only a proposal for the live $1 test (post only joins
   above the top-quintile threshold); it changes nothing by itself.
