# Does Polymarket US lag Polymarket main? (pre-registered, 2026-12-22)

Committed with its scorer (`scripts/us_main_lag.py`) before anyone has
run it on the data.

## Why this candidate

Only one reference-price edge has held up in this repo. In it, a deep
market prices the *identical* event against a crowd that is thin next to
it: fed-funds futures against the Fed decision buckets (CLAUDE.md, "What
resolved data says about edges").

Polymarket main and Polymarket US list the same games. Main is the deep,
global book. US is the newer, thinner, US-only venue: its October NBA
touch held about 2,500 contracts. Kalshi against US was tested once
(ledger, 2026-10-14) on 60 minutes of books, which is too short to read.
Main against US has never been tested.

The data already exists. The box's queue recorder
(`sportsbot-queuelog.service`, `data/queue_forward.sqlite`) has sampled
the US book, main's book and Kalshi's book every 30 s, in the US
venue's own long frame, for every US game starting within 12 h, since
2026-10-20.

## Construction

* **Games.** Every game in `games` with both `us` and `pm` samples, and
  every sample with `ts` before 2026-12-22 00:00Z. The cut is fixed, so
  later recording cannot move the answer.
* **Pre-start only.** Signals and entries need `ts ≤ start_ts − 120 s`.
  The start is the US venue's own `gameStartTime`.
* **US close.** The mid of the last US sample before the start. It must
  be two-sided, with spread ≤ 0.05 and mid in (0.03, 0.97); otherwise the
  game is dropped.
* **Reference.** Main's mid from its sample nearest the US sample, within
  15 s, two-sided, with spread ≤ 0.03.
* **Signal at US sample k.**
  * Buy long when main mid − US ask ≥ θ.
  * Buy short when US bid − main mid ≥ θ.
* **Entry at the next US sample k+1**, which must be at most 90 s later:
  * long at ask(k+1), if main mid(k) − ask(k+1) ≥ θ still holds;
  * short at 1 − bid(k+1), if bid(k+1) − main mid(k) ≥ θ;
  * the touch must hold at least 10 contracts.

  Next-sample entry is deliberately conservative. Each pass reads the US
  book before main's, so a same-pass entry would trade on a main quote
  read seconds after the US quote it buys.
* **Value per contract.** The side's US close minus the entry price,
  minus the full US taker fee 0.0695 × p × (1 − p) at the entry price.
  The 70% rebate that runs to 2026-12-31 is ignored. This is closing-line
  value: holding to the start pays no exit fee.
* **Spacing.** After an entry on a game-side, that game-side takes no new
  entry for 10 minutes.
* **Intervals.** 95% game-clustered bootstrap, 2,000 draws, seed 19.

## The bar (primary: θ = 0.03, reference main)

**PASS** needs all three:

1. At least 100 entries in at least 40 games.
2. Mean net CLV per contract > 0, with the 95% lower bound > 0.
3. Both halves of the entries, split at the median entry time, have
   mean > 0.

Anything else is a **FAIL**.

## Reported, not part of the bar

* θ = 0.02 and θ = 0.05.
* Kalshi as the reference in place of main.
* Marks against the US mid at +90 s and +7.5 min, in place of the close.
* Same-sample entry, as the optimistic bound.
* Results per sport.
* Follow-through: the share of the gap the US mid closes toward main's
  mid within 90 s and 7.5 min, regressed on the gap. Descriptive only.

## What a verdict does

* **PASS.** A proposal to the operator only. A taker arm on Polymarket US
  needs new code, the `pre-live-gate` checklist and a new `golive.sh`
  approval. It would start at $1 inside the $97 strategy budget, and only
  after a forward paper record confirms the result on data after the cut.
* **FAIL.** A ledger row, and nothing is built.
