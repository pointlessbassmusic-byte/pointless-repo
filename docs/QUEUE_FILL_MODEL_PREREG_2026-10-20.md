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

## Amendment 2 (2026-11-09, before any read of the data): recorder gaps

The forward recording starts 2026-10-20 11:50Z (day 0). Data-quality
events so far, from the server's journal and telemetry, with no look at
joins, fills or CLV:

- **Crashes, Nov 4 (17:13:58Z) and Nov 7 (15:39:19Z).** The telemetry
  export's queue-health query (a full `COUNT(*)`) held sqlite's shared
  lock past the writer's 5 s busy timeout, and `sportsbot-queuelog`
  exited. systemd restarted it 30 s later. Main #131 raised the writer's
  wait to 300 s, and the export now uses O(1) rowid lookups.
- **Every restart, crash or the unit's 6-hourly `--minutes 360` cycle,
  resumes the tape from the new process's start.** Prints between the
  old process's last tape fetch and the restart are never stored. They
  are never stored twice either: a restart only fetches prints after
  its own start.

Effect on the test: a missing print can only leave a join unfilled
that would have filled. The fill shares are therefore lower bounds, in
the same direction as ignoring cancellations ahead. The book samples
lose at most one 30 s pass per restart, which `GAP_S` (90 s) already
spans. Nothing in the model or the decision changes.

## Amendment 3 (2026-12-10, before any read of the data): the window has a hole

**What happened.** The server stopped pushing anything on 2026-11-16 after
19:35Z: telemetry, the paper journal and the capture status all went quiet
the same evening. The last export shows the queue recorder's newest sample
at 2026-11-16 19:34Z. Day 0 is 2026-10-20, so the record ends partway
through **day 27** of the 30-day window (days 0..29 = 10-20..11-18). Days
27 (partly), 28 and 29 are missing. Whether the database on the box
survived is unknown until the box is back.

**What the document already says.** The test window is the 30 calendar
days from the first recorded day; days 0..6 are burn-in, fitted only; the
scored days are 7..29. Nothing is said about an outage. Read literally, the
window is closed (it ended 2026-11-18) and the read uses whatever it holds.

**Proposed (the user decides):**

- **(a) Read once on what the window holds: scored days 7..26 plus the
  part of 27, and no extension.** Recommended. It follows the text: the
  window is fixed in calendar days, and the rule (top-quintile lift > 3x,
  CLV not worse) needs no minimum count. Days lost to the outage lose
  joins uniformly in time, not selectively by outcome. The read happens
  once, when the database is recovered, and its ledger row says
  "20.x of 23 scored days".
- **(b) Extend the window by the missing days after the box returns.**
  Not recommended: the extension days would come after a three-week gap,
  in a later part of the season (NFL/NBA/NHL in December, no MLB),
  and choosing to extend after an outage is a choice made with the window
  half-known.
- **(c) If the database is lost:** the test has no data and is recorded
  as **VOID (data lost)**, not FAIL or PASS. A fresh 30-day window could
  be pre-registered from the day the recorder restarts, under this same
  document.
