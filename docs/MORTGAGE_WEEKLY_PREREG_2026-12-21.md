# Pre-registration: Kalshi weekly 30-year mortgage rate vs daily rate indices (2026-12-21)

Written before any Kalshi price in these series was fetched or scored. Up to
this point the data touched was: the market listing (tickers, open/close
times, strikes, results, `expiration_value`), the series fee settings, the
three FRED series below, and FRED's/ALFRED's update stamps for them. No
candle has been requested.

## Question

Is a free daily mortgage-rate index, published before Freddie Mac's weekly
PMMS release, a **leading reference** for Kalshi's weekly 30-year mortgage
book? PMMS is a Mon–Wed average of 30-year conforming rates; Optimal Blue's
daily 30-year conforming lock index (FRED `OBMMIC30YF`) prices nearly the
same object one business day behind. If the thin Kalshi crowd under-uses it,
a model built on it beats the book. This is the "thin crowd against a public
number on the identical quantity" property CLAUDE.md names for the reference
class (one member: fed-funds futures vs FOMC buckets; eight non-members).

## Data

- **Events.** Every settled event of Kalshi series `KXFRM` (its events carry
  `FRM-` tickers, 2021-07-29 .. 2024-02-22, 132 events) and `KX30YMORTW`
  (2026-08-27 .. 2026-12-17, 17 settled events), read from `/events` and
  `/historical/markets`. The 2021–22 events are a single "above last week's
  rate" market (strike in the ticker, `T2.80`; no `strike_type`); later ones
  are ladders of "above K" strikes. All are scored, pooled.
- **Truth.** Each market's own `result` (YES iff PMMS > K). The event's PMMS
  week is the earliest FRED `MORTGAGE30US` date on or after the event's
  close date in US/Eastern. An event whose `expiration_value` differs from
  that FRED value by more than 0.005 is dropped and counted.
- **References** (FRED, keyless `fredgraph.csv`):
  - `OBMMIC30YF` (Optimal Blue 30y conforming, daily) — **primary**.
  - `DGS10` (10-year Treasury CMT, daily) — secondary, cannot pass.
  - `MORTGAGE30US` (PMMS itself) — the prior print, known since last week.
- **Publication rule (no value before it was public).** A daily value dated
  D becomes usable at a fixed clock time on the first US business day after
  D (weekday, not a federal holiday):
  - `OBMMIC30YF`: 09:00 ET. Evidence: FRED's page shows the 2026-12-18
    (Fri) value "Updated Dec 21, 2026 7:02 AM CST" (08:02 ET Monday), and
    the 2026-12-21 value absent at 17:42 ET on 2026-12-21. ALFRED keeps no
    vintages for this series, so this lag is verified on current stamps
    only (a caveat, see Context arm C below).
  - `DGS10`: 16:30 ET. Evidence: FRED "Updated Dec 21, 2026 3:17 PM CST"
    with the 2026-12-18 value last; ALFRED vintages 2026-12-16 / -17,
    2025-06-12 and 2023-05-11 each end on the previous business day.
  - PMMS week t−1: known from its own release.
- **Release instant R.** PMMS release date at 10:00 ET for release dates up
  to 2022-12-08 and 12:00 ET after (Kalshi's close moved from 09:55 to
  11:55/11:59 ET between the 2022-12-08 and 2022-12-15 events).
- **Decision times.**
  - **H1 (primary):** `T1 = min(R − 1 h, market close)`. For the 2021 events
    that closed on Wednesday evening this is the close itself, so the model
    gets nothing published after the book stopped trading.
  - **H2:** `T2 = T1 − 24 h` (about Wednesday late morning).
- **Book.** Kalshi hourly candles (`period_interval=60`; historical ones
  via `/historical/markets/{t}/candlesticks`, which carry `close` rather
  than `close_dollars`). The quote at T is the `yes_bid`/`yes_ask` close of
  the latest candle whose `end_period_ts` ≤ T and ≥ T − 6 h. Before
  scoring, the stamp is checked on at least one market against 1-minute
  candles: if hourly candles turn out to be stamped by OPEN time, they are
  re-keyed by close (`end = stamp + 3600`) before this rule is applied.
