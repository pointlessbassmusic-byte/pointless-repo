# Result: Kalshi weekly gas markets vs AAA's daily print (2026-12-21)

Pre-registered in `docs/GAS_WEEKLY_PREREG_2026-12-21.md`, written before any
candle was fetched. The code is `kalshi-engine/src/gas_weekly_study.py`.
Run `python -m src.gas_weekly_study --cache DIR` to fetch, then
`--analyse --cache DIR`. The tests are in `kalshi-engine/tests/test_gas_weekly_study.py`.

**Verdict.**
- **Arm W (KXAAAGASW): FAIL.**
- **Arm E (KXGAS vs AAA): INCONCLUSIVE.** There is no reference data for it.
- **Arm E′:** secondary, so it cannot pass. It also loses.

AAA's daily print does not lead the weekly book. It does not lead at one,
four or six days out. The model's information is a subset of the book's.
This is the ninth measured non-member of the reference class, and it
belongs to the same reverse class as Result 28.

## What was tested

| arm | market | settles on | reference | events |
|---|---|---|---|---|
| W (primary) | `KXAAAGASW` weekly ladder | AAA US regular on the Monday | AAA daily prints up to the decision (`KXAAAGASD` settlements) | 38 scored, 2026-04-06 … 12-21 |
| E (as briefed) | `KXGAS` "Gas weekly" | EIA **All Grades – Conventional Areas** for the survey Monday (= FRED `GASALLCOVW`, not GASREGW) | AAA's Monday print | 0: KXGAS ran 2021-08 … 2023-09-18, and Kalshi's AAA history starts 2023-09-18 |
| E′ (secondary) | `KXGAS` | same | EIA's previous week plus a 4-week drift | 59 scored, 2021-11 … 2023-09 |

`AAAGASW` has no events of its own. Its 2023–25 single-strike markets are
listed under `KXAAAGASW`, and they predate the AAA daily history, so they
drop out.

**Arm W model.**
- `P(V_T > K) = 1 − Φ((K − V_L − h·μ_L)/σ_h)`.
- μ is the mean of the 5 latest daily changes.
- σ_h is the sd of the 60 latest realised h-day residuals.
- The decision points are close − 2 h, − 74 h and − 122 h: Sunday,
  Thursday and Tuesday at about 22:00 ET, so h = 1, 4 and 6 days.
- A day's AAA figure counts as public from 12:00 US Eastern *standard* time.

On its own errors the model is calibrated. Its standardised residual sd is
1.05 at h = 1, 0.99 at h = 4 and 1.00 at h = 6, over about 250 days each.

## Numbers (registered rule)

The taker rule:
- buys at the ask, or NO at 1 − bid, when the edge is ≥ 0.05;
- trades one contract per order;
- pays the fee ceiled to the cent per order;
- clusters t by event.

| Arm W | rows | Brier model | Brier book | diff (95% CI) | trades | mean net / contract ± se | t | halves |
|---|---|---|---|---|---|---|---|---|
| **pooled (verdict)** | 645 / 38 ev | 0.2212 | 0.1220 | +0.0992 ± 0.0352 | 492 / 38 ev | **−2.59c ± 2.62c** | **−0.99** | −0.15c / −4.96c |
| H1 (close − 2 h, h = 1) | 108 | 0.2671 | 0.0691 | +0.1980 ± 0.0675 | 94 | −3.54c ± 2.10c | −1.69 | −3.96c / −3.16c |
| H4 (close − 74 h, h = 4) | 211 | 0.2288 | 0.1362 | +0.0926 ± 0.0631 | 165 | −2.28c ± 4.27c | −0.54 | +3.89c / −8.24c |
| H6 (close − 122 h, h = 6) | 326 | 0.2011 | 0.1304 | +0.0708 ± 0.0416 | 233 | −2.42c ± 4.32c | −0.56 | +0.38c / −5.07c |
| zero-drift secondary, pooled | 645 | 0.2267 | 0.1220 | +0.1046 ± 0.0389 | 507 | −2.27c ± 3.02c | −0.75 | −3.15c / −1.43c |

The pooled result fails on three counts:
- the mean is below zero;
- t is under 2;
- the book beats the model on Brier, with a CI that excludes zero.

