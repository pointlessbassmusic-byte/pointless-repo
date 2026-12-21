# Result: Kalshi weekly 30-year mortgage rate vs daily rate indices (2026-12-21)

Pre-registration: `docs/MORTGAGE_WEEKLY_PREREG_2026-12-21.md`. Code:
`kalshi-engine/src/mortgage_weekly_study.py`, `python -m
src.mortgage_weekly_study [--cache DIR]` and then `--analyse`. Tests:
`kalshi-engine/tests/test_mortgage_weekly_study.py`, which cover the
publication-timing rule, the candle rule and the fee.

## Verdict: FAIL

`OBMMIC30YF` (Optimal Blue's daily 30y conforming index) is **not** a leading
reference for Kalshi's weekly PMMS book. This makes it the ninth measured
non-member. At the primary horizon the book's Brier beats the model's
(t +2.2). The taker rule's mean is positive but not significant (t 1.2), and
the later half of the sample is negative. The verdict is FAIL under the
registered rule both before and after Amendment 1.

## Data

- **Events.** `KXFRM` (`FRM-` tickers, 2021-07-29 .. 2024-02-22, 132 events)
  and `KX30YMORTW` (2026-08-27 .. 2026-12-17, 17 settled events). That is 149
  events, of which 148 map to a FRED `MORTGAGE30US` print. Kalshi had no
  weekly mortgage events between 2024-02 and 2026-08.
- **Dropped.** FRM-23APR20. Its `expiration_value` is 6.43, which is the
  next week's print, but its results agree with FRED's 6.39. It is dropped
  by the registered rule.
- **Amendment 1.** KX30YMORTW-26DEC17 has a blank `expiration_value`, and
  its 27 results agree with FRED's 7.15. It is kept under Amendment 1.
- **Settlement check.** All 853 strikes' results agree with "FRED print >
  K".
- **Candle stamps.** Kalshi stamps candles by END time on both the live and
  historical endpoints. This was checked against 1-minute candles before
  scoring: 103/103 discriminating hours matched END, 0 matched OPEN.
- **Publication lags.**
  - DGS10 for day D appears on D+1 at about 16:17 ET (FRED stamp; four
    ALFRED vintages agree).
  - OBMMIC30YF for D appears on the next business day at about 08:02 ET
    (FRED stamp). ALFRED keeps no vintages for OBMM, so this lag is
    verified on current stamps only. Context arm C pushes it to 18:00.
- **Scored rows.** Two-sided books with the ask in [0.03, 0.97]: 262 rows in
  111 events at H1, and 331 rows in 120 events at H2.

## Primary and secondary arms

The table uses the ceil-to-cent fee on 1-lot orders. "Taker net" is per
contract, with event-clustered standard errors.

| Horizon | Arm | Rows / events | Brier model | Brier book | Diff ± 95% (t) | Trades / events | Taker net ± se (t) | Halves |
|---|---|---|---|---|---|---|---|---|
| **H1** | **OBMMIC30YF (primary)** | 262 / 111 | 0.1737 | 0.1330 | +0.0407 ± 0.0369 (+2.16) | 174 / 86 | +0.0416 ± 0.0352 (1.18) | +0.176 (n 67), **−0.043** (n 107) |
| H1 | DGS10 | 262 / 111 | 0.2253 | 0.1330 | +0.0924 ± 0.0424 (+4.27) | 178 / 87 | +0.0094 ± 0.0360 (0.26) | +0.115, −0.059 |
| H1 | zero change | 262 / 111 | 0.2967 | 0.1330 | +0.1637 ± 0.0475 (+6.76) | 208 / 97 | −0.0284 ± 0.0280 (−1.01) | +0.017, −0.055 |
| H2 | OBMMIC30YF | 331 / 120 | 0.1436 | 0.1161 | +0.0275 ± 0.0331 (+1.63) | 209 / 96 | +0.0577 ± 0.0338 (1.70) | +0.160, +0.013 |
| H2 | DGS10 | 331 / 120 | 0.2095 | 0.1161 | +0.0934 ± 0.0425 (+4.31) | 224 / 96 | −0.0417 ± 0.0310 (−1.34) | +0.049, −0.084 |
| H2 | zero change | 331 / 120 | 0.3000 | 0.1161 | +0.1839 ± 0.0555 (+6.49) | 254 / 104 | −0.0484 ± 0.0273 (−1.77) | +0.026, −0.081 |

- **Horizons.** H1 is min(release − 1 h, close), roughly Thursday 11:00 ET
  since 2022-12. H2 is H1 − 24 h.
- **Halves.** Each sample is split at the median trade date, which is about
  2022-12 in every arm.

### The bar, item by item, for the primary arm

| Requirement | Result | Met? |
|---|---|---|
| At least 60 events | 111 | yes |
| At least 100 trades | 174 | yes |
| Mean > 0 with t ≥ 2 | t 1.18 | **no** |
| Both halves > 0 | second half −4.3c | **no** |
| Model Brier < book Brier | +0.041 worse (CI excludes zero) | **no** |

### Before Amendment 1

The run without KX30YMORTW-26DEC17 gave:

- 256 rows in 110 events;
- Brier 0.1748 (model) vs 0.1352 (book), diff +0.0396 (t +2.05);
- 169 trades, +0.0471 ± 0.0360 (t 1.31);
- halves +0.178 and −0.037.

The verdict was FAIL.

## Context (cannot pass)

| Arm | Brier model / book | Taker net (t), n | Halves |
|---|---|---|---|
| D. Primary arm at the marginal fee | 0.1737 / 0.1330 | +0.0465 (1.32), 174 | +0.182, −0.038 |
| C. OBMM usable only from 18:00 ET on the next business day | 0.1655 / 0.1330 | +0.0732 (2.18), 170 | +0.178, +0.005 |
| B. 2021–22 single strike (32 events) | 0.1854 / 0.2410 | +0.2304 (3.11), 23 | +0.336, +0.133 |
| B. 2022–24 ladder (62 events) | 0.1478 / 0.1253 | +0.0690 (1.42), 84 | +0.111, +0.000 |
| B. 2026 ladder (17 events) | 0.2078 / 0.1071 | −0.0576 (−1.11), 67 | +0.012, −0.121 |

### Exploratory (not registered)

- **Regression.** Regressing (y − mid) on (model − mid) gives β = 0.25 ±
  0.11 at H1 and 0.30 ± 0.12 at H2, with event-clustered errors. The book
  carries most of the weight.
- **The index does track PMMS.** Over all 286 PMMS weeks from 2021-07 on,
  the OBMM model forecasts the print with RMSE 0.047 points, against 0.120
  for "unchanged". The book already uses that information.

## Reading

The daily lock index forecasts PMMS well, but the book has absorbed it. The
apparent edge is concentrated where it cannot be earned now and fades over
time:

- **2021–22 single strike.** This is the "above last week's rate" product.
  It was thin and closed on Wednesday evening, so the book there could be
  slow. It contributes +23c on 23 trades.
- **2022–24 ladder.** Close to zero in its second half.
- **2026 ladder.** This is the only product listed today. Here the book
  beats the model badly (Brier 0.107 vs 0.208, t +3.4) and the taker side
  loses. One likely reason is that traders read faster same-day sources,
  such as Mortgage News Daily's index or live MBS and Treasury prices,
  ahead of OBMM's next-morning posting. This was not tested.

The pattern is the one CLAUDE.md warns about: positive in an early thin
market, then gone as the book matures. Context arm C is "better" with less
information. That is noise on 170 trades, not a reason to delay the index.

## Caveats

- **OBMM may not have been public in 2021–22.** OBMM's publication lag is
  verified only on today's FRED stamp. Whether OBMM was on FRED, and posted
  next-morning, in 2021–22 is unverified. If it was not, the early-period
  "edge" used a value that was not public. This makes the FAIL more secure,
  not less.
- **Products are pooled.** The three products differ: a single strike at
  last week's value, 0.1-point ladders, and 0.01-point ladders. The pooled
  bar mixes them as registered.
- **Few current events.** The current product (`KX30YMORTW`) has only 17
  settled events. A forward record is the only way to measure it further,
  and the H1 numbers above give no reason to start one.
- **Book reads.** The book is the hourly candle's close quote, not a depth
  walk. One-contract orders at the touch are assumed to fill.

## Reproducing

```
cd kalshi-engine
python -m src.mortgage_weekly_study --cache <dir>            # fetch, all raw responses cached
python -m src.mortgage_weekly_study --cache <dir> --analyse  # offline
```

Every request is a public read: Kalshi trade-api v2 and FRED `fredgraph.csv`.
No keys are used and no orders are placed.