- **Rows.** Two-sided (`bid < ask`) with the ask in [0.03, 0.97] (the gas
  study's filter).

## Model (primary, fixed now)

For PMMS week t with Mon–(release−1) window `W_t` (Mon–Wed for a Thursday
release, Mon–Tue for a Wednesday one), at decision time T:

- `x_t(T)` = mean of the reference's values dated in `W_t` that are usable
  at T; if none is usable yet, the latest value usable at T.
- `x_{t−1}` = mean of the reference's values dated in `W_{t−1}`.
- `Δx_t = x_t(T) − x_{t−1}`.
- `μ_t = PMMS_{t−1} + β_t · Δx_t`.
- `β_t`, `σ_t` are fitted on the **104 PMMS weeks before t** (at least 52, or
  the event is skipped) with each training week's `Δx_s` built with the same
  clock offset from its own release date as T has from t's (so the same
  information pattern), regressing `PMMS_s − PMMS_{s−1}` on `Δx_s` through
  the origin. `σ_t` = residual sd (n − 1), floored at 0.02 points.
- PMMS is published to 2 decimals and the strikes sit on that grid, so
  `P(YES) = 1 − Φ((K + 0.005 − μ_t) / σ_t)`, clipped to [0.001, 0.999].

Secondary arms (reported, cannot pass): the same model on `DGS10`; the zero-
change model (`μ_t = PMMS_{t−1}`, σ from the same 104 weeks of changes).

## Scoring

1. **Brier.** Model vs book mid on every row, as an event-clustered paired
   difference with a 95% CI, at H1 and H2.
2. **Taker rule** (gas study's rule):
   - Buy YES at the ask when `p − ask ≥ 0.05`.
   - Buy NO at `1 − bid` when `(1 − p) − (1 − bid) ≥ 0.05`.
   - One contract per order, net of Kalshi's taker fee as charged on that
     order: `ceil_to_cent(0.07 · P · (1 − P))` (series `fee_multiplier` is 1
     on both series, read 2026-12-21), i.e. $0.01 or $0.02 per contract.
     The marginal fee `0.07·P·(1−P)` is reported alongside as context.
   - Settled at the market's own result. Errors clustered by event.

**PASS** (primary = OBMMIC30YF model at H1) requires all of:
- at least 60 scored events and at least 100 taker trades;
- a mean net return per contract > 0, with an event-clustered t ≥ 2;
- the same (positive) sign in each chronological half (split at the median
  trade date);
- the book's Brier beaten: model − book Brier < 0, with the CI upper bound
  ≤ +0.002.

**INCONCLUSIVE**: fewer than 60 scored events or fewer than 100 trades —
unless the model's Brier is worse than the book's with event-clustered
t ≥ 2, which is a **FAIL** (a model the book beats is not a leading
reference). Anything else is **FAIL**. A PASS buys a recorder and a
pre-live gate, not an executor.

## Context (reported, cannot pass anything)

- A. H2 for every arm.
- B. Per product (2021–22 single-strike, 2022–24 ladder, 2026 ladder).
- C. The primary model at H1 with the OBMM publication pushed to 18:00 ET on
  the next business day (so Wednesday's value is never used on Thursday
  morning) — the guard against an unverified lag.
- D. Taker returns at the marginal fee.

No other thresholds, windows, decision times or model variants will be
scored against this verdict. Anything run afterwards is exploratory and is
labelled as such; any change made after looking at returns is recorded
below as an amendment, with both results reported.

## Amendments

Pre-scoring data checks (done after this doc was written, before any return
was computed; no rule changed):
- Candle stamps: on 66 live-endpoint hours and 37 historical-endpoint hours
  where the two readings differ, the hourly candle's close equals the last
  1-minute candle ending inside `(end − 1 h, end]` every time and the next
  hour's never. Kalshi stamps candles by END; no re-keying needed.
- FRED's `fredgraph.csv` answers an empty date range with the whole series
  (which the sandbox proxy cuts off), so FRED is read from 2017, the year
  `OBMMIC30YF` starts. FRED also drops requests carrying the study's custom
  User-Agent; FRED reads go out with a generic one.

**Amendment 1 (made after the first scored run was seen).** The code dropped
an event whose `expiration_value` is blank (KX30YMORTW-26DEC17: all 27
results present). The rule above drops only a value that *differs* from
FRED; a blank one is not a mismatch. Fixed to keep an event with no value
when every strike's result agrees with FRED's print (here 7.15). One event,
six H1 rows. Both runs are reported in the result doc; the verdict is the
same (FAIL) in both. FRM-23APR20 stays dropped as registered: its
`expiration_value` 6.43 is the following week's print, while its results
agree with FRED's 6.39.
