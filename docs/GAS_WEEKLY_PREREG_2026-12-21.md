# Pre-registration: Kalshi weekly gas markets vs AAA's daily print (2026-12-21)

Written before any candle or quote in these series was fetched. Up to this
point the data touched was metadata: `/series` records (settlement sources,
fee type), market lists (tickers, open/close times, strikes, rules text,
`result`, `expiration_value`, volume) and the first lines of four FRED
weekly gasoline CSVs, read to identify the settlement series. No price,
candle or model-vs-book number had been computed.

The cousin that failed: EDGE_VERDICT Result 28 (`GAS_DAILY_PREREG_2026-10-26.md`):
Kalshi's daily AAA ladder against yesterday's AAA print, book Brier 0.087
vs model 0.245, taker −6c/contract (t −4.9). The crowd prices from live
pump prices. This study asks whether that holds a week out, and whether a
daily average leads a weekly book that settles on a different survey.

## What the series are (from the rules text)

| series | settles on | close | events in the API |
|---|---|---|---|
| `KXGAS` ("Gas weekly", tickers `GAS-…`) | EIA weekly retail price, **"All Grades – Conventional Areas"** for the survey Monday (not regular, not GASREGW). FRED `GASALLCOVW` matches every `expiration_value` checked (2021-08-02 3.134, 2022-06-13 4.916, 2023-09-18 3.811) | Monday 16:59 ET (Tuesday after a holiday), just before EIA's release | 109 events, **2021-08-02 … 2023-09-18**, 1–10 strikes |
| `KXAAAGASW` ("US gas price up", tickers `AAAGASW-…`, `KXAAAGASW-…`) | AAA US average regular on the Monday ("strictly greater than $K on <Monday> according to AAA") | Sunday 23:59 ET (Monday 03:59/04:59Z) — before AAA publishes Monday's figure | 152 events 2023-10 … 2026-12; one strike per event until 2026-02, a 14–39 strike ladder from 2026-03-02 |
| `AAAGASW` | no events under this ticker; its markets are listed under `KXAAAGASW` | | |

AAA daily history comes, as in the daily study, from the settled
`expiration_value` of each `KXAAAGASD` daily event (the `AAAGASD-…-US`
events listed under it). Coverage: 2023-09-18 … 2023-10-20 with gaps,
two days in 2024-05, then every day from **2026-03-26**.

## Arm E (the brief's hypothesis): KXGAS vs AAA — registered as infeasible

Model as briefed: `EIA_t = EIA_{t−1} + β·(AAA_Mon,t − AAA_Mon,t−1) + ε`, β and
σ fitted walk-forward on prior weeks only, decision Monday close − 2 h
(AAA's Monday figure public since the morning; EIA's survey of that
morning not yet released). It needs AAA daily values on the Mondays of
2021-08 … 2023-09. The named source has none before 2023-09-18: the one
overlapping week is `GAS-23SEP18` (with no prior AAA Monday to difference
against). No keyless AAA history is known. **Verdict fixed now:
INCONCLUSIVE (no reference data).** It is not rescued with a different
reference after the fact.

## Arm E′ (secondary, cannot pass): KXGAS vs EIA's own last print

