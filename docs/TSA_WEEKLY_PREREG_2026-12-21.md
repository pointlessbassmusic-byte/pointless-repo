# Pre-registration: Kalshi weekly TSA check-ins vs a partial-sum model (2026-12-21)

Written before any model probability was compared with any Kalshi price.
Up to this point the data touched was: the series and event listings
(tickers, open/close times, strikes, rules text, results, settlement values,
volumes), TSA's archived passenger-volume pages, and one market's candles
against its own trade tape to check how candles are stamped (below).

## Question

Does Kalshi's weekly TSA ladder (series `TSAW`, renamed `KXTSAW` from
2024-10-27; "If weekly average TSA airport screenings are above K for the
week ending <Sunday> ... then Yes") misprice a weekly average whose first
days are already public? TSA posts each day's checkpoint count on
tsa.gov/travel/passenger-volumes. If the crowd is slow to fold the posted
days in, a model that adds the posted days to a forecast of the rest leads
the book: the reference-price property CLAUDE.md names (a free public number
on the identical quantity, against a thin crowd).

## Facts established before registration

- **Settlement.** The week is Monday-Sunday, ET. The market settles on the
  mean of the seven daily counts **as first published**: of 255 events
  (2022-2026) with a parseable settlement value, 44 equal the mean of TSA's
  later (revised) per-year pages to the unit and nearly all the rest sit
  below it (by ~0.4% in 2022-23, ~0.03% typically from mid-2024), as first
  prints revised upward would; the daily `KXTSAD` rules say so explicitly:
  "Only the first published value is used". The Kalshi `result` (yes/no) is the
  truth; `expiration_value` is free-typed and sometimes garbled
  (`25,71,565`, `26`) and is not used.
- **Trading window.** Since 2024 a week's ladder opens Monday ~10:00 ET and
  closes Sunday 23:59 ET (`close_time`). 2023 ladders opened mid-week.
- **Publication.** TSA's page: "Passenger travel numbers are updated Monday
  through Friday by 9 a.m. Travel numbers during holiday weeks though may be
  slightly delayed." So Monday 09:00 ET posts Friday, Saturday and Sunday;
  Tuesday posts Monday; ... Friday posts Thursday. An archived snapshot from
  Saturday 2026-12-19 20:15 ET shows Thursday 12-17 as the latest day; one
  from Monday 12-21 11:17 ET shows Sunday 12-20. At the Sunday close the
  crowd knows Monday-Thursday: 4 of the 7 days.
- **TSA data source.** tsa.gov returns 403 (Akamai) to this sandbox. All TSA
  data come from the Internet Archive's Wayback Machine copies of
  tsa.gov/travel/passenger-volumes (and its predecessor
  tsa.gov/coronavirus/passenger-throughput): the per-year pages
  `/passenger-volumes/<year>` for 2021-2025 and the 2026 page, plus the first
  archived snapshot of each UTC day from 2021-12 on (the "vintage" pages).
- **Candles.** Kalshi hourly candles are stamped by their END
  (`end_period_ts`): on KXTSAW-26DEC13-A2.25, 67 of 67 candles with volume
  match the trade tape summed over (end - 1 h, end], 0 of 67 over the hour
  after. Historical candles carry `close` instead of `close_dollars`.

## Data