With the marginal fee (sensitivity) the pooled mean is −2.08c (t −0.79).

Two exploratory checks, run after the verdict:
- **Regression.** Regressing (outcome − mid) on (model − mid), event-clustered,
  gives β −0.10 ± 0.04 at H1, +0.02 ± 0.14 at H4, +0.04 ± 0.12 at H6 and
  −0.01 ± 0.07 pooled. The model adds nothing to the price at any horizon.
- **Quote carry-forward.** Carrying quotes forward through quiet hours for up
  to 24 h, as the prereg data note allows, gives 656 rows, Brier diff +0.0995
  and 497 trades at −2.62c (t −1.01). The answer is the same.

**Arm E′ (KXGAS, close − 2 h).**
- 76 rows in 59 events.
- Brier: model 0.3296 vs book 0.1066, diff +0.2230 ± 0.0748.
- 62 trades at −9.58c ± 4.02c (t −2.38), halves −12.4c / −6.8c.

The EIA book on Monday afternoon already knew the survey's direction. EIA's
own last print was far behind it.

## Reading

- **The weekly book knows more than AAA's prints.** One day out (H1) the
  book's Brier is 0.069. That matches Result 28's 0.087 on the daily ladder,
  which prices the same Monday figure.
- **The gap narrows at four to six days but never closes.** It is 0.07–0.09,
  with CIs excluding zero at H6 and pooled. The crowd prices from live pump
  prices, and almost certainly from RBOB futures as well. AAA's published
  number lags both.
- **The briefed hypothesis (Arm E) could not be tested.** AAA's daily average
  is public Monday morning, before EIA's Monday-afternoon release, and the
  two surveys measure nearly the same pumps. But the only EIA-settled weekly
  series, KXGAS, ended in September 2023, and the named source has no AAA
  history before then. Arm E′ shows the KXGAS book was already far ahead of
  EIA's previous week at close − 2 h. A live AAA Monday print is exactly the
  kind of thing such a book reads, so the prior for Arm E is poor. It is
  still unmeasured, and the verdict is INCONCLUSIVE, not FAIL.

## Data problems and caveats

- **Small, single-regime sample.**
  - There are 38 events, all in 2026-04 … 12.
  - H1 starts 2026-04-06. H4 and H6 start 2026-04-20, because σ warm-up
    needs 20 realised h-day residuals from AAA history that begins 2026-03-26.
  - Strikes and horizons within an event are strongly correlated, and the
    t statistics are clustered by event.
- **Sparse historical candles.**
  - `/historical/.../candlesticks` omits quiet hours. Gaps of 2–30 h appear
    inside a 126 h window.
  - The registered rule (a candle that ended at or before τ, within 1 h)
    drops those strikes.
  - The exploratory carry-forward changes nothing.
  - Candle stamps were checked against the trade tape. In 64 of 65 candles,
    `price.close` is the last trade in (end − 1 h, end], so `end_period_ts`
    is the close.
- **Settlement oddities.** Each market's own `result` was used as truth
  throughout.
  - `KXAAAGASW-26JUL13` settled at 3.8760, while the daily ladder settled
    3.872 for the same Monday. That is the only one of 39 overlapping
    Mondays that disagrees.
  - `GAS-23MAY15` settled at 3.647, against EIA/FRED's 3.499.
  - `GAS-21SEP06` has a settlement value of 0.
  - Three untyped 2021 KXGAS strikes have a ticker strike that disagrees with
    the strike in their rules text. They were dropped before scoring:
    `GAS-21AUG30-A3.11`, `-A3.135` and `GAS-21OCT04-A3.168`.
  - Three KXGAS holiday-Tuesday tickers (21OCT12, 22JAN18, 22FEB22) have no
    same-stamped FRED week. The model skips them rather than read the survey
    it settles on.
- **Thin KXGAS candles.** Only 207 of 467 markets have any candle in the
  final 4 h.
- **Fees.** The fee is ceiled per one-contract order, as registered. That is
  harsher than a large order, but the marginal-fee sensitivity is also
  negative.
- **Process.** No margins, horizons or windows were changed after the
  returns were seen. Two code changes were made after the fetch and before
  any score:
  - the strike-disagreement drop;
  - a longer 429 backoff in the fetcher.
