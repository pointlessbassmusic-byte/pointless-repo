# Result: Kalshi weekly TSA check-ins vs a partial-sum model (2026-12-21)

Pre-registration: `docs/TSA_WEEKLY_PREREG_2026-12-21.md`, including
Amendment 1, which was made before any model probability met a price.
Code: `kalshi-engine/src/tsa_weekly_study.py`. Tests:
`kalshi-engine/tests/test_tsa_weekly_study.py`.

## Verdict: FAIL — not a member of the reference-price class

The posted days do not let a model lead the book. Over 201 settled weeks
(2023-01 .. 2026-12-20), the book's Brier is 0.098 against the model's
0.142. The registered taker rule loses 2.9c per contract (t −1.55), and it
loses in both halves. Kalshi's TSA crowd already prices the published days,
and it forecasts the unpublished ones better than a same-weekday YoY model
does. This makes TSA the ninth measured non-member. It belongs to the
"thin crowd against a public number" family that gas (Result 28) also
failed.

## Numbers (primary pool = H3 Thu 12:00 ET + H4 Fri 12:00 ET + H5 close − 2 h)

| arm | rows | events | Brier model | Brier book | diff ± 95% | trades | net / contract ± se | t |
|---|---|---|---|---|---|---|---|---|
| **PRIMARY H3+H4+H5** | 1,479 | 201 | 0.1417 | 0.0977 | +0.0440 ± 0.0179 | 840 (186 ev) | −0.0292 ± 0.0188 | −1.55 |
| H1 Tue 12:00 (1 day posted) | 635 | 196 | 0.1459 | 0.1194 | +0.0265 ± 0.0163 | 337 | −0.0084 ± 0.0240 | −0.35 |
| H2 Wed 12:00 (2) | 619 | 199 | 0.1496 | 0.1068 | +0.0428 ± 0.0219 | 365 | −0.0127 ± 0.0217 | −0.58 |
| H3 Thu 12:00 (3) | 546 | 195 | 0.1442 | 0.1037 | +0.0404 ± 0.0205 | 321 | −0.0167 ± 0.0210 | −0.80 |
| H4 Fri 12:00 (4) | 508 | 191 | 0.1340 | 0.0939 | +0.0401 ± 0.0205 | 283 | −0.0248 ± 0.0220 | −1.13 |
| H5 Sun ~22:00 (4) | 425 | 190 | 0.1478 | 0.0945 | +0.0533 ± 0.0219 | 236 | −0.0514 ± 0.0233 | −2.21 |

- **Halves of the primary taker** (split at 2025-03-02): −0.0445 (354
  trades), −0.0180 (486 trades).
- **By year:** 2023 −0.012, 2024 −0.061, 2025 −0.004, 2026 −0.035. The
  book's Brier beats the model's in every year.
- **Regression.** Regressing (outcome − mid) on (model − mid) over the
  primary rows gives β = 0.075 ± 0.070 (t 1.07, event-clustered). The model
  carries no information the price lacks.
- **Gross of fees** the primary taker is still −1.45c. The mean quoted
  spread is 6.8c.

Checks by the registered rule:
- ≥ 100 trades in ≥ 30 events: met (840 trades, 186 events).
- Mean > 0 with t ≥ 2: not met (−2.9c, t −1.55).
- Both halves positive: not met.
- Model Brier CI upper ≤ +0.002: not met (the diff CI runs +0.026 to +0.062).

## Reported, not eligible to pass

- **Marginal (un-rounded) fee:** −2.4c, t −1.30.
- **Margin 0.02:** −3.2c, t −2.00. **Margin 0.10:** −2.5c, t −1.13.
- **10:00 ET horizons, as first registered (before Amendment 1):** −2.7c,
  t −1.44, Brier 0.140 vs 0.097. So the leak-safety move changed nothing
  material.
- **Revised values in place of first prints:** −3.0c, t −1.61, Brier
  0.145 vs 0.098.
- **Model diagnostics (no prices).** The model is unbiased. Its mean
  relative error is between −0.05% and +0.16% at every horizon, and its
  walk-forward σ matches its realised RMS error: 2.9% at H1, 2.6% at H3,
  1.9% at H4 and H5. But 1.9% of a 2.4 M average is ±46k, about one 50k
  strike step. Its tails are fat: rows where the model says p < 0.1 resolve
  YES 10% of the time, and rows where it says p > 0.9 resolve YES 87% of
  the time. The book's bins are close to calibrated.