- **Events.** Every settled TSAW / KXTSAW event whose week ends on or after
  2023-01-01 (Sunday) and on or before 2026-12-20. The 2021-22 events (one
  market a week, strike = last week's value) are excluded because the
  model's 2020-21 baseline is pandemic-distorted.
- **Strikes.** `floor_strike` with `strike_type` "greater"; where absent,
  the "above X" number parsed from `rules_primary` ("2.1 million",
  "2,041,682").
- **First prints.** `V1(d)` = the value shown for day d in the earliest
  vintage snapshot that shows d. If no snapshot shows d within 14 days of d,
  the per-year page value is used instead and the day is flagged; the result
  doc reports how many observed-day inputs that affects.
- **Availability.** Day d is usable at decision time t only if
  t >= A(d), where A(d) is 09:00 ET on the first weekday after d that is not
  a US federal holiday; and if any vintage snapshot taken at or after A(d)
  still does not show d, A(d) moves to the first snapshot that does. The
  snapshots can only delay a day, never advance it. The result doc reports
  how often the snapshots contradict the rule in either direction.
- **Last year.** `V(d - 364)` (same weekday, 52 weeks back) from the
  per-year pages (revised; final long before any decision).

## Model (primary, fixed now)

At decision time t in week w (days `D_w` = Monday..Sunday):

- `L` = the 7 most recent days with `A(d) <= t`;
  `R_t = sum_L V1(d) / sum_L V(d - 364)` (recent YoY ratio).
- For each `d` in `D_w`: `x_d = V1(d)` if `A(d) <= t`, else `R_t * V(d - 364)`.
- `mu = mean(x_d)` over the seven days.
- `sigma_h` = root-mean-square of the relative errors `actual/mu' - 1` of
  the same model run at the same horizon h (same weekday and clock time,
  same availability rule) in the 52 most recent prior weeks whose week ended
  before week w began; `actual` = the mean of that week's `V1`. At least 20
  such weeks, or the row is skipped. Floor 0.002. No bias term.
- `P(avg > K) = 1 - Phi((K / mu - 1) / sigma_h)`.

## Decision horizons (ET)

H1 Tuesday 10:00, H2 Wednesday 10:00, H3 Thursday 10:00, H4 Friday 10:00
(one hour after each 09:00 posting; typically 1, 2, 3, 4 days known), and
H5 close - 2 h (Sunday ~22:00; typically 4 days known). The book quote is
the hourly candle with the latest `end_period_ts` <= t and t - end <= 1 h
(`yes_bid` / `yes_ask` close). A horizon before the ladder opened has no
quote and no row.

**Primary = H3, H4 and H5 pooled** (the hypothesis is about late in the
week). H1 and H2 are reported and cannot pass anything.

## Rows

Two-sided quotes only: 0 < `yes_bid` < `yes_ask`, ask in [0.03, 0.97].

## Scoring

1. **Brier.** Model vs book mid on every row, per horizon and pooled, as an
   event-clustered paired difference with a 95% CI.
2. **Taker rule.**
   - Buy YES at the ask when `p - ask >= 0.05`.
   - Buy NO at `1 - bid` when `(1 - p) - (1 - bid) >= 0.05`.
   - One contract per order, net of Kalshi's taker fee as charged:
     ceil-to-cent(0.07 x P x (1 - P)) per order (series `fee_multiplier` 1,
     `fee_type` quadratic), settled at the market's own result.
   - Each (strike, horizon) can trade once; errors cluster by event.

**PASS** requires all of, on the primary pool:
- at least 100 taker trades in at least 30 events;
- mean net return per contract > 0 with event-clustered t >= 2;
- a positive mean in each chronological half (split at the median event
  date of the trades);
- model Brier no worse than the book's (paired diff CI upper <= +0.002).

Anything else is FAIL, or INCONCLUSIVE under 100 trades or 30 events. A PASS
buys a forward recorder and a pre-live gate, not an executor.

Reported, not eligible to pass: H1/H2; per-year splits; the marginal
(un-rounded) fee; margins 0.02 and 0.10; the model with revised (per-year
page) values in place of first prints.

## Secondary: daily ladder (KXTSAD)

`KXTSAD` ("first published number of nationwide TSA passenger screenings on
<d> is at least K") opens 09:00 ET on d and closes 06:59 ET on d + 1, before
d is posted, so no part of the outcome is public while it trades. Model: the
same `R_t * V(d - 364)`, `sigma` the RMS relative error of that one-day
forecast at the same horizon over the 60 most recent prior days (>= 20),
floor 0.002; `P(V1(d) >= K) = 1 - Phi((K / f - 1) / sigma)`. Horizons:
d 12:00 ET and close - 2 h, pooled. Same rows, taker rule, fee and bar. The
series has existed since 2026-10-09 (73 settled events), so it is expected to
be INCONCLUSIVE; it is reported for the record. (`KXTSA`, a 2021 daily
series, predates usable baselines and is not scored.)

No other thresholds, horizons, windows or model variants will be scored
against this verdict. Anything run afterwards is exploratory and labelled.

## Amendment 1 (2026-12-21, before any model probability met a price)

Made after looking at posting times only, never at a price or a return:

1. **H1-H4 move from 10:00 to 12:00 ET.** Kalshi's daily KXTSAD markets
   record when Kalshi determined each day's number (`settlement_ts` minus
   the 1,800 s `settlement_timer_seconds`), an upper bound on TSA's posting
   time. On the 73 days available (2026-10-09 .. 12-20) the typical
   determination is 09:15-09:30 ET, but about 8 come after 10:00 ET
   (Columbus Day week: Monday 10-12 determined Tuesday 21:46, Tuesday 10-13
   determined Wednesday 13:00, Thursday 10-15 Friday 11:45; Friday-Sunday
   11-13..15 Monday 10:45). The daily archive snapshots (first capture of
   each UTC day, i.e. the ET evening) cannot catch a same-morning delay, so a
   10:00 decision would let the model read a number before it was public
   on some days. 12:00 still leaves two of the 73 later.
2. **Kalshi's KXTSAD determination delays a day's posting time** when it is
   later than A(d) (never advances it). It exists only from 2026-10-09.
3. **Snapshot coverage.** The Wayback Machine throttled and then refused
   this client after ~280 of the ~1,165 daily snapshots (it serves one
   snapshot per 6-12 s and closed connections after that). The vintage set
   is every snapshot that downloaded: roughly every fourth day, denser in
   2026. First prints and the snapshot delay check use that set; days with
   no snapshot within 14 days fall back to the revised value (counted in
   the result).

4. **No staleness cut on the quote.** Kalshi returns no candle for an hour
   in which nothing moved: across 22,047 gaps in the fetched candles, the
   next candle's bid and ask open exactly at the previous close every time.
   The "within 1 h" cut would drop standing quotes, so the quote is the
   latest candle that ended at or before t, however old.

The 10:00 ET version is reported alongside, labelled, and cannot pass.