Same series, decision the hourly candle ending at or before close − 2 h,
within 1 h. Truth and history from FRED `GASALLCOVW` (survey-Monday
stamps; a value dated D is used only for events surveyed after D, i.e.
after it was released). Model: `EIA_prev + μ`, μ = mean of the 4 latest
weekly changes, σ = sd of (Δ − μ) over the 26 latest prior weeks (≥ 12,
floor $0.002). Strike parsed from the rules text ("strictly greater than
$K"). Reported with the same Brier and taker numbers; it carries no AAA
information, so it tests nothing but book calibration and cannot pass.

## Arm W (primary, the testable weekly cousin): KXAAAGASW vs AAA's daily prints

- **Events.** Every settled `KXAAAGASW-26…` ladder event (strike_type
  `greater`) whose target Monday T is priceable by the model below.
  Single-strike events before 2026-03 have no AAA daily history and drop out.
- **Truth.** Each market's own `result`. The AAA series `V_d` is the
  `KXAAAGASD` settlement for date d.
- **Publication rule (no look-ahead).** `V_d` is known at decision time τ
  only if τ − 5 h (UTC, i.e. US Eastern *standard* time) is on or after
  12:00 on date d. That is conservative in daylight time.
- **Decision horizons** (C = the event's close, Sunday 23:59 ET), each the
  hourly candle with `end_period_ts` ≤ τ and τ − end ≤ 1 h; candle stamps
  are checked against the trade tape before scoring:
  - **H1**: τ = C − 2 h (Sunday ~22:00 ET). Last known L = Sunday, h = 1 day.
  - **H4**: τ = C − 74 h (Thursday ~22:00 ET). L = Thursday, h = 4.
  - **H6**: τ = C − 122 h (Tuesday ~22:00 ET). L = Tuesday, h = 6.
  L = the latest date known under the publication rule; the row is skipped
  if `V_L` is missing or T − L ≠ the nominal h.
- **Model (fixed now).**
  - Daily changes `Δ_s = V_s − V_{s−1}`; `μ(L)` = mean of the 5 latest Δ
    ending at L (as the daily study).
  - h-day residuals `r_s = V_s − V_{s−h} − h·μ(s−h)` for every s ≤ L
    (fully realised by τ). σ_h(L) = population sd of the 60 latest, floor
    $0.002; at least 20 residuals or the row is skipped.
  - `P(V_T > K) = 1 − Φ((K − V_L − h·μ(L)) / σ_h(L))`.
  - Secondary: zero drift (μ = 0). Reported, cannot pass.
- **Rows.** Two-sided quote (`yes_bid` < `yes_ask`), ask in [0.03, 0.97].

## Scoring (all arms)

1. **Brier**, model vs book mid, per horizon and pooled, as an
   event-clustered paired difference with a 95% CI.
2. **Taker rule.** YES at the ask when `p − ask ≥ 0.05`; NO at `1 − bid`
   when `(1 − p) − (1 − bid) ≥ 0.05`. One contract per order. Net of
   Kalshi's taker fee **rounded up to the cent per order**,
   `ceil(0.07·P·(1−P)·100)/100` for a one-contract order (fee_multiplier 1
   on both series; `sportsbot/exchanges/kalshi.py` `kalshi_taker_fee`).
   Paid at the market's own result. The marginal fee `0.07·P·(1−P)` is
   reported as a sensitivity and decides nothing.
3. t statistics clustered by event (an event's strikes and horizons share
   one cluster). Halves split at the median trade date.

**PASS (Arm W)** requires all of, on the pooled H1+H4+H6 trades:
- at least 100 taker trades in at least 20 distinct events;
- mean net per contract > 0 with event-clustered t ≥ 2;
- a positive mean in each chronological half;
- pooled model Brier no worse than the book's (paired diff CI upper ≤ +0.002).

**FAIL**: the trade-count floor is met and any other condition fails.
**INCONCLUSIVE**: fewer than 100 trades or fewer than 20 trade events.
Per-horizon lines are reported but cannot turn a pooled FAIL into a PASS.
A PASS buys a recorder and the pre-live gate, not an executor.

## Data notes added after the fetch began, before any row was scored

- **Candle stamps verified.** On three KXAAAGASW-26DEC21 strikes, 64 of 65
  hourly candles' `price.close` equal the last trade in (end − 1 h, end];
  27 of 54 equal the last trade in the following hour. `end_period_ts` is
  the period's close, as the registered rule assumes.
- **Historical candles are sparse.** `/historical/.../candlesticks` returns
  no candle for many quiet hours (gaps of 2–30 h in a 126 h window), so the
  registered "candle ended within 1 h of τ" rule drops quiet strikes. The
  registered rule stays primary. Exploratory only, decided now: the same
  scoring with the latest candle ending ≤ τ and within 24 h (the quote
  carried forward through quiet hours). It cannot change the verdict.
- **KXGAS strike labels.** Untyped 2021 KXGAS markets whose ticker strike
  (`-A<K>`) and rules-text strike disagree (three markets) are dropped. The
  check that found them compares settled value, strike and result. It uses
  no prices.

No other margins, horizons, drift windows, σ windows or fee treatments
will be scored against this verdict. Anything run afterwards is
exploratory and labelled as such; any change after seeing returns is an
amendment, reported beside the registered number.