## Secondary: daily KXTSAD (73 days, 2026-10-09 .. 12-20)

The noon and close − 2 h horizons are pooled: 402 rows in 72 events.
- Brier: model 0.160, book 0.138 (diff +0.022 ± 0.033).
- Taker: 219 trades in 63 events at −2.8c ± 3.8c (t −0.74), negative in both
  halves.
- By the registered bar this is **FAIL**, not the INCONCLUSIVE the
  pre-registration expected: the series cleared 100 trades and 30 events.
  The sample is still small. Nothing here suggests an edge.

## Data and what was established

- **Kalshi.** Series `KXTSAW` serves both the `TSAW-*` (2023 .. 2024-10-20)
  and `KXTSAW-*` events; `/series/TSAW` lists nothing. 208 events were
  fetched and 207 are in the universe. 9 events came through `/markets` and
  the rest through `/historical/markets`. Hourly candles were read per
  ticker, 3,191 weekly markets in all.
  - Candles are END-stamped: 67 of 67 candles with volume match the trade
    tape over (end − 1 h, end].
  - Kalshi omits an hour's candle when nothing moved: all 22,047 gaps
    reopen at the previous close (Amendment 1.4).
- **Settlement.** Kalshi settles the mean of the Monday–Sunday daily counts
  as first printed. The reconstructed first-print mean equals Kalshi's
  settlement value to the unit on 154 of 224 weeks (median gap 0). The
  revised per-year pages miss by a median of 3,689. The misses come from
  days with no archived first print, plus one Kalshi anomaly: KXTSAW-25APR20
  settled 2,188,786 against a page mean of 2,466,673.
  - `expiration_value` is free text and sometimes garbled (`25,71,565`,
    `26`), so the market `result` is the truth.
- **TSA.** tsa.gov returns 403 (Akamai) to this sandbox, so all TSA numbers
  come from the Internet Archive:
  - the per-year pages 2021–2025 and the 2026 page, 2,180 days in all;
  - 266 daily snapshots of the main page (and of the pre-2022 URL
    `/coronavirus/passenger-throughput`).

  The Wayback Machine throttled and then refused connections after about
  280 of about 1,165 planned snapshots (Amendment 1.3). As a result 766
  days have no first print within 14 days and fall back to the revised
  value: 219 in 2022, 29 in 2023, 44 in 2024, 81 in 2025 and 74 in 2026.
  The rest are 2021 baseline days. The revised-values variant above shows
  this does not move the result.
- **Posting time.** TSA's page says the numbers are "updated Monday through
  Friday by 9 a.m."; Monday posts Friday through Sunday. Kalshi's KXTSAD
  determinations put the typical posting at 09:15–09:30 ET, with about 8 of
  73 days after 10:00. Columbus Day week 2026 ran up to 13 h late, so the
  decisions moved to 12:00 ET and determinations delay a day when they are
  later (Amendment 1.1–1.2).
  - Thanksgiving week 2026 posted on the holiday and on the weekend. The
    rule ignores that, which is conservative.
  - The snapshots delayed the rule on 11 days and saw a day before its rule
    time on 35.
  - Late in the week the model knows Monday to Thursday (4 of 7 days) at
    both H4 and H5. Nothing new is posted between Friday 09:00 and the
    Sunday close.

## Caveats

- The archive snapshots are taken in the ET evening, so they cannot catch a
  same-morning posting delay before 2026-10-09, when KXTSAD determinations
  begin. Any such leak would favour the model, and the model still lost.
- Last-year values come from the revised per-year pages. They were final
  long before each decision.
- The fee is today's quadratic formula, ceiled per one-contract order. The
  2023-24 fee schedule may have differed, but the result is negative even
  gross of fees.
- The model is the naive one the hypothesis named. It makes no holiday
  alignment, and Thanksgiving, Christmas and July 4 shift against d − 364.
  A better forecaster of Friday to Sunday might do better. That would be a
  new model, needing a new registration, and would be judged against a book
  that already scores 0.094 at H4/H5.
- Reproduce with `python -m src.tsa_weekly_study --analyse --cache <dir>`.
  The cache for this run was built in the session scratchpad from the
  module's own `fetch_kalshi` (via a disk-cached fetcher). `tsa.json` was
  assembled from the downloaded archive pages with the module's
  `parse_page` / `snapshot_record`, because the archive refused
  `fetch_tsa`'s live CDX calls at the end.
