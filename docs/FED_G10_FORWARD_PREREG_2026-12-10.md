# Pre-registration: the Fed/G10 decision rule's forward record (2026-12-10)

Written before any December 2026 row has fired or settled. The first twelve
rows (2026-10-22 .. 11-05) were recorded with no bar set in advance; they
are reported beside the registered sample and never pooled into its verdict.

## The rule (unchanged, as recorded)

`arb-scanner/src/fed_watch.py` and `cb_watch.py`: a decision bucket whose ask
is >= 0.90 within 7 days of the decision while the other venue's mid is
>= 0.85; the first price seen is the entry; one row per (bank, meeting,
bucket, venue); settled from the venues' own results. Fed, ECB, BoE, BoJ,
BoC, RBA, RBNZ; `two_venue` rows only. `single_venue` rows are scored apart.

## The sample

- Every `two_venue` row first recorded on or after 2026-12-10.
- The unit is the **meeting** (a bank's decision), not the row: the two
  venues' rows on one meeting win or lose together.
- A meeting whose window was open on a day the recorder did not run is
  still counted if a later run inside the window recorded it, at the price
  that run saw. A meeting never recorded is not counted and not backfilled.

## The statistic and the bar

Read once, at the first of: **60 settled meetings**, or **2027-12-31**.

- `L` = meetings lost (the bucket did not pay).
- `r` = mean net return per row, after each venue's own fee.

**PASS** (the rule goes to `pre-live-gate`; it is not funded by this alone):
`L <= 1` in at least 60 settled meetings **and** `r > 0`. With one loss in
60 the one-sided 95% upper bound on the surprise rate is 7.7%, near the
breakeven at the entries seen so far (4–8%), so a pass is the minimum
evidence, not proof.

**FAIL:** `L >= 3` at any time (the read is brought forward to that day),
or `r <= 0` at the read.

**INCONCLUSIVE:** anything else, including fewer than 60 settled meetings on
2027-12-31. An inconclusive read funds nothing.

## Recorder schedule (note of 2026-12-22)

The hour a row is recorded at was never chosen. The recorder was scheduled
once a day at 12:51 UTC, but GitHub starts a scheduled run when it has
capacity: the six scheduled runs of 2026-12-16 .. 12-21 started between
17:21 and 21:26 UTC, 4.5 to 8.5 hours late. A late run cannot record a
price from after a decision (a fire needs a positive lead to the venue's
close), but a bucket that first crosses 0.90 on its last day is missed.

From 2026-12-22 the workflow asks for two runs a day, 00:51 and 12:51 UTC.
This changes how often the recorder looks, not the rule: `min_price`,
`max_lead_days`, the venue-agreement gate, the statistic and the bar are
as registered above. It is still one writer on one record, and a row's
first price is never rewritten. Each row's `detected_at` is the clock of
the run that recorded it, and both reports print the hours and the
shortest lead recorded. Rows from 2026-12-22 on may sit at shorter leads
than earlier ones for this reason alone; no row is dropped or re-timed.

## What is not allowed

- Changing `min_price`, `max_lead_days` or the venue-agreement gate.
- Dropping a bank after seeing its result (the RBNZ October loss stays in
  the descriptive record; the registered sample starts clean for all seven).
- Reading the verdict early because the running tally looks good.
- Any live order on this rule before a PASS and the gate.

The verdict goes to `docs/research_ledger.json` as a new row on the read
date. Interim tallies are descriptive.
