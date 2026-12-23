# Does the strategy make money? MLB and tennis, measured on real Kalshi games

> **Correction, 2026-09-28.** Every result below was measured on **Kalshi**.
> The repo's architecture puts sports on **Polymarket** (Kalshi is the
> substrate venue), and the reason the sim was moved to Kalshi on 2026-09-22
> — "Polymarket has nothing tradeable for these sports" — was **wrong for
> tennis and MLB**. It came from a discovery bug: `list_sports_markets`
> ordered Gamma events by `startDate`, so a game day's dozens of
> inning-winner derivatives filled the page ahead of the games, the
> moneyline filter then discarded them, and the slate looked empty. Measured
> on the markets Polymarket actually trades (2026-09-28): tennis moneylines
> median spread **0.010**, 22 of 25 ≤ 0.03, $2.25M 24h volume across 100
> events; MLB moneylines median spread **0.010**, 9 of 9 ≤ 0.03. As tight as
> Kalshi. The table-tennis finding stands: Setka Cup on Polymarket does $34
> a day across 100 events.
>
> So the Kalshi results are Kalshi results. They say nothing about
> Polymarket. The Polymarket measurements are Results 8 (MLB) and 9
> (tennis) below, built on `backtest/polymarket_market.py`. Fees, from the documentation's "Sports
> Market Fees" page rather than Gamma's raw fields: **taker only**,
> fee = C × 0.05 × p × (1 − p), so 1.25 points at p = 0.5 (100 shares at
> $0.50 → $1.25); **makers pay nothing and receive a 15% rebate.** That is
> comparable to Kalshi (0.875 MLB / 1.75 tennis), not six times worse as an
> earlier draft of this note said — and the repo's `taker_fee` had charged
> 0.10 × min(p, 1−p), four times the documented fee at the middle. Fixed.

_2026-09-23. Reproduce with `sportsbot market-backtest`._

**No. The MLB model has no measurable edge against Kalshi's price and barely
trades; the bootstrapped tennis model has a *negative* edge and loses about
18% per bet. Do not put real money on either.**

## Method

`backtest/engine.py` scores the model against outcomes — whether it is
calibrated. That is not the profitability question: a well-calibrated model
still loses to a better-calibrated price. `backtest/kalshi_market.py` scores
it against the price it would actually have paid.

- **910 settled Kalshi MLB games**, 2026-07-16 → 2026-09-22.
- **Walk-forward ratings.** Every game is predicted with a model built only
  from games that finished earlier, then used to update it — the live loop's
  exact order. Predictions go through the real `BaseballModel.predict`, not a
  reimplementation, so the backtest cannot drift from the scanner.
- **Real recorded quotes** from Kalshi's hourly candlesticks at a chosen lead
  before **first pitch**, not a mid reconstructed afterwards.
- **Real fees** from the same `kalshi_taker_fee` the executor charges, at
  MLB's true 0.5 multiplier.

One methodological trap worth naming, because it inverts the answer: these
markets stay open **through the game** and settle hours after it ends. The
last quote before market close is a near-settlement price that already knows
the result, so measuring CLV against it just asks whether the bet won. Both
the entry and the closing line are therefore anchored to first pitch (parsed
from the event ticker, which is stamped in US Eastern), and the candle
straddling first pitch is discarded.

## Result 1 (Kalshi): at the production threshold it barely trades, and the bets go nowhere

> **Correction (2026-09-23).** The first version of this table was computed
> with `kalshi_taker_fee` at its default multiplier of 1.0 — the same bug this
> harness was written to help find, reproduced inside the harness. MLB runs
> 0.5, so every bet was priced against twice the fee the executor actually
> pays, which suppressed bets and made the strategy look worse than it is.
> The numbers below are the corrected run. The conclusion did not change; some
> of the cells did, and the earlier ones should not be cited.

| lead | min edge | bets from 900 games |
|---|---|---|
| 24h | 0.03 | 2 |
| 6h | 0.03 | 2 |
| 2h | 0.03 | 3 |

Two or three bets from 900 games is not a strategy. Lowering the bar finds
volume but no edge — and the sign flips with the lead:

| lead | bar | bets | ROI | hit | mean CLV | CLV+ |
|---|---|---|---|---|---|---|
| 24h | 0.005 | 37 | +0.096 | 0.513 | +0.0097 | 0.703 |
| 24h | 0.010 | 18 | −0.012 | 0.389 | +0.0058 | 0.667 |
| 6h | 0.005 | 54 | −0.033 | 0.426 | −0.0025 | 0.333 |
| 6h | 0.010 | 38 | −0.092 | 0.368 | −0.0041 | 0.316 |
| 2h | 0.005 | 57 | −0.084 | 0.404 | −0.0040 | 0.210 |
| 2h | 0.010 | 41 | −0.110 | 0.366 | −0.0044 | 0.195 |

The cells with real sample size (38–57 bets, at 6h and 2h) are consistently
**negative**, in ROI and in CLV alike. The one attractive cell — +9.6% at 24h
on the loosest bar — has n = 37, so its standard error on ROI is about 16
percentage points: t ≈ 0.6, indistinguishable from zero.

The 24h rows do show positive CLV (+0.010, 70% positive), but that is most
likely the market's own drift rather than skill: prices drift +0.0059 toward
the home side from 24h to close (Result 3), so any home-leaning book collects
it without forecasting anything.

## Result 2 (Kalshi): the model carries no information the price lacks

Threshold-free, 873 games with both a model prediction and a pre-game quote:

| arm | Brier | log loss |
|---|---|---|
| market mid | **0.2399** | **0.6723** |
| model alone | 0.2422 | 0.6773 |
| blend, 0.30 model (production) | 0.2400 | 0.6727 |
| blend, 0.15 model | 0.2399 | 0.6724 |
| always home (base rate 0.5452) | 0.2480 | 0.6890 |

The market beats the model outright, and blending the model in makes the
forecast *worse* than the market alone — the blend weight's only effect is to
decide how much damage it does.

The decisive number is the regression of the market's error on the model's
disagreement:

```
corr(model − market, outcome − market) = +0.0067   (n = 873)
regression beta                        = +0.065    t = 0.20
```

A model with real edge would have beta near 1: when it says the price is two
points too low, the price would be about two points too low. At 0.065 the
disagreement is ~93% noise, and t = 0.20 cannot distinguish it from zero.
**No threshold, blend weight, or stake rule recovers an edge that is not
there.**

## Result 3 (Kalshi): no model-free drift to trade either

Prices do drift toward the home side as the game approaches — small but
statistically real, and it shrinks monotonically as the spread tightens:

| lead | mean (close − mid) | t | mean spread |
|---|---|---|---|
| 24h | +0.0059 | +5.41 | 0.0117 |
| 6h | +0.0027 | +3.56 | 0.0103 |
| 2h | +0.0009 | +2.86 | 0.0100 |

It is not worth trading. Taking the home side on every game at 24h returns
+0.45% (ROI +0.0045 over 873 games) — inside the noise and gone at the first
slippage. The away side returns −6.7%, which is the spread and fee drag
showing up as it should. Crossing a ~1.1-point spread and paying ~0.9 points
of fee to capture a 0.6-point drift does not work.

## Result 4 (Kalshi): the maker variant is not measurably better

The spread averages **0.0103 — one tick**. "Maker-first inside the spread",
which the strategy config assumes, is therefore impossible here: there is no
room between bid and ask, so the only maker option is joining the best bid and
waiting for someone to sell into you.

Simulated against real candles (a resting buy at P fills if a later pre-game
candle traded at or below P on non-zero volume), buying the home side and
holding to settlement, paying the maker fee (25% of taker on
`quadratic_with_maker_fees`, so 0.125x the base rate on MLB):

| lead | fill model | filled | hit | ROI | 95% CI | t |
|---|---|---|---|---|---|---|
| 24h | optimistic (low ≤ P) | 691/780 (89%) | 0.537 | +0.0191 | [−0.054, +0.092] | +0.51 |
| 24h | strict (low < P) | 433/780 (56%) | 0.522 | −0.0067 | [−0.099, +0.086] | −0.14 |
| 6h | optimistic | 750/780 (96%) | 0.540 | +0.0138 | [−0.056, +0.083] | +0.39 |
| 6h | strict | 243/780 (31%) | 0.572 | +0.0917 | [−0.032, +0.215] | +1.46 |

**Every confidence interval spans zero.** The best-looking cell (+9.2% at 6h
strict) is also the one with the heaviest selection effect — it only fills
when the market trades down through the resting bid, which is adverse
selection by construction — and it still cannot clear t = 2.

The strict model is the honest bound for a retail account: at a one-tick
spread you sit at the back of the queue, so you are filled mainly when the
price is moving against you.

## Result 5 (Kalshi): tennis — the bootstrap model is worse than a coin, and its bets lose

Same method on Kalshi tennis (`sportsbot market-backtest tennis`): 1,577
settled ATP/WTA matches, 2026-07-18 → 2026-09-23, ratings bootstrapped from
the same settled markets and walked forward day by day. Pre-match anchor is
settlement − 3h (tickers carry no start time and `occurrence_datetime` is a
slot a quarter of matches finish before).

Every cell of the threshold sweep is negative, and not marginally:

| lead | bar | bets | ROI | hit | mean CLV | CLV+ |
|---|---|---|---|---|---|---|
| 12h | 0.03 | 110 | −0.205 | 0.291 | −0.0055 | 0.382 |
| 6h | 0.03 | 105 | −0.236 | 0.276 | −0.0045 | 0.248 |
| 2h | 0.03 | 109 | −0.204 | 0.284 | −0.0074 | 0.193 |
| 6h | 0.005 | 168 | −0.178 | 0.316 | −0.0105 | 0.250 |

At n ≈ 150 the standard error on ROI is about 8 points, so −18% is roughly
t = −2.2. This is not "no edge"; it is a **negative** edge — the bets the
model selects lose at a rate well beyond fees.

The threshold-free test says why (n = 1,561; the 307 rows the live scanner
would actually price, at uncertainty ≤ 0.20, in parentheses):

| arm | Brier |
|---|---|
| market mid | **0.2024** (0.1891) |
| blend 0.30 | 0.2081 (0.1960) |
| base rate | 0.2498 (0.2455) |
| model alone | **0.2589** (0.2422) |

The model scores *worse than the base rate* — worse than always picking the
side that wins 51% of the time. And the regression of the market's error on
the model's disagreement is **negative**: beta −0.027 over everything, −0.119
on the priceable subset. When this model disagrees with the price, the price
is right more often than not. The blend does not rescue it: 0.30 model weight
makes the forecast worse than the market alone by 0.006.

Maker on the priced side, held to settlement, at the tennis maker fee (0.25×
base): −2.1%, −1.9%, −2.7%, −6.9% across lead × fill model, every interval
spanning zero. Drift is −0.0001 (t −0.09): nothing to capture.

The mechanism is not mysterious. Two months of match results with no surface,
no head-to-head, no form, no injury news, on a tour where a third of the
field turns over — the bootstrap Elo is the *least* informed participant in
that market. Its "disagreements" are mostly the things it does not know.
That is exactly the adverse selection a thin model should expect, and the
allocator now treats provisional ratings as untradeable rather than halved.

**Sackmann ratings are untested here and would be a different artifact** —
decades of history with surfaces. Nothing in this section rules them out.
Nothing supports them either until the same measurement is run on them.

## Result 6 (Kalshi): no favorite–longshot bias to trade either

The best-documented inefficiency in betting markets is model-free: longshots
overpriced, favorites underpriced. Tested on every cached market, bucketed by
the pre-match closing mid, both sides of each market counted (2,477 markets,
4,682 side-observations), taker entry at the 6h ask with real fees.

Tennis, the large sample, is calibrated to within three points everywhere:

| closing mid | n | implied | actual | taker ROI (±95%) |
|---|---|---|---|---|
| 0.05–0.15 | 155 | 0.104 | 0.103 | −0.263 ± 0.411 |
| 0.15–0.25 | 287 | 0.204 | 0.213 | −0.106 ± 0.220 |
| 0.25–0.35 | 387 | 0.303 | 0.292 | −0.118 ± 0.150 |
| 0.35–0.45 | 525 | 0.400 | 0.419 | −0.008 ± 0.105 |
| 0.45–0.55 | 369 | 0.500 | 0.501 | −0.052 ± 0.101 |
| 0.55–0.65 | 526 | 0.599 | 0.580 | −0.062 ± 0.071 |
| 0.65–0.75 | 386 | 0.696 | 0.705 | −0.008 ± 0.067 |
| 0.75–0.85 | 289 | 0.795 | 0.789 | −0.018 ± 0.060 |
| 0.85–0.95 | 156 | 0.895 | 0.897 | +0.009 ± 0.056 |

Pooled favorites (mid ≥ 0.65, n = 852): implied 0.773, actual 0.776, taker
ROI **−0.4% [−4.2%, +3.5%]**, t −0.19. Pooled longshots (n = 850): −16.3%,
t −2.53 — significant, and not a bias: it is the fee and spread as a share of
a small stake (at p = 0.20 the taker fee alone is 5.6% of stake). You cannot
earn that; you can only stop paying it.

MLB has almost all its mass in 0.35–0.65 (the games are close). Its favorite
bucket looks better — 0.65–0.75, n = 78, implied 0.680, actual 0.731 — and
pooled favorites (n = 83) return +8.3%, but the interval is [−5.6%, +22.2%],
t 1.17. At that sample size a +5-point calibration gap is inside one standard
error of the win rate. It is the kind of cell that would be cherry-picked and
should not be: with nine buckets across two sports, one at t ≈ 1.2 is
expected by chance.

## Result 7: the weather market already contains the forecast

The NWS arm is the strongest signal in the stack — it beats climatology on
4 of 5 dates (`docs/SIGNALS_2026-09-17.md`) — and it loses to the market on
Brier (0.1408 vs 0.0802). The question that matters for trading is not
whether it loses but whether it carries *anything the price has not
absorbed*. Same threshold-free regression as Results 2 and 5, on 168 settled
strike-band rows across 28 station-days, with significance clustered by
station-day because the six bands of a day share one temperature:

```
beta of (outcome − market) on (NWS − market) = +0.036
cluster-bootstrap 95% CI [−0.106, +0.222]      t = 0.43
control, climatology in place of NWS          = −0.004
```

| arm | Brier |
|---|---|
| market | 0.0802 |
| market + β·(NWS − market) | 0.0801 |
| 0.9 market + 0.1 NWS | 0.0804 |
| 0.8 market + 0.2 NWS | 0.0819 |
| NWS | 0.1408 |

Adding the forecast to the price is worth 0.0001 of Brier. Any fixed blend
is worse than the price alone. **The market already contains the forecast.**

The mechanism is visible by price bucket. Where the market prices a band at
0.012 (87 bands), NWS says 0.147 and the actual rate is 0.000; where the
market says 0.995, NWS says 0.300 and the actual is 1.000. The forecast arm
points the right way with far too wide a sigma: it beats climatology on
direction and loses to a market that is already well calibrated in exactly
the places NWS is not. Tightening sigma on these 28 station-days would be
fitting the test set, and is not done.

So the weather arm's standing is now exact: a genuine, measured
*conventional baseline* for the substrate, and not a source of bets. That is
the role the protocol always assigned it.

## Result 8 (Polymarket): MLB — same answer as Kalshi, measured to a third of a point

_2026-09-29. Data: every resolved Polymarket MLB moneyline whose CLOB price
history still exists. The CLOB keeps hourly trade prices for about 30 days
(empty for games before 2026-08-28, populated from then on), so the sample is
2026-08-28 → 2026-09-27: 418 games, 416 with a history, 392–408 priceable
at the lead. Fee charged: the documented 0.05 × p × (1 − p) per share, taker
only. Decision price = last hourly print at the lead before first pitch
(`gameStartTime`), one-tick spread applied; closing line = last print
strictly before first pitch. Same BaseballModel, same walk-forward
(7,386 MLB Stats games, ratings only from earlier games)._

**Convention found and fixed:** Polymarket lists the **visitor** first on
MLB moneylines — 981 of 981 resolved games matched MLB Stats with
`outcomes[0]` = away (slug `mlb-{away}-{home}-{date}`). The client set no
`home_field`, so the live scanner was modelling `outcomes[0]` as the home
side and giving the home advantage (24 Elo points plus the starting-pitcher
overlay) to the wrong team on every Polymarket MLB game. Fixed in
`exchanges/polymarket.py` (`meta["home_field"] = outcomes[1]` for
baseball), with a test. The backtest oriented every game by MLB Stats'
real home team, so the numbers below are unaffected.

**Threshold-free (model vs the price it would pay, same games, same time):**

| lead | n | Brier model | Brier mid | Brier close | blend 0.30 | beta | t |
|---|---|---|---|---|---|---|---|
| 24h | 392 | 0.2403 | **0.2344** | 0.2343 | 0.2357 | −0.95 | −1.76 |
| 6h | 404 | 0.2403 | **0.2343** | 0.2347 | 0.2356 | −0.67 | −1.40 |
| 2h | 408 | 0.2400 | **0.2344** | 0.2347 | 0.2355 | −0.62 | −1.28 |

The mid beats the model at every lead; blending the model in makes the mid
worse; and the slope of (outcome − mid) on (model − mid) is negative at
every lead — when the model disagrees with Polymarket's price, the price is
the one that is right, if anything (none of the three slopes is
significant, but every one has the wrong sign). This is the Kalshi Result 2
(beta +0.065) again, on the other venue, on a fresh month of games.

**Model-free drift (close − decision mid, on the visitor's contract):**

| lead | mean | sd | t | n |
|---|---|---|---|---|
| 24h | −0.0047 | 0.0328 | −2.82 | 392 |
| 6h | −0.0022 | 0.0154 | −2.82 | 404 |
| 2h | −0.0008 | 0.0067 | −2.51 | 408 |

The home side gains about half a point over the last day before first
pitch. It is real (t −2.8), and it is the same direction as Kalshi's Result
3 (+0.0059 on the home ticker). It is also untradeable as a taker: the fee
at p = 0.5 is 1.25 points a side, 2.5 for the round trip, against 0.47 of
drift. As a maker the fee is zero and the one-tick spread would add a point
— **if** both legs fill. Kalshi's Result 4 measured adverse selection
taking the whole spread; that has not been measured on Polymarket and
cannot be from price histories. It needs fills (the minimum-size live
maker order that is still on the user's side).

**Threshold sweep (for completeness; nothing here is citable):** taker cells
place 0–17 bets in the month; maker cells place 83–98 and lose 3–22% of
stake with "positive CLV" in 74–86% of bets — the CLV there is the
bid-versus-mid entry the maker assumption grants, not information.

**Favorite–longshot:** mid 0.2–0.3 won 0 of 11; 0.3–0.4 won 21 of 63
(0.333 vs 0.362 mid, t −0.5); 0.6–0.7 won 24 of 37 (0.649 vs 0.633). Same
sign as the classic bias, nowhere near significance. Nothing to trade.

**Precision:** CLV at 24h has sd 0.033, so 392 games pin the model's mean
CLV to ±0.0017 (one se). A strategy that cleared the 1.25-point taker fee
would show up here. It does not. ROI, by contrast, has se ≈ 5% on 400
games and is not informative either way; judge by CLV.

Reproduce: `sportsbot market-backtest baseball --exchange polymarket`
(needs the CLOB histories; `data/cache/polymarket_prices/`).

## Result 9 (Polymarket): tennis — the model loses to the price; the one "bias" is a look-ahead

_2026-09-29. Data: every resolved Polymarket tennis moneyline with a CLOB
price history, 2026-09-01 → 09-28: 7,132 matches (ITF 3,476 priced, ATP
1,416, WTA 680; median market volume $1.6k, a quarter under $20),
4,864–5,881 priceable at the lead. Anchor = `gameStartTime` (see the
correction below). Fee = the documented 0.05 × p × (1 − p), taker only.
Model = the production TennisModel bootstrapped from settled matches
(1,577 Kalshi + 7,001 Polymarket, deduplicated), day-batched walk-forward,
the live scanner's uncertainty gate (≤ 0.20) applied for the "priceable"
rows._

**Correction first.** The first tennis sweep anchored on `closedTime − 3h`,
the Kalshi tennis anchor. On Polymarket `closedTime` trails `gameStartTime`
by a median **14 hours** (p10 3.7h, p90 20.7h; 300 markets) — resolution
lag, not match length — so that anchor sat after most matches and scored
in-play and post-result prints as the closing line (closes of 1.000 from
entries of 0.045; "+18% ROI"). That sweep is discarded. Everything below
uses `gameStartTime`, skips the 6% of markets whose start is not before
their close, and refuses a closing print at the rail (outside 0.03–0.97).
MLB Result 8 re-run under the same guard: identical.

**Model vs price, priceable rows (what the scanner would trade):**

| lead | n | Brier model | Brier mid | blend 0.30 | beta | t | taker CLV at bar 0.03 | n bets |
|---|---|---|---|---|---|---|---|---|
| 12h | 599 | 0.2453 | **0.2047** | 0.2064 | +0.10 | +1.2 | +0.0059 | 257 |
| 6h | 619 | 0.2440 | **0.2029** | 0.2041 | +0.12 | +1.5 | −0.0018 | 275 |
| 2h | 622 | 0.2438 | **0.2018** | 0.2032 | +0.11 | +1.4 | −0.0028 | 273 |

Kalshi Result 5 again: the bootstrapped model is far worse than the price
(four Brier points), blending it in makes the mid worse, the slope on
model disagreement is a tenth with t ≤ 1.5, and the bets it would place
have negative CLV at 6h and 2h (positive-CLV rate 20–27%: they pay the
spread and get nothing back). Across all 5,590 rows at 6h the slope is
+0.002 (t 0.07). Taker ROI in the sweep runs +4% to +17% with hit rates of
0.31–0.37 and per-bet return se of 0.11–0.14 — t ≈ 1, and CLV says no.
Maker cells (+11% to +23%, fills assumed) inherit the bid-versus-mid half
tick by construction and are not evidence.

**Model-free drift:** close − decision mid on priceable rows +0.0028
(t 1.0) at 12h, +0.0012 (t 1.0) at 6h, −0.0002 (t −0.3) at 2h. Nothing.

**The favorite–longshot bias that isn't.** Binned by decision mid, the
0.7–0.8 bin wins 0.79–0.80 against a mean mid of 0.747 at every lead
(t +2.6 to +3.7), and a model-free "buy the favourite ≥ 0.70" looked like
+6% ROI after fees in markets under $10k (t 4–7). Two things kill it:

1. *Look-ahead.* "Under $10k" is total volume at resolution. A favourite
   that cruises draws no in-play trading; an upset draws a lot. Bucketing
   by final volume selects on the result: in the 0.7–0.8 bin the win rate
   runs **0.917 → 0.793 → 0.746 → 0.683** across final-volume buckets
   (< $1k, ≥ $1k, ≥ $10k, ≥ $100k). Bucketed by a decision-time variable —
   trade prints before the decision — the gap is flat (+0.05, +0.06,
   +0.05, +0.04) and the strategy is **0 to +1% with t < 1** in every
   bucket (n 133–1,027). By tour, T ≥ 0.70 with the median live spread:
   ITF +0.4% ± 1.2, ATP +1.0% ± 2.2, WTA +1.0% ± 3.0.
2. *Spreads.* The backtest assumed one tick. Live books (483 open tennis
   moneylines, 2026-09-29 00:40Z): markets under $10k are **3 points wide
   at the median, 7 at p75, 29 at p90**; ITF 4 / 10 / 43. WTA 1 / 3 / 4,
   the liquid $10k–100k tier 1 / 1 / 2. The thin-market return is gone by
   a 7-point spread even before the look-ahead is removed.

The one cell left standing is the ITF 0.7–0.8 bin alone (+4.9% ± 2.0,
n 655) with the bins either side of it negative — one of twelve cells, not
a finding. The liquid-market *reverse* bias in the same table (favourites
over $100k winning less than priced, t −2 to −3.5) is the same look-ahead
in the other direction; the underdog strategy it implies is +5.7% ± 5.5%.

**Verdict:** no model edge, no drift, no favorite–longshot edge that
survives decision-time variables and real spreads. Tennis stays disabled in
the sim. The CLOB keeps ~30 days of history, so the next month is a free
out-of-sample test of the ITF cell: refresh the caches daily
(`market-backtest tennis --exchange polymarket` does) and re-run this
section at the end of October before believing anything.

## Result 10 (both venues): Kalshi and Polymarket agree, Kalshi leads, and the gap is not a trade

_2026-09-29. Offline, from the two caches: the games listed on both venues
in the overlapping month — 294 MLB games (6,701 aligned pre-game hours),
215 tour tennis matches (4,220 hours). Kalshi side = hourly candle bid/ask
of the home ticker; Polymarket side = the hourly last-trade series for the
same hour (one tick assumed around it). Fees: Kalshi 0.07 × mult × p(1−p)
with the series multiplier (MLB 0.5, tennis 1.0), Polymarket 0.05 × p(1−p)._

**Disagreement is small.**

| | gap sd (K − PM) | \|gap\| > 2 pts | > 3 pts | > 5 pts | Kalshi spread |
|---|---|---|---|---|---|
| MLB | 0.0079 | 4.2% | 0.8% | 0.1% | 0.010 |
| tennis | 0.0213 | 8.2% | 3.2% | 1.3% | 0.011–0.015 |

Which venue is right when they differ cannot be resolved from this: the
gaps are so small that the regression of outcome on the gap has standard
errors of 3–5 on a coefficient that should be between 0 and 1, and the two
venues' Briers agree to the fourth decimal (MLB 0.2355 / 0.2357 at 6h).

**Kalshi leads at hourly resolution.** Regressing next hour's move on the
current gap: Polymarket closes **37%** (MLB) / **71%** (tennis) of the gap
toward Kalshi per hour (± 0.01); Kalshi closes 3% / 13% toward Polymarket.
Caveat that stops this from being a finding: the Polymarket series is the
last trade, sampled hourly, so a "gap" can be a print that is fifty minutes
old, and "Polymarket converging" then means "a new trade printed". The
10-minute series (926 points per market, 57 price changes in one) could
separate lag from staleness; it has not been pulled for this.

**Trading the gap** (buy the side the other venue prices higher, on the
venue where it is cheaper, taker, hold to settlement, pooled over all
pre-game hours, standard errors clustered by game — the *optimistic*
bound, since staleness is uncontrolled):

| | θ | signals | games | ROI | se | t |
|---|---|---|---|---|---|---|
| MLB, buy on Polymarket toward Kalshi | 0.02 | 284 | 123 | −0.099 | 0.097 | −1.0 |
| MLB, buy on Polymarket toward Kalshi | 0.03 | 54 | 37 | −0.027 | 0.182 | −0.2 |
| tennis, buy on Polymarket toward Kalshi | 0.02 | 348 | 124 | +0.047 | 0.083 | +0.6 |
| tennis, buy on Polymarket toward Kalshi | 0.03 | 139 | 75 | +0.059 | 0.080 | +0.7 |
| tennis, buy on Polymarket toward Kalshi | 0.05 | 53 | 35 | +0.131 | 0.117 | +1.1 |
| tennis, one trigger per match, θ 0.03 | | 75 | 75 | +0.026 | 0.101 | +0.3 |

Buying on Kalshi *against* Polymarket's price is −27% to −31% in tennis
(t −2.4 to −2.7): the side Polymarket still prices higher is the side
Kalshi has already moved away from, and it keeps losing — lag or stale
print, either way the wrong side. A box (home on one venue, away on the
other, both at the ask, fees in) costs under $1 in 0.2% of MLB hours
(mean 1.3 points) and 1.5% of tennis hours (mean 6.9 points, max 37,
almost certainly stale prints); it needs simultaneous fills on two books
this data does not contain.

**Verdict:** no cross-venue edge measurable from history. The one fact
worth a live test is the lead-lag, and it is cheap to test properly: log
both order books for the same matches at the same seconds and see whether
Polymarket's *book* (not its last trade) follows Kalshi with a delay longer
than the time it takes to hit it.

**Addendum, 2026-09-29 03:45–04:15Z — first two-book sample.**
`sportsbot twobook-log` (substrate_bridge, data only) sampled both order
books every 20 s for 40 tennis matches listed on both venues (Asian
session, pre-match), 7,200 book rows, aligned on a 30 s grid (2,400
points). Both books were two-sided throughout: Kalshi spread 1.25 points,
Polymarket 1.17; mids changed in 12–13% of consecutive samples on each
venue. Gap sd 1.0 point, and the gap is mostly *per-pair and persistent*:
the 40 pair-mean gaps have sd 0.96 points, max 3.0.

| horizon | n | Polymarket → Kalshi | Kalshi → Polymarket |
|---|---|---|---|
| 30 s | 2,360 | +0.021 ± 0.016 | +0.020 ± 0.017 |
| 90 s | 2,280 | +0.047 ± 0.030 | +0.005 ± 0.030 |
| 180 s | 2,160 | +0.020 ± 0.047 | +0.044 ± 0.047 |
| 450 s | 1,800 | −0.002 ± 0.072 | +0.075 ± 0.073 |

Neither book closes the other's gap at any horizon from half a minute to
seven and a half: every coefficient is within two standard errors of zero
and none exceeds 0.08 of the gap. The 37% / 71% hourly "convergence" above
was, as suspected, the stale last-trade print updating, not a lagging
book. Hitting the ask when the other venue's mid sits ≥ 1 point above it
marks out at **−1.6 points on Polymarket and −2.0 on Kalshi** at every
horizon — the fee plus half the spread, with no reversion to recover it;
the signals come from 8–10 pairs whose gap simply persists.

One quiet half hour is not the last word — an active window (European
daytime tennis, an MLB slate's last hour before first pitch) is where
information would flow — so the daily check-in now logs 30 minutes at
12:00Z and re-runs this report.

**Second sample, 2026-09-29 12:01–12:31Z, European daytime tennis:** 62
matches on both venues (22 new), 12,946 book rows, 4,310 grid points.
Here Polymarket's book *does* follow Kalshi, and Kalshi does not follow
Polymarket:

| horizon | n | Polymarket → Kalshi | se (plain) | se (clustered by pair) | t (clustered) | Kalshi → Polymarket |
|---|---|---|---|---|---|---|
| 30 s | 4,248 | +0.067 | 0.021 | 0.028 | +2.4 | +0.010 ± 0.021 |
| 90 s | 4,124 | +0.139 | 0.037 | 0.054 | +2.6 | −0.035 ± 0.036 |
| 180 s | 3,938 | +0.189 | 0.053 | 0.075 | +2.5 | −0.048 ± 0.052 |
| 450 s | 3,380 | +0.355 | 0.082 | 0.173 | +2.1 | −0.106 ± 0.081 |

So the lead-lag is real in an active session and absent in a quiet one:
Polymarket's book closes about a third of its gap to Kalshi within seven
and a half minutes, Kalshi closes none of its gap to Polymarket. With
pair-clustered errors it is a 2-to-2.6-sigma result on one half hour, not a
settled fact. And it is **not a taker trade**: the gap is small (mean 0.6
points, p90 1.5, above 2 points in 4.8% of grid points), so a third of it
is 0.2–0.5 points against 1.9 points of fee plus half-spread; hitting the
lagging Polymarket ask marks out at −1.2 to −1.6 points at every horizon
(n 344–388, 13–14 pairs), and hitting Kalshi at −1.7 to −2.2.

What it would support, if it held, is the *maker* version: resting a
Polymarket bid one tick inside the gap, in the direction Kalshi already
moved, pays no fee, earns the rebate, and would capture the drift if
filled — the same adverse-selection question as Kalshi's Result 4, with a
directional signal attached.

**Third sample, 2026-09-30 12:00–12:30Z, 25 tennis matches, 4,500 rows:**
it does not hold. Polymarket → Kalshi is +0.07 ± 0.04 (30 s), −0.01 ± 0.05
(90 s), +0.07 ± 0.13 (180 s), −0.03 ± 0.09 (450 s), pair-clustered — zero
at every horizon — and the weak drift that exists runs the other way
(Kalshi → Polymarket +0.16 ± 0.05 at 90 s, +0.26 ± 0.15 at 450 s, plain
se). Three half-hours, three answers: none (quiet overnight), Polymarket
follows (Monday's active session), Kalshi drifts (Tuesday's). The
lead-lag is not stable enough to be a directional signal, so the maker
case above is withdrawn until a sample repeats Monday's pattern; the
daily check-in keeps logging. Mark-outs in this sample are within noise of
zero on 17–21 signals from 2–4 pairs — nothing to read.

**Samples 4–6 (Oct 2 22Z, Oct 3 12Z, Oct 4 12Z).** Sample 4 was dead
(Polymarket mids never moved). Sample 5 (27 pairs, active) leaned
Monday's way, +0.08 / +0.14 / +0.29 at 90 / 180 / 450 s, at clustered
t 1.3. **Sample 6** (Sunday 12:00–12:30Z, 40 tennis pairs, the busiest
session logged: mids moved in 13% / 16% of consecutive samples on Kalshi /
Polymarket) is the clearest:

| horizon | n | Polymarket → Kalshi | clustered se | t | Kalshi → Polymarket |
|---|---|---|---|---|---|
| 30 s | 2,295 | +0.104 | 0.021 | +4.9 | −0.006 ± 0.020 |
| 90 s | 2,215 | +0.230 | 0.038 | +6.0 | −0.023 ± 0.032 |
| 180 s | 2,095 | +0.358 | 0.064 | +5.6 | −0.024 ± 0.041 |
| 450 s | 1,735 | +0.496 | 0.108 | +4.6 | +0.010 ± 0.061 |

Pooled 90 s estimate across the four active samples (inverse-variance,
pair-clustered): **+0.126 ± 0.024, t 5.3**. Over six half-hours the
pattern is now consistent: when the session is active, Polymarket's book
follows Kalshi's, closing a quarter of the gap in 90 seconds and half in
seven minutes, and Kalshi never follows Polymarket. In quiet sessions
there is nothing to follow.

**Samples 7–11 (Oct 5–9, one 30-minute session a day, 32–40 tennis
pairs, pair-clustered se).** Polymarket → Kalshi at 90 / 180 / 450 s:
#7 Mon +0.36 / +0.43 (t 1.5–2.1); #8 Tue +0.10 / +0.11 (t 0.5–1.6); #9
Wed 0.00 / +0.03 (t ≤ 1.6, active); #10 Thu +0.13 / +0.14 (t 1.2–1.6,
active); **#11 Fri −0.04 ± 0.08 / −0.09 ± 0.14 / +0.08 ± 0.22 (t −0.5 /
−0.6 / +0.3, active: mids moved in 14% of steps on both venues)**, with
the reverse direction, Kalshi → Polymarket, at +0.18 ± 0.11 / +0.25 ±
0.17 (t 1.6 / 1.4). Sample 11 is the first active session whose point
estimate flips sign, and neither direction in it is distinguishable from
zero. Pooled 90 s across nine active samples (inverse-variance): **+0.082
± 0.017, t 4.9** — still clearly positive on average, down from
+0.126 after six. The honest shape has not changed and has now been seen
from both sides: Polymarket follows Kalshi on average, two sessions in
nine were strong, three were flat, and one leaned the other way. A maker
resting in the Kalshi direction costs nothing to post on a flat day, which
is why the experiment survives this; a model that assumed the lag was
there every session would not. The first #11 attempt also logged 5 MLB
pairs (tennis discovery was rate-limited by concurrent cache fetches):
Polymarket's MLB mids moved in 0.7% of steps and the mean |gap| was 7.2
points on 8–21 cent books — wide, dead, and nothing to regress, which is
the maker opportunity set rank 2 is meant to test rather than a lag.

It is still **not a taker trade** — the gap averages 0.6 points (p90 1.0,
above 2 points in 7% of grid points), and hitting the lagging ask marks
out at −1.9 to −2.2 points on Polymarket and −2.0 on Kalshi at every
horizon in sample 6 too. The *maker* case withdrawn above is reinstated
on this evidence: a resting Polymarket bid one tick inside the gap, in
the direction Kalshi has already moved, pays no fee, earns the rebate and
would collect the quarter-to-half of the gap that closes — if it fills
before the gap does, which is the adverse-selection question only real
orders answer. That experiment (minimum size, Polymarket, tennis, active
sessions, a week of fills logged against this signal) is now the single
best-evidenced thing to spend real money finding out.

**Addendum, 2026-10-24 — the two-book logger paired MLB games across
dates.** `twobook.match_pairs` matched on the two competitor names only;
its docstring said "(and date)" but nothing checked it. In an MLB series,
where the same two teams play on consecutive days, one Polymarket game
was paired with several days' Kalshi games. Sample #23 exposed it. It
logged three World Series pairs: MIL@TB Oct 27 showed Kalshi TB 0.535
against Polymarket 0.465, a static 7-point "gap" between two different
games. The fix is `same_game`, with regression tests:
- **Both venues have a start:** starts within 3 h (the queue study's
  tolerance).
- **Kalshi has no start (tennis):** its close within ±12 h of
  Polymarket's start. Tennis closes are the scheduled time, and on Oct 24
  they sat up to 7 h before delayed starts.
- **No times:** no match.

Audit of the logged history:
- **Tennis:** 0 of 520 pairs share a market across tickers. Today's live
  tennis pairs are identical under both rules (32 of 32). Every tennis
  sample above, and the pooled Polymarket→Kalshi estimate (≈ +0.050 ±
  0.010 at 90 s over twenty samples), **stand**.
- **MLB:** 31 of 32 logged pairs do share markets across dates. So the
  sample-#11 note above ("5 MLB pairs … mean |gap| 7.2 points … wide,
  dead") is **not evidence** about MLB books. A cross-date pair produces
  exactly a large, static gap. No MLB two-book reading has entered a
  pooled number or a verdict, and none should be read from the pre-fix
  log. The verdicts here (Results 10, 15, 24) rest on settled prices and
  tapes, not on these pairs.

**Addendum, 2026-10-27 — Kalshi→Polymarket reached t ≥ 2 a second time;
pooled, it is nothing.** The daily rule writes this up when the reverse
direction is significant in a second sample.

Sample #26 (Oct 27 12:13Z) had 40 tennis pairs, a normal gap sd of 0.0069
points, and both mids moving in 14% of steps. At 90 s:
- **Kalshi→Polymarket:** +0.177 ± 0.082 (t 2.2). The first such sample
  was #19 on Oct 20: +0.321 ± 0.134 (t 2.4).
- **Polymarket→Kalshi:** +0.061 ± 0.059.

Both directions were pooled over every session in the local log. The
sampler's estimator was re-run on each session bounded to [start, end]
(the daily sampler bounds only the start), on tennis, a 30 s grid and
k = 3. It reproduces the values reported at the time to the third
decimal (e.g. Oct 20 Kalshi→Polymarket +0.321 ± 0.134; Oct 26
Polymarket→Kalshi +0.048 ± 0.033).

| 90 s, inverse-variance pooled | estimate | t | sessions with t ≥ 2 |
|---|---|---|---|
| Kalshi→Polymarket, 19 sessions (Oct 6–27) | **+0.0066 ± 0.0050** | +1.3 | 2 of 19 |
| Polymarket→Kalshi, same 19 | **+0.0370 ± 0.0097** | +3.8 | 1 of 19 |

**Kalshi does not follow Polymarket.** The two t ≥ 2 sessions are a
little more than chance at one fixed horizon (about 0.4 expected), and
the pooled estimate closes under 1% of the gap per 90 s (t 1.3).

The direction this result is about holds at t 3.8 on these 19 sessions.
The daily tally had carried it as ≈ +0.051 ± 0.010 (t ≈ 5.3) over 23
samples. That figure included the pre-Oct-6 samples, whose books are in
an earlier database and cannot be re-run here. With their documented
four-active-sample estimate (+0.126 ± 0.024) folded in, the pool is
≈ +0.050 ± 0.009 (t ≈ 5.5). The tally's level is right, but only the
19-session figure is re-derivable from data on hand. Neither crosses the
"pooled t under 3" line.

Nothing here changes the verdict or proposes a trade. The gap still
averages under a point. Hitting the lagging ask still marks out negative,
as in every earlier sample. The maker experiment remains the only use of
the lag.

**Addendum, 2026-10-31 — pooled Kalshi→Polymarket crossed t 2; Kalshi
follows weakly, and it is still nothing to trade.** The daily rule writes
this up when the pooled reverse direction reaches t ≥ 2.000 (unrounded).

Pooled with the same estimator as the 2026-10-27 addendum, re-run on
every logged session (tennis, 30 s grid, k = 3, each session bounded to
[start, end]):

| 90 s, inverse-variance pooled | estimate | t | sessions with t ≥ 2 |
|---|---|---|---|
| Kalshi→Polymarket, 23 sessions (Oct 6–31) | **+0.0094 ± 0.0042** | +2.22 | 4 of 23 (Oct 20, 27, 30, 31) |
| Polymarket→Kalshi, same 23 | **+0.0261 ± 0.0060** | +4.38 | 3 of 23 |

The pooled Kalshi→Polymarket t went 1.3 (Oct 27, 19 sessions), 1.4,
1.9, 1.991 and then 2.22 on Oct 31.

Today's sample #30 (Oct 31 12:07Z) is a busy one: 29 pairs, gap sd
0.0086, and mids moving in 15% of steps. At 90 s it gives
Polymarket→Kalshi +0.097 ± 0.032 (t 3.0) and Kalshi→Polymarket
+0.071 ± 0.035 (t 2.0).

Three things temper the crossing:

1. **Repeated looks.** The pool is re-read every day and was written up
   on the first day it crossed. A t of 2.2 reached by looking daily is
   weaker evidence than the same t at a fixed sample size.
2. **Noisy quiet sessions.** Oct 30 had mids moving in about 3% of steps
   and gave +0.433 ± 0.209. Few moves give large, noisy betas in both
   directions. The pool down-weights them by their errors, but they still
   count toward the "t ≥ 2" session tally.
3. **One horizon.** The pooled Polymarket→Kalshi estimate swings with
   which sessions are precise. It fell from +0.0389 (Oct 29) to +0.0236
   (Oct 30) when a quiet session with se 0.009 entered, then rose to
   +0.0261. Its t stayed above 3 throughout. This addendum, like the last
   one, pools only the 90 s horizon.

**Reading.** Kalshi follows Polymarket at most weakly. It closes about
1% of the gap per 90 s, against about 2.6% for Polymarket toward Kalshi
on the same sessions. This sharpens the 2026-10-27 line ("Kalshi does not
follow Polymarket") to "follows at a third of the reverse rate, if at
all". The direction this result is about still dominates.

The gap averages 0.4–0.6 points, so Kalshi closing 1% of it is about
0.005 points per 90 s. That is nothing a taker or a maker can earn, on
either venue. No verdict changes, nothing is funded, and the maker
experiment remains the only use of the lag.

**Addendum, 2026-11-01 — the pooled Polymarket→Kalshi t fell under 3,
and the pool's weighting, not the market, is why.** The daily rule writes
this up when the pooled main direction drops under t 3.000 (unrounded).

Pooled with the fixed method over 24 sessions (Oct 6 – Nov 1):

| 90 s, inverse-variance pooled | estimate | t | sessions with t ≥ 2 |
|---|---|---|---|
| Polymarket→Kalshi | **+0.0097 ± 0.0035** | +2.78 | 3 of 24 |
| Kalshi→Polymarket | **+0.0085 ± 0.0036** | +2.38 | 4 of 24 |

The day before (23 sessions) these were +0.0261 ± 0.0060 (t 4.38) and
+0.0094 ± 0.0042.

Sample #31 (Nov 1 12:08Z) had 37 tennis pairs, mids moving in 14% of
steps, and a gap sd of **0.046** points, five times the usual. At 90 s it
gave Polymarket→Kalshi +0.001 ± 0.004 and Kalshi→Polymarket
+0.006 ± 0.007. Two pairs drive the gap sd. Per the fixed method, they are
named here, not filtered:

- **`KXATPCHALLENGERMATCH-26NOV01ROSBAL`** (Taranto qualifying,
  Rossi v Balestrieri): a gap of +26 points, sd 0.2. The match started at
  09:00Z, three hours before the session. Kalshi was trading it in play
  (Balestrieri 0.20–0.25). Polymarket's deep book sat at 0.515/0.485 and
  did not move, with ~2,000 and ~8,000 contracts at the touch. Both venues
  list the same match; one book was live and the other was frozen.
- **`KXWTAMATCH-26NOV02JACTAG`**: +9.7 points, sd 1.8, against a Kalshi
  spread of about 16c.

**Mechanism.** A pair with a large gap that never closes contributes a
lot of variance in the regressor and no response. That pulls the session's
beta toward zero with a small standard error. Inverse-variance pooling
then gives the session the most weight. Sample #31 carries about 69% of
the pooled Polymarket→Kalshi weight; the next largest is Oct 30 at about
14%, the quiet session the 2026-10-31 addendum already flagged. The pooled
figure now mostly reports one session in which two books did not move.

**What changes and what does not.** The fixed method's number is the
record, and it is reported above as computed. Read with the weights
beside it, the main direction is not refuted. It is unmeasured by this
pool, because two near-static sessions out of 24 dominate it. The two
directions are now within one standard error of each other.

**Not done.** No session or pair was dropped after seeing it, and no
change to the method is applied. Two candidate changes would each be a
method change that needs registering before the next read, not a repair
of this one:

- pool sessions with equal weights; or
- exclude pairs whose book did not change in the session, or whose
  match had already started on one venue only.

The verdict is unchanged: no taker trade at any horizon, nothing funded,
and the maker experiment remains the only use of the lag.

**Note, 2026-11-05 — the session database was lost; the pool continues
from its published summary.** The check-in sandbox was reset between the
Nov 4 and Nov 5 reads and its uncommitted `data/twobook.sqlite` (27 tennis
sessions, Oct 6 – Nov 4) went with it. The sessions can no longer be
re-run. The last read of the full pool stands as the record of those 27:
Polymarket→Kalshi **+0.0105 ± 0.0034** (t 3.056), Kalshi→Polymarket
**+0.0090 ± 0.0035** (t 2.546), with the Nov 1 session holding about 68%
of the Polymarket→Kalshi weight.

An inverse-variance pool is a sum over sessions, so later sessions can
still be added to it from that summary. The only loss is precision: the
summary is rounded to four decimals, which moves t by a few hundredths.
From Nov 5 the daily read reports two figures:

- the pool of the sessions in the new database, re-run by the committed
  estimator (`scripts/checkin/twobook_sessions.py`, same method: 30 s
  grid, k = 3, pair-clustered errors, sessions bounded to [start, end]);
- that pool combined with the 27-session summary above.

Session #35 (Nov 5 13:37Z) is the first in the new database: 35 pairs,
gap sd 0.0078, mids moving in 14–18% of steps. At 90 s it gives
Polymarket→Kalshi +0.236 ± 0.125 (t 1.9) and Kalshi→Polymarket
−0.089 ± 0.101. Combined with the summary: +0.0107 ± 0.0034 (t 3.14) and
+0.0089 ± 0.0035 (t 2.54). Session #35 carries 0.07% and 0.12% of the
weight. The addendum triggers (a sign flip of either pooled estimate, or
a registered change of method) apply to the combined figure.

## Result 11 (both venues): other sports and categories — no arbitrage, and the cheaper venue is also the sharper one

_2026-10-02, 22:45–23:30Z. Three measurements: (a) the fee landscape of
every Kalshi series (14,577) and of every market in Polymarket's top 1,000
events by 24h volume (29,429 markets); (b) one snapshot of both venues'
order books for every game listed on **both** Kalshi and Polymarket in
six sports (`sportsbot venue-survey`, data only); (c) the repo's
cross-category `arb-scanner` run once across all 10,255 Polymarket and
136,083 Kalshi markets._

**Fees are flat on Kalshi and vary by category on Polymarket.** Kalshi:
every series is `quadratic` at multiplier 1.0 (1.75 points taker at
p = 0.5) except 18 MLB series at 0.5 and 14 fee-free one-offs (BTC/ETH
year-end ranges, annual GDP, a few Iran and Trump political binaries);
160 series — all the major game markets (NFL, NBA, NHL, EPL, UCL, tennis,
MLB) — charge makers a quarter of the taker fee, the rest charge makers
nothing. Polymarket: fees are on for 92.5% of top-event volume, at a
rate that depends on the category:

| Polymarket category | markets | 24h volume | fee rate | median spread | median liquidity |
|---|---|---|---|---|---|
| NFL | 60 | $342k | **0.03** | 0.003 | $103k |
| NBA | 113 | $273k | **0.03** | 0.001 | $54k |
| MLB | 165 | $290k | 0.03 | 0.020 | $1.9k |
| NHL | 180 | $914k | 0.05 | 0.010 | $29k |
| Tennis | 460 | $1.05M | 0.05 | 0.040 | $2.1k |
| UFC | 261 | $276k | 0.05 | 0.140 | $3.2k |
| Soccer | 3,898 | $4.27M | 0.05 / 0.03 | 0.040 | $1.0k |
| Crypto | 701 | $4.72M | 0.07 / 0.04 | 0.010 | $22k |
| Politics | 3,447 | $12.3M | 0.04 / 0.05 (88% on) | 0.040 | $2.5k |
| Geopolitics | 118 | $600k | fee-free (2% on) | 0.030 | $12k |
| Weather | 1,529 | $1.57M | 0.05 | 0.007 | $2.4k |

**Both-venue snapshot, 156 paired games** (medians; "rt cost" = spread +
two taker fees at mid, the cost of a round trip taken on that venue):

| sport | pairs | spread K / PM | taker fee at mid K / PM | rt cost K / PM | gap sd | box > 0 | best box | depth K / PM |
|---|---|---|---|---|---|---|---|---|
| NFL | 21 | 0.010 / 0.010 | 0.0163 / **0.0070** | 0.043 / **0.025** | 0.006 | 0 of 21 | −0.013 | 11.9k / 21.3k |
| NHL | 48 | 0.030 / 0.010 | 0.0173 / 0.0123 | 0.065 / **0.035** | 0.009 | 0 of 48 | −0.024 | 60 / 31 |
| NBA (preseason) | 23 | 0.050 / 0.050 | 0.0175 / 0.0115 | 0.083 / 0.069 | 0.100* | 0 of 23 | −0.019 | 935 / 31 |
| UFC | 13 | 0.010 / 0.010 | 0.0154 / 0.0108 | 0.041 / **0.032** | 0.010 | 0 of 13 | −0.013 | 5.2k / 13.8k |
| tennis | 14 | 0.010 / 0.010 | 0.0156 / 0.0113 | 0.041 / **0.033** | 0.006 | 0 of 14 | −0.0004 | 3.5k / 4.7k |
| MLB (postseason) | 12 | 0.015 / 0.010 | **0.0086** / 0.0122 | **0.032** / 0.035 | 0.008 | 0 of 12 | −0.019 | 865 / 37 |

\* The NBA "gap" is not a price gap: Kalshi's preseason books were
0.14 / 0.87 placeholders against live Polymarket quotes. Every other
sport's venues agree to within a tick, as in Result 10.

**No box anywhere.** Not one of 156 pairs lets YES on one venue plus NO
on the other be bought under $1 after fees; the closest is tennis at
−0.04 points. The cross-category `arb-scanner` (text-similarity pairing,
fees modelled as Kalshi 0.07 flat and Polymarket zero — both now wrong,
see below) matched 79 pairs; the only "edges" above 2% net are 2.4–2.7%
locked for a year or more on 3–7-cent longshots (a 2028 nominee, an IPO
"before 2027") or on questions that are not the same question ("best AI
model" against "best coding model", flagged suspect by its own
quarantine). Nothing to run money through.

**Where fees are more favourable.** On Polymarket, NFL and NBA at 0.03
are the cheapest sports markets on either venue: 0.7 points taker at the
middle, a 0.1–0.3-point spread and five-figure depth. They are also the
most efficient markets on either venue, which is why they are cheap —
the fee is lower where there is least to win. Kalshi is cheaper only for
MLB (0.5 multiplier: 0.86 vs 1.22 points at mid), and Kalshi's fee-free
series are a dozen multi-month political and macro one-offs with no
model behind them here. Polymarket's fee-free categories (geopolitics,
some politics) are likewise outside anything this repo can price. For
the US-legal path the comparison that matters is Polymarket US against
Kalshi, and Polymarket US's sports fee schedule has not been measured.

**What changes:** nothing in the sim. Adding sports does not add edge
when the price on both venues is already the same price; it adds fee
exposure. The survey is one command (`sportsbot venue-survey`) and worth
re-running when the NBA and NHL seasons are live, since both venues'
books there were thin or placeholders tonight. The `arb-scanner` fee
constants should be updated to the per-series Kalshi multiplier and the
per-market Polymarket schedule before its output is read again.

## Result 12 (Polymarket crypto Up/Down): the strategies in the X posts, measured

_2026-10-05. Three posts were put forward (@RetroValix on an HFT bot
combining spot-derived fair value, dynamic hedging and complete sets on
crypto Up/Down windows; @Dan1ro0 on a "Quant Directional Movement"
DMI/ADX system claiming +$809,704 in 214 days on BTC Up/Down; @0xNevsky on
memecoin sniping with moonbags). The third is DEX memecoin trading with an
affiliate link, outside anything this stack can measure or should touch.
The first two reduce to claims testable on real data. Markets: Polymarket
`btc-updown-5m-<epoch>` (5-minute BTC windows, fee rate 0.07 taker,
resolution = Chainlink BTC/USD 60-s TWAP at window end ≥ price at window
start), ~$40–50k volume per window, 288 windows a day._

**DMI/ADX directional signal: below a coin.** 45 days of Binance.US
1-minute BTC/USDT candles (64,257; Binance.com is geoblocked here, the
direction over a window is the same series up to venue basis), Wilder
DMI/ADX at periods 14 / 28 / 60, signal = +DI vs −DI at the window open,
gated by ADX. Break-even accuracy at a 0.50 entry with the 0.07 fee is
51.75%.

| period | ADX ≥ | 5-min n | accuracy | 15-min n | accuracy | 60-min n | accuracy |
|---|---|---|---|---|---|---|---|
| 14 | 0 | 12,281 | 0.480 ± 0.005 | 4,267 | 0.478 ± 0.008 | 1,068 | 0.493 ± 0.015 |
| 14 | 25 | 5,876 | 0.474 ± 0.007 | 2,040 | 0.470 ± 0.011 | 495 | 0.491 ± 0.023 |
| 14 | 40 | 1,539 | 0.454 ± 0.013 | 540 | 0.463 ± 0.022 | 150 | 0.460 ± 0.041 |
| 28 | 25 | 2,331 | 0.456 ± 0.010 | 820 | 0.457 ± 0.017 | 223 | 0.453 ± 0.033 |

Every cell is under 50% and the strongest trends (ADX ≥ 40) are the worst.
Five-minute direction mean-reverts slightly (48.5% of windows repeat the
previous direction), the opposite of what a trend indicator assumes.

**The wallet behind that post is real and is not that system.**
Polymarket's public data API for the linked address shows ~8,650
positions, $28.7M bought, roughly +$6.9M net, a $2,112 maker rebate and a
$309 taker rebate in a single day, 3,972 buys on Sep 24 alone at a median
$4 with prices spread from 0.09 to 0.88, and MERGE events (complete sets
redeemed). That is a two-sided market maker building sets on 5-minute
windows. Neither number reconciles with the post's +$809k, and nothing in
it is DMI/ADX.

**Spot-derived fair value: the market knows the reference price better
than a spot feed does.** A Brownian fair value P(up) = Φ(move / σ√(time
left)) at realized vol (5.2 bps a minute), fed the last *completed*
minute close before each market print (no look-ahead), on 10,079
in-window prints from 2,016 resolved windows (one week):

| minute | n | market print Brier | spot fair-value Brier | "fair > print + fee + 1 pt" rule, net per contract |
|---|---|---|---|---|
| 1 | 2,014 | 0.2313 | 0.2500 | −0.048 ± 0.012 |
| 2 | 2,016 | 0.1906 | 0.2327 | −0.030 ± 0.010 |
| 3 | 2,017 | 0.1542 | 0.2078 | −0.007 ± 0.009 |
| 4 | 2,015 | 0.1057 | 0.1805 | −0.019 ± 0.009 |
| 5 | 2,017 | 0.0453 | 0.1429 | +0.003 ± 0.012 |

A first pass of this test that used the close of the minute *containing*
the print (up to 60 s of look-ahead) showed +2 to +4 points per contract
at every minute; removing the leak removed all of it. Resolution agrees
with the Binance.US close direction in only 82.8% of windows: the
Chainlink TWAP is its own series, and the book tracks it.

**Complete-set building and mean reversion at minute prints: both lose.**
Buy the first side printing at or under T, then buy the other side if it
later prints at or under T (a $1 set), else hold to resolution:

| T | windows entered | sets completed | mean PnL per window |
|---|---|---|---|
| 0.30 | 1,988 | 14% | −0.031 ± 0.008 |
| 0.40 | 2,016 | 30% | −0.037 ± 0.008 |
| 0.45 | 2,016 | 40% | −0.047 ± 0.008 |

Plain mean reversion (buy the first side at or under T, hold): −0.014 to
−0.027 per contract (t −2 to −3). The oscillations that make sets
possible exist — 40% of windows print both sides at or under 0.45 — but
the leg you hold when the second never comes costs more than the sets
earn, and the fee takes the rest.

**Decision timing and late prints.** The winner first prints ≥ 0.97 in
minute 4 in 20% of windows, minute 5 in 42%, and only after the window
ends in 33%; most windows are open until the last minute. Late prints are
well calibrated: minute-4 prints ≥ 0.97 (n 1,340) win 99.9% at a mean
price 0.993, net **+0.005 per contract** after fee (se 0.001) — the
"near-resolution capture" the posts describe, at minute granularity and
at the last-trade price, which is an upper bound: the live book at six
seconds left showed a 28,000-contract bid already sitting at 0.999.
Whether anything is left at the ask in the last seconds is what the
seconds-level logger measures (addendum below).

**Verdict:** of everything in the three posts that can be tested, nothing
survives: the directional signal is below a coin, the fair-value rule
loses once look-ahead is removed, complete-set building and mean reversion
lose, and the one profitable wallet is a market maker. The remaining
question — a few tenths of a point in the last seconds — is a latency and
queue-position game against bots already resting at 0.999, not a
predictive edge. `sportsbot updown-log` / `updown-report` and the cached
week of windows (`data/cache/updown5m/`) reproduce this.

**Seconds-level addendum (2026-10-05 19:15–20:15Z, 11 resolved windows,
924 ticks).** The logger sampled the live book beside Coinbase spot every
3 s nominal, 3–30 s actual (each tick is three HTTP round trips from this
container). Too few windows to price the last tenths, but the mechanism
is visible: the book re-prices on 1–3 bps spot moves within a tick, and in
the window ending 19:40Z the UP contract went 0.21 → 0.77 → 0.91 while the
spot feed here still read −1.5 bps — the market saw the Chainlink move
before this feed did. In the last 30 s the winner's bid sat at 0.97–0.99
with 900–2,800 contracts behind it. The "spot-favoured side at its ask"
rule nets −23 to +10 points per contract across cells of 3–232 ticks,
which is noise. Measuring the last-seconds edge needs a sub-second
Chainlink-stream feed and co-located execution; from here it is not
measurable, and the queue already resting at 0.999 says who is taking it.

## Result 13 (other venues, arbitrage classes, HFT): what the wider market offers a $100 US account

_2026-10-05 21:00–22:30Z. Scope: every other venue with a reachable
public price feed from this environment, every arbitrage class the
literature documents, and the practical question of high-frequency
execution from this stack. All live snapshots; the paper cited is
Saguillo, Ghafouri, Kiffer & Suarez-Tangil, "Unravelling the Probabilistic
Forest: Arbitrage in Prediction Markets", arXiv 2508.03474 (IMDEA, Aug
2025)._

**Venues.** Of the exchanges a 2026 US account could use or read,
reachability and fees from here:

| venue | public read API | US-tradeable | fee | what it lists |
|---|---|---|---|---|
| Kalshi | yes | yes (CFTC) | 1.75 pts taker at mid (MLB 0.875); makers ¼ on game series | sports, politics, econ, weather, crypto |
| Polymarket (main CLOB) | yes | reads only; orders geoblocked | 0.03–0.07 by category, taker only | everything |
| Polymarket US | no public feed found | yes (Dec 2025) | not measured | sports |
| PredictIt | yes (`marketdata/all`) | yes, $850/contract cap | **10% of profit + 5% on withdrawal** | US politics only |
| Smarkets | yes (v3, unauthenticated reads) | no (UK) | 2% commission | sports, politics |
| Betfair | needs app key | no | 2–5% | sports |
| ProphetX, Novig, Sporttrade | no public API | yes (ProphetX 49 states) | p2p sports exchange | sports |
| ForecastEx (IBKR) | IBKR API only | yes | small, contracts accrue interest | econ, climate, politics |
| Overtime, Azuro, Limitless, Myriad | 401 / moved / 404 / empty | no (on-chain, non-US) | on-chain | sports, crypto |
| Manifold | yes | play money | none | everything |

**Arbitrage class 1 — dutch books within a venue.** Every multi-outcome
event on both venues, live: Polymarket's 19 fully two-sided negRisk
events (of 222 scanned, 1,229 books read) have a cheapest buy-all of
**1.0075** (a 3-way soccer line) and a median of 1.0475 after fees; no
event under $1 in either direction. Kalshi's 87 fully two-sided
mutually-exclusive events: 17 have YES asks summing under $1, but those
sets are not exhaustive ("51st state", "next pope"), so the sum under $1
is not a box; the exhaustive direction (NO on every leg) is above fair in
all 87. Zero dutch books.

**Arbitrage class 2 — the same question on two venues.**
*PredictIt vs Polymarket*, 35 matched 2028 contracts (both nominations
and the presidency): PredictIt quotes most names 1–5 points above
Polymarket, but after its 10% profit fee and 5% withdrawal fee **0 of 35
boxes are positive**; ignoring the withdrawal fee 17 would be, by 0.1–2.5
points, locked until 2028 under an $850 cap. *Smarkets vs Polymarket*,
23 matched tennis players tonight: on true matches the mid gap is within
±1.5 points and every box is −2 to −5 points; the four apparent +36 to
+71-point "boxes" are surname collisions (Zheng, Sun, Guo, Wang) between
different players, which is the standard failure mode of text-matched
cross-venue arbitrage and why the repo's `arb-scanner` quarantines big
"edges" as suspect. Kalshi vs Polymarket is Results 10–11: within a tick.

**Arbitrage class 3 — combinatorial (dependent markets).** The paper's
inequality: a box exists when a candidate's presidency YES bid exceeds
their nomination YES ask (buy nomination YES, buy presidency NO; payoff
≥ 1 in every state). Across 29 candidates priced on both Polymarket
events tonight: 4 positive by 0.03–1.04 points, all at 1–2-cent prices,
two of them last-name collisions (Trump / Trump Jr., two Johnsons). The
paper itself found 13 dependent pairs in a whole election year with
"average max profit around $100" per pair.

**What the literature actually measured.** The $39.6M headline is gross
extraction over April 2024–April 2025 on **86 million bets**, when
Polymarket charged **no fees**, concentrated in 2024-election politics;
the median profit per within-condition opportunity was **$0.60**; the top
wallet made $2.0M over 4,049 transactions; execution is non-atomic (one
leg can fail). Polymarket now charges 0.04–0.07 on exactly those
categories, which is larger than the median opportunity. The marketing
pages found by search ("9.6% average arb rate", "22% risk-free") are
affiliate funnels for bot subscriptions and do not survive the fee
arithmetic above.

**High-frequency execution from this stack.** Request latency from this
container is 0.2–1.3 s per call; the Up/Down logger could not hold a 3 s
cadence; Polymarket main-CLOB orders are geoblocked for US IPs and that
is not something to route around; Kalshi has no co-location. Result 12's
seconds-level sample showed the Up/Down book moving before the spot feed
here. Anything labelled HFT in the posts is a latency race this stack
cannot enter, and the fee at 0.5 (1.25–1.75 points) is larger than the
sub-second mispricings the race is for.

**Verdict:** adding venues adds price references, not profit. Every
arbitrage class is either closed (dutch books, cross-venue), eaten by a
fee schedule the literature pre-dates (PredictIt, Polymarket
post-2026), or a name-matching artefact. The two things in this document
with real evidence remain: fee asymmetry favours resting orders on both
venues, and Polymarket's tennis book follows Kalshi's in active sessions
(Result 10, pooled t 5.6). Both point at the same experiment — resting
maker orders on Polymarket US or Kalshi, minimum size, logged against the
Kalshi signal — and nothing measurable from here advances it further.

## Result 14 (Polymarket MLB): informed taker flow exists, and copying it does not pay

_2026-10-08 22:30–23:15Z. Prompted by three X posts on "copy the smart
wallets" (memecoin bots, influencer-wallet tracking). The claim reduces
to two questions on the public taker tape (`data-api.polymarket.com/
trades`, `takerOnly=true`; 685 resolved MLB moneylines, 60 days, 760,382
taker fills; `sportsbot wallet-follow`). Everything is PRE-GAME: the
close is the last pre-start print (rail-guarded), so an in-play fill has
no closing line and a copier could not match in-play latency anyway.
Wallets are ranked on the first 70% of games by start time and graded
only on the last 30% — ranking on the trades you then copy is
survivorship dressed as skill. CIs are percentile bootstraps clustered by
market. Fee: the MLB moneyline `feeSchedule` on Gamma reads rate 0.05
(checked live 2026-10-08; the 0.03 in Result 11 is the futures/champion
market's rate), so the copy leg pays 0.05·p(1−p) plus half a one-tick
spread._

**1. Is taker flow informed?** As a population, no: takers pay over the
close. Own-price CLV of every pre-game taker trade: ranking window
**−0.0033 [−0.0045, −0.0021]** (n 131,832, 479 markets); test window
**−0.0014 [−0.0028, −0.0001]** (n 55,609, 206 markets). That is the
"takers lose to makers" result from the Kalshi literature reproduced on
Polymarket MLB, at a third of a point.

**2. Can the best wallets be copied?** Two selections of 20 wallets from
the ranking window (≥ 20 trades over ≥ 5 markets; 1,023 of 18,034 wallets
qualified), graded on the test games:

| selection | test trades | own-price CLV | next-print CLV (no costs) | copy net CLV (30 s) | copy net CLV (300 s) |
|---|---|---|---|---|---|
| top 20 by realised profit/$ (what a leaderboard shows) | 63 | +0.0008 [−0.0041, +0.0055] | +0.0056 | **−0.0114 [−0.0159, −0.0069]** | −0.0126 |
| top 20 by closing-line value | 966 | **+0.0101 [+0.0073, +0.0132]** | **+0.0100 [+0.0073, +0.0124]** | **−0.0071 [−0.0098, −0.0047]** | −0.0092 |

Three things in that table:

* **Leaderboard selection finds nothing.** The wallets with the best
  realised profit per dollar in the ranking window barely trade out of
  sample (63 fills) and carry zero CLV there. Profit over a few weeks of
  binaries is luck; it does not predict the next weeks.
* **CLV selection finds real information.** The 20 best-CLV wallets keep
  **+1.0 point at their own price out of sample** (t ≈ 6.7), and the
  information is still there at the next print 30 s later (+1.0) and
  five minutes later (+0.8): these trades predict where the line closes,
  not merely stale quotes they happened to hit.
* **It is not copyable as a taker.** Crossing the spread 30 s behind
  them and paying the 0.05 fee nets **−0.7 points** (CI −1.0 to −0.5).
  The signal survives the delay; the costs eat it. At the 0.03 rate the
  futures markets carry, the same copy would net −0.2 [−0.5, +0.0] — a
  lower bound on how far it is from working, not a result.

**Who it is.** 572 of the 966 test trades (59%) come from one wallet
(`0x2a69…`, public name "UpTheBlues"): 822 pre-game taker fills across
87 of the 685 games, every one a BUY in a uniform ~$265 clip, median 1.5
hours before first pitch, median price 0.47, $195k deployed on MLB in 60
days, +0.8 points CLV out of sample. That profile is a sharp-line taker
in fixed clips — the strategy this repo's rank-1 harness grades, run by
someone else — and its gross +0.8 is about the taker fee at mid. The
other informed wallets are 40–60 fills each at +1.3 to +1.9 points. The
remaining 6 of 20 traded nothing in the test window.

**What it changes.** Nothing for a taker, and one thing for the maker
plan. "Copy the smart wallets" is dead in the form the posts sell it:
leaderboard wallets carry no information and informed wallets cannot be
followed across the spread. But the +1.0 point that survives at the next
print is exactly what a resting order in the informed direction would
collect without crossing or paying the fee — if it fills before the line
moves, which is the adverse-selection question rank 2 exists to answer.
Informed-flow direction therefore joins the sharp line as a second
candidate signal for the maker-only experiment, data-logged alongside it;
it earns no stake on its own, least of all one wallet's.

**Tennis (600 highest-volume resolved markets, 32 days, 78,469 pre-game
taker fills).** Nothing persists. Population taker CLV −0.47 points in
the ranking window (CI excludes zero), −0.03 [−0.35, +0.35] in the test
window (n 22,802). The 20 best-CLV wallets from the ranking window carry
**−0.36 [−1.48, +1.07]** at their own price out of sample (189 trades)
and −1.65 [−2.76, −0.17] copied; the 20 most profitable carry +1.84
[−0.07, +3.78] at their own price and +0.48 [−1.79, +2.51] copied (306
trades), with realised returns of +0.66 per dollar inside a CI that spans
−0.09 to +2.04 — longshot noise, not information. Tennis intervals are an
order of magnitude wider than MLB's because the informed activity, where
it exists, is spread thin across many small wallets; no selection rule
produces a wallet set that is still informed the following weeks.

**Parity check (same session).** The Polymarket market backtest can now
run the bot's own `evaluate_market_verbose` under `config/default.yaml`
(`--policy live`) instead of the harness's own rules: MLB 303 priced, 4
bets, mean CLV −0.005; tennis 9,572 resolved / 7,989 priced, 422 bets,
mean CLV −0.0062 (24% CLV-positive, paper ROI +7.9% on a 36% hit rate).
Same shape as Results 8 and 9: the live policy would not have done
better. The maker variant also gained a strict fill model (a later
pre-start taker print must trade through the resting bid, from the same
tape), so "fills assumed" is no longer the only maker number.

## Result 15 (Polymarket MLB): resting at the touch earns the spread — if you are at the front of the queue

_2026-10-12 13:00–13:40Z. Candidate-queue item 2 from Result 14: the
informed flow that cannot be copied across the spread — is it a place to
REST? Same construction as Result 14 on the current 60-day window (635
resolved MLB moneylines, 686,114 taker fills; train 444 / test 191 games
by start time; `sportsbot wallet-follow --maker-ticks`). For every
pre-game taker print the copier rests a bid one tick under the taker's
price on the same side, and fills only when a later pre-start print
crosses that level — the paper venue's rule (`core.books.print_crosses`),
so this number and the live paper book agree by construction. Three
cancel deadlines: the bot's 120 s, 30 minutes, and resting to the start.
CLV is the close minus the rest; no taker fee; the 15% maker rebate is
ignored. Front of queue is implied by the rule, which is the whole
caveat and is quantified below._

**Population baseline — rest one tick under every pre-game print**
(27,185 of 54,369 test prints sampled, test-window taker CLV at own
price −0.0015 [−0.0027, −0.0001]):

| deadline | fill rate | median wait | CLV on fills | markets |
|---|---|---|---|---|
| 120 s | 20.9% | 30 s | **+0.0070 [+0.0058, +0.0082]** | 182 |
| 30 min | 55.5% | 225 s | **+0.0061 [+0.0050, +0.0072]** | 191 |
| to start | 83.4% | 688 s | **+0.0054 [+0.0040, +0.0066]** | 191 |

Two ticks under instead of one: fills 0.7% / 5.1% / 25.3%, CLV −0.0099
[−0.0176, +0.0072] / +0.0014 [−0.0095, +0.0112] / +0.0006 [−0.0032,
+0.0039]. The edge lives at the touch and nowhere deeper.

**In the informed direction** (the 20 best-CLV wallets from the ranking
window, 447 test trades; own-price CLV +0.0154, next-print +0.0125,
taker copy −0.0044 — Result 14's numbers on the rolled window):

| deadline | fills | median wait | CLV on fills | markets |
|---|---|---|---|---|
| 120 s | 92 / 447 (20.6%) | 10 s | **+0.0182 [+0.0151, +0.0201]** | 26 |
| 30 min | 150 / 447 (33.6%) | 30 s | **+0.0163 [+0.0131, +0.0181]** | 42 |
| to start | 213 / 447 (47.7%) | 238 s | **+0.0113 [+0.0063, +0.0140]** | 72 |

The leaderboard wallets (ranked by realised profit) give +0.0045
[+0.0002, +0.0089] / +0.0057 [+0.0028, +0.0085] / +0.0007 [−0.0030,
+0.0043] — the population number, as Result 14 would predict. Realised
return per dollar on fills is noise everywhere (every interval spans zero
except the informed rest-to-start, +0.63 [+0.03, +1.17] on 72 markets);
judge by CLV.

**What the fills actually are.** Of the 92 informed-direction fills under
the 120 s deadline, 91 crossing prints were exactly *at* the rest level
and 89 were opposite-direction takers: a seller hitting the bid seconds
after the informed buyer lifted the ask. The rest therefore *joined* an
existing bid queue in a one-tick book; it improved nothing, and the fill
is credited only because the rule puts it at the front of that queue. The
sample is also concentrated: one game supplied 38 of the 92 fills and two
wallets 56. The population baseline has the same character with far more
clusters (182–191 markets).

**What this is.** The maker side of Result 14's "takers lose to makers":
a resting order at the MLB touch collects about +0.6 pt of CLV when it
fills, and +1.1 to +1.8 pt when it rests behind informed flow — the first
measured, interval-bounded positive CLV in this project. And **what it is
not**: a fill-rate estimate. Every fill here is a queue-priority fill at
the existing bid, and one tick deeper the fills and the CLV both
disappear. The tape cannot say what share of these a *new* order would
get; the two-book sessions (Result 10) show the touch queue is where
fills arrive when price is moving against you. On Kalshi the maker fee
(0.0025 × 0.5 per MLB contract) would take ~0.12 pt of the 0.6.

**Tennis (2,000 highest-volume resolved markets, 60 days, 1,922,093
taker fills; train 1,400 / test 600).** Nothing. The population maker
baseline one tick under every print fills 20.3% / 51.3% / 83.7% under
the same deadlines and earns **−0.0035 [−0.0120, +0.0051] / −0.0005
[−0.0075, +0.0052] / +0.0011 [−0.0038, +0.0051]** on 472–592 markets —
the spread a tennis maker collects at the touch is eaten by adverse
selection to within half a tick of zero. The 20 best-CLV wallets carry
−0.0028 [−0.0263, +0.0179] at their own price out of sample (522
trades; Result 14's "no persistent wallets" again), and resting behind
them gives −0.0003 to −0.0049 with intervals ±2.5 pt. The MLB number is
therefore a property of MLB's books — wider, slower, with informed
clips to rest behind — not of resting orders in general, which is also
what the two-book sessions say about the two sports.

**What it changes.** Rank 2 moves from plausible to the only candidate
with a positive measured number, conditional on queue position — and
that condition is exactly what the minimum-size live maker order in
"What this rules in and out" was proposed to measure: post at the touch,
record fill rate and CLV per fill, size irrelevant. Informed-flow
direction is confirmed as the second signal for *where* to rest (it
roughly doubles the CLV per fill), data-logged, no stake of its own.
Nothing here supports a taker trade, a model, or a larger stake; the
paper book's tape-verified fills now measure the same quantity live, and
the gate still needs 200 CLV-graded fills with the interval above zero.

### Result 15, addendum (2026-10-13): NHL and NFL carry the same touch edge; NBA is not measurable yet

_Same construction, same code (`wallet-follow --maker-ticks 1`), on the
Polymarket moneylines the MLB season leaves behind in November: hockey
(Gamma tag 899, last 14 days: 89 resolved games, 17,448 pre-game taker
fills, train 62 / test 27 by start time), football (tag 450, last 45
days: 80 resolved games, 67,393 fills, train 56 / test 24; which leagues
the tag mixes was not checked) and basketball (tag 745, last 14 days:
40 resolved games, 12,382 fills, train 28 / test 12, eleven of them with
pre-game prints; early October is before the NBA regular season, so these
are pre-season or other-league books). Population taker CLV at own price
on the test games: hockey −0.0026 [−0.0039, −0.0013], football −0.0017
[−0.0035, +0.0003], basketball −0.0090 [−0.0194, +0.0036] — takers lose
to makers in all three, as in MLB. Intervals are clustered by market and
the market counts are small (27 / 24 / 11); read the widths._

**Population maker baseline, one tick under every pre-game print:**

| sport | deadline | fill rate | median wait | CLV on fills | markets |
|---|---|---|---|---|---|
| hockey | 120 s | 13.3% | 21 s | **+0.0063 [+0.0026, +0.0113]** | 27 |
| hockey | 30 min | 44.8% | 359 s | **+0.0055 [+0.0040, +0.0071]** | 27 |
| hockey | to start | 83.3% | 1,461 s | **+0.0042 [+0.0029, +0.0055]** | 27 |
| football | 120 s | 29.3% | 24 s | **+0.0053 [+0.0041, +0.0063]** | 24 |
| football | 30 min | 59.6% | 127 s | **+0.0065 [+0.0056, +0.0077]** | 24 |
| football | to start | 92.2% | 511 s | **+0.0054 [+0.0043, +0.0064]** | 24 |
| basketball | 120 s | 27.3% | 15 s | −0.0032 [−0.0133, +0.0109] | 11 |
| basketball | 30 min | 55.6% | 129 s | −0.0243 [−0.0545, +0.0063] | 11 |
| basketball | to start | 82.2% | 597 s | −0.0149 [−0.0324, +0.0050] | 11 |

For comparison MLB gave +0.0070 / +0.0061 / +0.0054 on 182–191 markets
and tennis −0.0035 / −0.0005 / +0.0011 on 472–592. Hockey and football
are the MLB number — about half a point of CLV per fill at the touch,
interval above zero at every deadline — on a tenth of the markets.
Basketball's intervals span zero and lean negative; with eleven
pre-season markets and one tape page lost to a 429 that is "not
measured", not "none". Realised return per dollar spans zero everywhere
(hockey +0.06 to +0.09 ± 0.17, football +0.10 to +0.25 ± 0.3); judge by
CLV.

**Informed direction.** Neither hockey nor football has persistent
informed wallets on this window: the 20 best-CLV train wallets carry
+0.0010 [−0.0012, +0.0039] (hockey, 967 test trades) and +0.0029
[−0.0031, +0.0096] (football, 203) at their own price out of sample, so
resting behind them earns the population number (+0.0072 to +0.0083
hockey, +0.0059 to +0.0097 football) rather than the doubling MLB
showed. Basketball's best-CLV wallets do carry +0.0238 [+0.0058,
+0.0466] out of sample and resting behind them +0.0139 to +0.0181 — on
eleven markets, which is a lead to re-measure in the regular season, not
a finding.

**What this is.** The touch edge is a property of slow pre-game
team-sport books, not of MLB: the two sports where the tape shows takers
paying about half a point to whoever rests at the touch are the two
whose seasons run through the winter. Tennis (one-tick books, fast,
individual sport) and the arbitrage desk's 15-minute crypto binaries
(fast, resolved in minutes) are where resting at the touch loses, which
is the information-speed reading of all of these together. The caveat is
unchanged and binding: every fill here is a queue-priority fill at the
existing bid, and the fill share of a *new* order is the quantity only a
live minimum-size order can measure.

**What it changes.** The paper sim's touch arm now rests on hockey and
football moneylines as well as MLB (`touch.sports` in `config/sim.yaml`;
these sports have no model, so the arm quotes their books even when the
sharp harness has no line to price them with — it needs none), so the
paper fill-share evidence keeps accruing after the World Series. The
pre-registered live test (`docs/MAKER_TEST.md`) can run on NHL and NFL
on Kalshi with the same $1-a-side terms; NBA waits for a regular-season
re-measurement with at least 60 days of games. Nothing here changes the
gate (200 CLV-graded fills, interval lower bound above zero) or supports
a stake above the minimum.

## Result 18: learning from the wallets instead of copying them — what they do, and the maker versions

_2026-10-09 03:00–05:00Z. Two follow-ups to Result 14 and to a further X
article (@Dan1ro0, "50+ Polymarket bots… BTC Up/Down 5m"): (a) can the
informed MLB flow be taken without the delay and the fee, i.e. as a resting
order; (b) do the article's paired-position structures work as a MAKER,
since Result 12 measured only their taker versions and the one profitable
wallet behind these posts is a two-sided maker. Reproduce with
`sportsbot wallet-follow baseball --maker` and `sportsbot updown-maker`._

**(a) What the informed MLB wallets do.** Same data and split as Result 14
(683 games, 70/30 by start, the 20 best-CLV wallets chosen on the first
part only). On the ranking window, against the whole taker population:
they trade earlier (median **9.2 h** before first pitch vs 5.3 h), larger
(median $60 vs $9; p90 $1,067 vs $146), and lean to the underdog (40% of
their trades on the favourite vs 54%). Their test-window CLV is the same
whatever the price did in the 30 minutes before (+1.04 after a fall,
+1.04 flat, +0.97 after a rise) — they are not reading the tape, they are
acting on information from outside it — and it is largest at 6 h+ before
the start (+1.4) and smallest inside the last half hour (+0.8). That is
the profile of a sharp-line or lineup/pitcher-news trader. Wallet-blind
proxies for it do not hold up: large prints (≥ $200) carry −0.2 to −0.05
points in the ranking window and +0.3 to +0.4 in the test window, and a
broader "informed" set (81 wallets with train t ≥ 2) carries nothing.
Chasing a move is the one stable population pattern: buying after the
own-side price rose ≥ 1.5c in 30 minutes returned −1.3 points in the
ranking window (CI excludes zero; test −0.3, CI spans zero).

**Delay was never the problem; the fee is.** The taker copy nets −0.69 /
−0.71 / −0.71 points at a 2 / 10 / 30 s delay (n 972). The information
survives the delay; the 0.05·p(1−p) fee plus half a spread eats it.

**The maker version needs queue position the tape cannot show.** Rest a
post-only bid in the informed direction instead. A bid AT the informed
price is only possible when that ask level was used up by their trade; the
next same-direction print says it was still there in 74% of signals
(where a bid at that price would cross and pay the fee). So the order is
placed at the signal price when the ask was consumed (44 of 308 signals)
and one tick lower otherwise, cancelled after 10 or 60 minutes:

| fill model | cancel | fill rate | filled CLV | per signal |
|---|---|---|---|---|
| strict (a print trades THROUGH the bid) | 10 m | 4.9% | +0.0184 [+0.0020, +0.0367] (n 15) | +0.0009 |
| strict | 60 m | 9.5% | +0.0073 [−0.0039, +0.0176] (n 27) | +0.0007 |
| front of queue (a print AT the bid fills it) | 10 m | 26.6% | +0.0119 [+0.0075, +0.0158] (n 82) | +0.0032 |
| front of queue | 60 m | 42.8% | +0.0079 [+0.0049, +0.0114] (n 122) | +0.0034 |

Without the dominant wallet the table is the same to a tenth of a point.
Under the strict model the order almost never fills; under the
front-of-queue bound it earns about a third of a point per signal — about
$0.17 on a $50 order, ~300 signals over the 205 test games. Where the truth sits
between those rows is queue position, which only real orders measure. The
first pass of this test showed +0.84 points at a 54% fill: that was bids at
the informed price that would have crossed the still-standing ask, i.e.
taker fills booked as maker fills.

**What to take from them.** Their edge is earlier access to the same
external information, not anything on the Polymarket tape. The
repository's version of that is the sharp-line harness (rank 1, built,
waiting on `ODDS_API_KEY`): it reads the source they appear to read, at the
same time, and can post a resting bid at a Pinnacle-derived fair value
instead of following anyone. Following wallets adds a delay and a
dependence on one account (59% of the signal) to a source we can read
directly.

**(b) BTC Up/Down 5m as a maker: every structure loses, for a structural
reason.** 2,016 resolved windows, 2026-10-02 03:20Z to 10-09 03:15Z (every
window in the week; Up won 50.9%), each window's full public taker tape
(median ~1,500 prints). Rest one-share bids at T on Up and on Down when the
window opens; when a leg fills, stop bidding that side (inventory limit) and
either keep the other bid at T or raise it to 1 − (first leg) − m, the
"working price = fair value − inventory penalty" completion the article
describes; optionally re-post after a completed set (up to 5); cancel 10 s
before the end and hold anything unpaired. Maker fee 0; the 20% rebate is
shown, not added:

| bid T | second leg | strict fills, PnL per window | front-of-queue bound | sets / window | windows left unpaired | rebate |
|---|---|---|---|---|---|---|
| 0.20 | m = 0.01 | −0.0386 ± 0.0020 | −0.0171 ± 0.0016 | 0.77 | 23% | +0.004 |
| 0.30 | m = 0.02 | −0.0478 ± 0.0029 | −0.0319 ± 0.0026 | 0.79 | 21% | +0.005 |
| 0.40 | hold at T | −0.0721 ± 0.0067 | −0.0596 ± 0.0066 | 0.55 | 45% | +0.005 |
| 0.45 | m = 0.02 | −0.0875 ± 0.0044 | −0.0781 ± 0.0043 | 0.77 | 23% | +0.006 |
| 0.49 | hold at T | −0.1133 ± 0.0050 | −0.1078 ± 0.0049 | 0.74 | 26% | +0.006 |
| 0.45 | m = 0.02, up to 5 sets | −0.2379 ± 0.0056 | −0.2108 ± 0.0057 | 2.72 | 65% | +0.021 |

All 60 cells of the grid (T 0.20–0.49 × hold / m 0.02 / m 0.01 × 1 or 5
sets × both fill models) are negative, in both halves of the week, and the
rebate never covers the gap. The mechanism is exact rather than
statistical: a leg is left unpaired precisely when the price never comes
back through the other bid, and in a window that ends at 0 or 1 that means
it lost — **0 of 701 unpaired legs won** (T 0.45, hold). Completed sets earn
1 − 2T or m; the legs that never pair cost their whole price; and re-posting
for more sets only adds more chances to be left holding the loser. The
article's warning ("until the second outcome has been acquired, the
position is not really arbitrage") is the whole result. The profitable maker
behind these posts (Result 12) is not doing this with a resting ladder;
whatever it does needs sub-second quote management against Chainlink, which
this stack cannot measure (Result 12 addendum) or run.

**Verdict.** Nothing new to trade. (a) The informed MLB direction is real
but reaching it without a fee depends on queue position (strict fills
≈ 0, front-of-queue ≈ +0.3 points per signal); the durable lesson is the
source, which the sharp-line harness already targets. (b) Maker paired
positions on BTC 5-minute windows lose in every configuration, because the
unpaired leg is by construction the losing one.

## Result 19 (Polymarket MLB): the maker side is paid, a little, on small fills — rank 3 of the research report

_2026-10-09 04:30Z. `sportsbot maker-flow baseball` on the Result 14/15
tape (683 games, 70/30 by start). Every pre-game taker fill has a maker who
holds the opposite side at the taker's price; grade that side against the
close and at settlement, split by trailing VPIN (50 volume buckets per
market, 20-bucket window, terciles fitted on train: 0.873 / 0.950), fill
size and price. Maker fee 0; the 20% rebate would add +0.24 points a share
on this price mix and is not included._

| | train (478 games, 131,954 fills) | test (205 games, 55,361 fills) |
|---|---|---|
| maker CLV to close | **+0.0033** [+0.0020, +0.0045] | **+0.0015** [+0.0001, +0.0027] |
| held to settlement | +0.0239 [+0.0015, +0.0440] | −0.0018 [−0.0375, +0.0313] |
| VPIN low tercile | +0.0106 [+0.0056, +0.0136] | +0.0030 [+0.0005, +0.0052] |
| VPIN mid | +0.0033 [+0.0026, +0.0039] | +0.0018 [+0.0007, +0.0030] |
| VPIN high | +0.0030 [+0.0022, +0.0037] | +0.0014 [+0.0004, +0.0023] |
| fills under $10 | +0.0036 [+0.0023, +0.0049] | +0.0028 [+0.0009, +0.0047] |
| fills $10–100 | +0.0031 [+0.0015, +0.0051] | +0.0015 [+0.0003, +0.0026] |
| fills $100–1,000 | +0.0027 [+0.0009, +0.0047] | **−0.0021** [−0.0038, −0.0006] |
| fills ≥ $1,000 | +0.0005 [−0.0009, +0.0020] | **−0.0038** [−0.0054, −0.0023] |

Four things follow. **The maker side is paid on average** — a few tenths of
a point to the close, plus the rebate, against the taker's −0.15 to −0.33
(Result 14): the mirror image, as it must be. **Settlement cannot decide
it**: 205 games put a ±3.5-point interval around the settlement mean, an
order of magnitude wider than the effect, which is why CLV stays the
metric. **Toxicity sorts the way Bartlett & O'Hara say** — low trailing
VPIN pays makers most in both halves, high least — but here even the high
tercile is positive, so a VPIN quote-pull rule would cost fills without
removing a loss. **Size is the sharper split**: makers win on fills under
$100 and in the test window lose on the larger ones, which are the informed
sweeps of Results 14–15.

What it means for a strategy: resting quotes earn roughly +0.2 to +0.5
points per share (CLV plus rebate) on the fill mix incumbents get. A new
quoter at the back of the queue gets a different mix — more of the large
sweeps that clear several levels, where makers lose — so the per-share
figure is an upper bound, and the gap between the two is the queue-position
question rank 2 exists to answer with real, minimum-size orders. Two
constraints bound it: on $50 quotes this is cents per fill, and the
Polymarket main CLOB is geoblocked for US accounts (a US account would need
Polymarket US or Kalshi, where the maker fee is not zero — Result 4 found
Kalshi's maker variant no better than taker).

### Result 15, addendum 2 (2026-10-13): the rest of the Polymarket venue

_The user asked for every game book, not only ours. First a survey of
the top 2,000 Polymarket events by 24-hour volume (Gamma, 09:50Z), then
the Result 15 construction on each book large enough to measure: the
last 30 days of resolved markets, up to 150 per sport, train/test 70/30
by start time, `wallet-follow --maker-ticks 1`. Champions League had
no matchday inside the 30-day window (its last resolved matches were
2026-09-08 to 09-10; the next are 10-13 and 10-20/21), so it was run on
60 days instead; soccer is three-way, so each outcome is its own
binary market and its own "game" here. Tapes truncated by 429s: LoL 2
pages, CS2 4, CFB 1, the rest none (retries added the same day)._

**The venue, 2026-10-13** (24-hour volume on moneyline events; spread
and touch size from live books sampled for the next 48 hours):

| book | events | 24 h volume | spread | touch size (contracts) |
|---|---|---|---|---|
| League of Legends (Worlds) | 5 | $6.8M | 1 tick | median 551, max 2,716 |
| Tennis | 127 | $1.5M | 1 tick on 64 of 87 | median 1,374 |
| Champions League | 18 (54 outcomes) | $1.1M | 1 tick on 54 of 54 | median 16,000, max 105,000 |
| Dota 2 | 10 | $533k | 2 ticks | |
| Counter-Strike 2 | 22 | $371k | 2 ticks | median 23 |
| NFL | 25 | $347k | 1 tick | (no game within 48 h) |
| NHL | 16 of 193 | $198k | 1 tick | 8,000–48,000 tonight |
| International cricket | 8 | $131k | 2 ticks | |
| College football | 23 | $80k | 1–2 ticks | median 11,700 |
| UFC | 10 | $80k | 1 tick | median 286 |
| NBA (preseason) | 5 | $38k | 1 tick | |
| EPL | 10 | $31k | 1 tick | |
| MLB (LCS) | 2 | $21k | 1 tick | |
| Table tennis | 769 | $45 | median 17 cents | empty |

**Population maker baseline, one tick under every pre-game taker print,
test games only, intervals clustered by market:**

| book | resolved (test) | deadline | fill rate | CLV per fill | realised return per $ |
|---|---|---|---|---|---|
| College football | 150 (45) | 120 s | 13.7% | **+0.0053 [+0.0020, +0.0084]** | **+0.30 [+0.02, +0.55]** |
| | | 30 min | 37.4% | **+0.0081 [+0.0033, +0.0121]** | +0.21 [−0.10, +0.57] |
| | | to start | 65.2% | **+0.0053 [+0.0013, +0.0091]** | +0.19 [−0.03, +0.44] |
| Champions League (per outcome, 60 d) | 96 (29; 26 with prints) | 120 s | 26.6% | **+0.0065 [+0.0019, +0.0111]** | −0.05 [−0.35, +0.21] |
| | | 30 min | 70.6% | **+0.0119 [+0.0040, +0.0203]** | −0.05 [−0.47, +0.27] |
| | | to start | 92.7% | **+0.0118 [+0.0042, +0.0203]** | −0.05 [−0.48, +0.27] |
| EPL (per outcome) | 69 (21) | 120 s | 22.9% | **+0.0100 [+0.0037, +0.0145]** | +0.05 [−0.41, +0.53] |
| | | 30 min | 53.5% | **+0.0120 [+0.0032, +0.0186]** | −0.01 [−0.48, +0.42] |
| | | to start | 89.8% | **+0.0137 [+0.0017, +0.0237]** | −0.05 [−0.48, +0.41] |
| Dota 2 | 150 (45) | 120 s | 26.5% | **+0.0067 [+0.0019, +0.0121]** | +0.06 [−0.07, +0.23] |
| | | 30 min | 61.3% | **+0.0041 [+0.0004, +0.0076]** | +0.02 [−0.08, +0.16] |
| | | to start | 86.8% | **+0.0040 [+0.0005, +0.0075]** | +0.00 [−0.09, +0.11] |
| League of Legends | 150 (45) | 120 s | 35.1% | +0.0065 [+0.0018, +0.0130] | **−0.09 [−0.17, −0.00]** |
| | | 30 min | 71.3% | +0.0086 [+0.0027, +0.0173] | −0.06 [−0.15, +0.03] |
| | | to start | 92.8% | +0.0049 [+0.0026, +0.0074] | −0.08 [−0.15, +0.00] |
| Counter-Strike 2 | 150 (45) | 120 s | 42.7% | +0.0042 [+0.0023, +0.0064] | **−0.11 [−0.22, −0.00]** |
| | | 30 min | 82.1% | +0.0051 [+0.0031, +0.0073] | −0.08 [−0.19, +0.04] |
| | | to start | 95.0% | +0.0055 [+0.0037, +0.0078] | **−0.10 [−0.20, −0.00]** |
| UFC | 66 (20; 14 with prints) | 120 s | 41.8% | −0.0019 [−0.0168, +0.0143] | −0.20 [−0.35, +0.40] |
| | | 30 min | 60.5% | −0.0098 [−0.0272, +0.0127] | −0.25 [−0.38, +0.06] |
| | | to start | 91.0% | −0.0117 [−0.0283, +0.0097] | −0.23 [−0.36, +0.04] |
| Cricket (per outcome) | 150 (45; 41 with prints) | 120 s | 17.4% | +0.0051 [−0.0129, +0.0219] | −0.17 [−0.39, +0.19] |
| | | 30 min | 46.3% | +0.0009 [−0.0097, +0.0095] | −0.12 [−0.39, +0.28] |
| | | to start | 80.5% | +0.0004 [−0.0065, +0.0079] | −0.14 [−0.46, +0.30] |

**Reading it.** Three groups.

1. *Slow pre-game team books behave like MLB, NHL and NFL.* College
   football carries the half point at every deadline with the realised
   return agreeing (positive, interval above zero at 120 s), and behind
   the best-CLV wallets it doubles to +0.0132 [+0.0109, +0.0158] on 63
   fills — the MLB pattern exactly. Soccer carries a point of CLV per
   fill: EPL +1.0 to +1.4 on 21 outcome markets, Champions League +0.7
   to +1.2 on 26, intervals above zero in both; their realised returns
   are centred near zero on intervals of ±0.3 to ±0.5, which is a
   sample-size statement, not a divergence (compare the esports rows,
   where the return interval sits below zero on the same sample size).
   Behind the best-CLV wallets the Champions League number rises to
   +0.0170 [+0.0048, +0.0306] resting to start. Dota 2 is small-positive
   on both yardsticks.
2. *Fast esports books split the yardsticks.* League of Legends and
   Counter-Strike 2 show the same positive CLV per fill as everything
   else — and negative realised returns, with the 120-second interval
   excluding zero in both. The pre-game close is a poor value proxy
   where a best-of series opens, trades and resolves within hours and
   the informed money arrives in-play: a maker filled at the touch holds
   the wrong side when it does. These are not candidates, whatever the
   CLV column says, and they are the first clean case in this project
   where CLV and PnL disagree on a sample this size.
3. *Nothing.* UFC on 14 test markets: CLV spans zero, returns negative.
   Cricket on 41: both yardsticks span zero at every deadline; many of
   its outcome books tick at 0.001, so a one-tick rest is a different
   object there and the construction is not comparable anyway.

**What it changes.** College football joins MLB, NHL and NFL as a
measured touch book; it is Saturday's slate and the live test can carry
it once a Kalshi start time exists for NCAAF tickers (the harness key
`americanfootball_ncaaf` is the missing piece). Soccer is the promising
unknown: the venue's largest game books outside esports, a point of CLV
per fill on 47 outcome markets across two competitions with the
realised return not yet readable, and the paper sim now rests on every
outcome of every UCL, EPL, La Liga, EFL and AFC CL match inside its
window, so the sample grows daily; it becomes a measured book when the
return interval clears zero or 60 more outcome markets agree with the
CLV. Esports stay paper-only with the divergence
recorded in the arm's allocation comment. Tennis and NBA are quoted for
fill-share evidence with no expectation of CLV. The binding caveat is
unchanged everywhere: every fill here is a queue-priority fill at the
existing bid; tonight's NHL touch sizes of 8,000–48,000 contracts say
how far behind a new $1 order sits.

### Result 15, addendum 3 (2026-10-14): the live venue — Polymarket US, main and Kalshi on the same 16 NHL games

_2026-10-13 16:27Z to 10-14 03:00Z. The question came from the venue
client (PR #79): Polymarket US carries market-maker queues of 10^5
contracts at the NHL touch, so does a $1 order there ever fill, and is
it worse than main (where Result 15 was measured) or Kalshi (the other
US-legal venue)? `sportsbot queue-log` sampled every US moneyline
starting within 12 h, every 30 s. Each pass read the US bbo and book,
main's CLOB book and Kalshi's book for the same game; main is matched
by names and start, Kalshi by names and a close within 12 h of the US
start, since its NHL tickers carry no time. Main's and Kalshi's public
taker tapes were stored as well. That gave 46,898 / 45,395 / 39,173 book
samples and 5,009 / 28,650 tape prints. All 16 NHL games had started by
03:00Z. Only pre-start samples are used. Re-read with
`sportsbot queue-report`._

Each 30-second interval is judged against the touch sampled at its
start, on two fill bounds:

- **Strict**: a print strictly through the touch, so the whole level in
  front was consumed. This is the lower bound.
- **At-or-through**: the paper venue's rule (`core.books.print_crosses`),
  which implies the order was at the front of the queue. This is the
  upper bound, and the rule Result 15 was measured on.

Polymarket US publishes no keyless tape, so its rule reads the last
print per interval from the `/bbo` trade counter. Main and Kalshi are
shown on the exact rule; their coarse (last-print) rule agrees to within
the errors. CLV is the mid at the last pre-start sample minus the fill
price, in probability points, with standard errors clustered by game.

| NHL, 16 games, pre-start | Polymarket US | Polymarket main | Kalshi |
|---|---|---|---|
| market-hours sampled | 110.8 | 110.8 | 108.9 |
| touch queue, median contracts | 127,567 | 79,750 | 81,973 |
| volume per hour | 27,056 | 13,767 | 8,640 |
| queue turnover per hour | **0.21** | 0.17 | 0.11 |
| strict sweeps per market-hour | 0.04 | 0.09 | 0.28 |
| CLV per strict fill | −0.75 ± 0.54 (4) | +0.00 ± 0.14 (10) | +0.42 ± 0.07 (30) |
| at-or-through per market-hour | 33.4 | 11.0 | 44.5 |
| CLV per at-or-through fill | +0.45 ± 0.05 (3,699) | +0.33 ± 0.10 (1,216) | +0.66 ± 0.13 (4,850) |
| maker fee per contract | 0 (rebate ≈ 0.31 at 50c until 10-19) | 0 (rebate) | 0.25 |
| **net CLV, at-or-through** | **+0.45** (+0.76 with the rebate) | +0.33 | +0.41 |

1. **The queue is not a US problem.** Every venue's NHL touch is
   80,000-130,000 contracts deep, so a $1 order joins behind a large
   queue everywhere. Polymarket US trades the most of the three and turns
   its queue over fastest.
2. **The upper bound pays on all three venues**, by +0.3 to +0.7 points
   per fill. That has the same sign and size as Result 15's +0.6 on main,
   now on two more venues. Net of fees the three are within each other's
   errors: US +0.45 (no fee), Kalshi +0.41, main +0.33.
3. **The lower bound is rare everywhere before the start.** It runs at
   0.04-0.28 strict sweeps per market-hour, which is one per 4-25 hours
   of a game's book.
   - On Polymarket US the few sweeps lost (n = 4).
   - On Kalshi they made +0.42 gross and +0.17 net (n = 30, 16 games).

   Kalshi's touch gets swept more often, and on this night its sweeps
   were not adverse.
4. **Real fills lie between the bounds.** Where they land depends on
   queue position, which only live orders measure. That is the
   pre-registered test (`docs/MAKER_TEST.md`).

**Queue-position check (2026-10-14, same data; main and Kalshi only, since
they have full tapes).** The front-of-queue row above credits a fill on
every print at the touch. Here instead each fill must work through the
queue first. A $1 bid (or ask) joins the touch and fills only once tape
prints at or through its price exceed the size that sat in front of it
at the sample where it joined. Cancellations ahead of it are ignored,
which is conservative. Two ways of joining:

| NHL, 16 games | joins | filled | CLV per fill |
|---|---|---|---|
| main: first at each new best price | 29 | 45% | −0.04 ± 0.12 pt |
| main: join the existing queue | 1,234 | 22% | −0.64 ± 0.23 pt |
| Kalshi: first at each new best price | 41 | 68% | +0.07 ± 0.12 pt |
| Kalshi: join the existing queue | 1,214 | 22% | −0.24 ± 0.31 pt |

Once the queue in front is counted, the +0.3 to +0.7 points disappears:
- **Joining behind the queue** fills about one time in five, and those
  fills lose. They come when the price moves through the order.
- **Being first at a new price** fills more often and breaks even. It is
  also rare: NHL books moved to a new best price only 29-41 times across
  16 games' pre-game windows.

This is Result 15's own caveat measured directly ("≈ 0 under strict
fills, positive only at the front of the queue"). At realistic queue
positions there is no NHL maker edge on this night. The $1 live test
stays a measurement and must not be scaled on the paper rule's numbers.
Script: `data/ratings/joinlevel.py` against `data/queue.sqlite`.

**Taker retest with book signals (2026-10-14, same data).** The question
was whether the order-book state the study records gives a taker an edge
that average taker CLV hides. A taker pays the far touch and the venue
fee, and is marked to that venue's closing mid. Six rules were screened
on each venue's own 30-second samples, with a 5-minute cooldown per game
and direction and errors clustered by game:

- trading every 10 minutes (the baseline);
- queue imbalance above 4:1, buying the side about to run out;
- following a new best price;
- fading a new best price;
- following a level pulled without a trade;
- following another venue's mid when it moved at least 1c while this one
  did not.

Every rule loses on every venue, net of fee and spread. On NHL the
baseline loses −1.7 to −2.2 points and the other five −1.0 to −2.6.
Across all sports the best rule is main's queue imbalance at −0.06 ±
0.56, and main is geoblocked for US users.

Gross, before fee and spread, two signals do carry information:

| signal | NHL | all sports |
|---|---|---|
| queue imbalance | +0.6 to +0.8 pt (t 2.2-2.9) | +0.2 to +1.6 |
| another venue's lead | +0.1 to +0.5 | +0.7 to +1.3 (t 2.5-3.4) |

The cost of taking is about 2.2 points at even money on Polymarket US
and Kalshi: half a cent of spread plus a fee of about 1.7c. That is
three times the information the signals carry. This was one night, with
36 rule-venue-sport cells screened, so t-values of 2-3 here are a lead
to watch, not a finding.

The same imbalance signal does not rescue the maker arm either. Here a
$1 order rests only when imbalance is above 4:1 and must trade through
the queue in front of it (NHL):

| resting side | fills | CLV per fill |
|---|---|---|
| side the imbalance favours | 0.5-2% | n/a (9 and 20 fills) |
| side it disfavours | 54-57% | −0.5 to −0.6 pt |

A maker on the favoured side almost never fills, and the other side is
the adverse-selection trade. No taker strategy and no signal-gated maker
strategy clears costs on this data. Scripts: `data/ratings/taker_screen.py`
(net), `taker_gross.py` (gross) and `joinlevel_imb.py`.

**Verdict: Polymarket US stays the first venue for the live test.** It
charges no maker fee, carries start times without `ODDS_API_KEY`, and
turns its queue over fastest. Kalshi is a close second: its CLV per fill
is best on both bounds, but it charges a 0.25-point NHL maker fee and
needs `ODDS_API_KEY` for start times.

Limits of this read:
- **One night, 16 games.** The at-or-through counts are not independent
  fills: the same resting touch counts again in every interval it trades.
- **The US rule is coarser** than the other two venues' rules.
- **Other sports are not read:**
  - MLB had 1 game, college football 2, and NBA 5 preseason games.
  - Tennis had 23 matches start. At-or-through CLV was US −0.19 ± 0.17
    (82 fills), main +0.38 ± 0.07 (114) and Kalshi −0.19 ± 0.44 (110).
    Tennis is a main-book product: the US touch queue (5,800) is 3.6
    times main's.

### Result 15, addendum 4 (2026-10-27): soccer re-measured on longer windows

This re-measurement was scheduled after UCL matchday 3 and two more EPL
weekends had resolved. It used the same construction as addendum 2:
- up to 150 resolved games per sport, split train/test 70/30 by start time;
- `wallet-follow --maker-ticks 1`;
- test games only, with intervals clustered by market.

The windows were 60 days for EPL and 90 days for UCL, so the test set
(the newest 30%) is mostly games since Oct 13. The old and new windows
overlap, so the two runs are not independent samples. Neither run was
rate-limited.

Population maker baseline, one tick under every pre-game print:

| book | run | resolved (test) | deadline | fill rate | CLV per fill | realised return per $ |
|---|---|---|---|---|---|---|
| EPL | Oct 13, 30 d | 69 (21) | 120 s | 22.9% | +0.0100 [+0.0037, +0.0145] | +0.05 [−0.41, +0.53] |
| | | | 30 min | 53.5% | +0.0120 [+0.0032, +0.0186] | −0.01 |
| | | | to start | 89.8% | +0.0137 [+0.0017, +0.0237] | −0.05 |
| EPL | **Oct 27, 60 d** | 150 (45) | 120 s | 27.2% | **+0.0082 [+0.0063, +0.0104]** | −0.11 [−0.29, +0.10] |
| | | | 30 min | 58.8% | **+0.0102 [+0.0070, +0.0132]** | −0.05 [−0.27, +0.23] |
| | | | to start | 91.4% | **+0.0110 [+0.0063, +0.0154]** | −0.02 [−0.26, +0.28] |
| UCL | Oct 13, 60 d | 96 (29) | 120 s | 26.6% | +0.0065 [+0.0019, +0.0111] | −0.05 [−0.35, +0.21] |
| | | | 30 min | 70.6% | +0.0119 [+0.0040, +0.0203] | −0.05 |
| | | | to start | 92.7% | +0.0118 [+0.0042, +0.0203] | −0.05 |
| UCL | **Oct 27, 90 d** | 150 (45) | 120 s | 26.0% | **+0.0058 [+0.0043, +0.0078]** | −0.03 [−0.26, +0.31] |
| | | | 30 min | 62.9% | **+0.0052 [+0.0019, +0.0087]** | −0.05 [−0.27, +0.23] |
| | | | to start | 89.8% | **+0.0051 [+0.0008, +0.0097]** | −0.02 [−0.25, +0.24] |

The direction holds and every CLV interval is still above zero. EPL is
about a point per fill, and its intervals have tightened on twice the
test games. UCL's 30-minute and to-start CLV has roughly halved (+1.2 to
+0.5 points); the 120-second deadline is unchanged.

Realised returns are centred near zero or slightly below, on intervals
of ±0.25. That is the same sample-size statement as before, not a
divergence.

Behind the best-CLV wallets:
- **EPL** reads +0.0073 to +0.0123 per fill.
- **UCL** reads +0.0106 to +0.0122. The Oct 13 to-start figure was
  +0.0170 [+0.0048, +0.0306].

**What it changes: nothing about funding.** These are front-of-queue
fills, an upper bound. Addendum 3 counted the real queue on NHL and the
edge went. The paper sim already quotes soccer as `signal: touch` with
no budget beyond its learning share, and only the live minimum-size test
measures real queue position.

## Live paper record so far (for the record, not for inference)

After the sizing fixes of 2026-09-27 the $100 sim has settled 9 bets on two
MLB games: realized +$0.63, **mean CLV −0.0017**. n = 9 says nothing about
edge in either direction; it is logged here so the running tally has a
starting point, and because a CLV of zero on the first nine is exactly what
Results 1–3 predict.

## Why a few hundred bets can never settle this

Per-bet return standard deviation on ~50c binaries is about 1.0. That fixes
how much data any PnL claim needs:

| edge to detect | bets needed (t = 2) |
|---|---|
| 5% ROI | 1,600 |
| 2% ROI | 10,000 (~4 MLB seasons) |
| 1% ROI | 40,000 (~16 seasons) |

So **any ROI claim from a few hundred sports bets is noise**, including the
encouraging-looking ones above. This is not a reason to gather more PnL; it
is a reason to stop using PnL as the decision metric.

Closing-line value is the metric that fits the data we can actually get. Its
per-observation standard deviation is 0.0222 at a 6h lead against ~1.0 for
returns, so:

| CLV to detect | observations needed (t = 2) |
|---|---|
| +0.005 (half a point) | 79 |
| +0.002 | 493 |

We have 873. CLV is measurable here, and it says there is no edge — which is
exactly why the go-live gate in `deploy/DEPLOYMENT.md` is CLV-based rather
than PnL-based. That choice is now backed by a power calculation rather than
a principle.

## What this rules in and out

- **Out: taker betting MLB moneylines on this model.** Three independent
  measurements agree, and the strongest of them (beta = 0.065) says the
  signal is absent rather than small.
- **Out: threshold tuning.** The edge bar is not what is stopping it.
- **Out: trading the weather forecast.** Beta 0.036 (t 0.43) against the
  price; the market already contains it. It remains the substrate's
  conventional baseline, which it beats climatology for.
- **Out: favorite–longshot bias.** Tennis is calibrated within three points
  in every bucket on 3,122 observations; MLB's one attractive bucket is
  n = 83 at t 1.2.
- **Out: maker capture of the drift, on the evidence available.** Every
  variant's confidence interval spans zero, and the one-tick spread means
  there is nowhere to rest except the back of the touch queue, where fills
  arrive mainly when the price is moving against you.
- **Not answerable by simulation:** whether a real resting order fills better
  than the strict model assumes. Queue position is the one thing candles
  cannot show. If anything here deserves capital, it is a minimum-size live
  maker order purely to record fill behaviour — a data-collection exercise
  with a known cost, not a strategy.

The go-live gate stands: the paper book has produced no settled bets, so
none of the four criteria is met, and this backtest is a reason to expect
that to continue rather than a reason to relax them.

## Result 20 (Polymarket, 15 central banks): the Fed rule does not generalise as written; the G10 subset holds, post hoc

_2026-10-12. `polymarket-edge/src/cb_study.py` (`python -m src.cb_study`;
`--cached` re-scores the saved rows offline); rows in
`docs/CB_STUDY_ROWS_2026-10-12.csv`._

**Question.** The Fed rule (buy the decision bucket at ≥ 0.90 within 7 days,
hold) rests on 18 meetings with no loss, which bounds the surprise rate only
at ~16% against a ~2.4% breakeven. Every central bank whose decision is
priced by a deep rates market is the same class of event. Does the rule hold
across them, and does pooling tighten the bound?

**Method.** Every resolved per-meeting decision event on Polymarket for 15
banks (Dec 2024 – Sep 2026), found by search and tag listing: one event per
meeting (an "August" and a "September" listing of one Bank of Israel meeting
merged), buckets with exactly one YES. Anchor = 00:00 UTC of the
announcement date. Every bank here announces after 00:30 UTC. Polymarket usually
dates these events on the announcement day, but some are dated the next morning
(ECB Oct 2026, RBA Nov 2026), so the 24 h snapshot can fall after the decision.
Re-scored without the 24 h and 48 h snapshots, the G10 rows are identical (57
fires, 0 losses, +2.3%) and the pooled table only loses one loss (Colombia,
Jul), so no win here comes from a late anchor. Favourite = the highest bucket's last trade at 168,
120, 72, 48 and 24 h before the anchor. The first horizon at ≥ 0.90 is the
entry, which is what the recorder would store. Cost is price + 1c + the
market's own taker fee. Every print used is under 24 h old, and the table is
unchanged when stale prints are excluded.

| group | meetings | first fires ≥ 0.90 | losses | mean return | se | avg price | loss rate ≤ (rule of three) |
|---|---|---|---|---|---|---|---|
| Fed | 13 | 11 | 0 | +2.99% | 0.96% | 0.962 | 27% |
| ECB, BoE, BoJ, BoC, RBA, RBNZ | 50 | 46 | 0 | +2.15% | 0.39% | 0.969 | 6.5% |
| BoK, Brazil, Mexico, Colombia, Russia, Israel, PBoC | 40 | 30 | **3** | −6.41% | 5.83% | 0.948 | — |
| **all 15** | **103** | **87** | **3** | **−0.69%** | 2.05% | 0.961 | — |
| entries at 0.90–0.95 | | 26 | 3 | −5.15% | 6.86% | 0.921 | — |
| entries at ≥ 0.95 | | 61 | 0 | +1.21% | 0.17% | 0.978 | 4.9% |

The three losses are real decisions, not data errors:

- **Colombia, Apr 2026.** "Increase" was at 0.91 five days out; the bank held.
- **Colombia, Jul 2026.** "Increase" was at 0.94 two days out; the bank held.
- **Israel, Aug 2026.** "Hold" was at 0.90 a week out; the bank cut 25 bp.

The G10 fires all came 72–168 h before the announcement date, 51 of them at
168 h, so a mis-dated event cannot explain the G10 result.

**Verdict.**

1. **As written, the rule is not a central-bank rule.** Applied to every
   bank Polymarket lists, it loses money: 3 losses in 87 fires is a 3.4%
   loss rate against a ~2.4% breakeven, and the mean is −0.7%. The Fed's
   18/18 is not evidence about central banks in general.
2. **The G10 subset is where the property CLAUDE.md names holds.** That
   property is a deep, liquid OIS/futures market pricing the identical
   decision. Fed + ECB/BoE/BoJ/BoC/RBA/RBNZ give 57 fires with 0 losses at
   +2.3% (se 0.4%), which tightens the loss-rate bound from 16% to 5.3%.
   That is still about twice the breakeven.
3. **The split was drawn after the losses were seen.** The rationale (where
   the reference market is deep) is a priori, but the cut is not
   pre-registered. The ≥ 0.95 cut is the same kind of finding. Neither is a
   result until the forward record confirms it out of sample.
4. **Getting the bound under breakeven takes a forward record.** About 130
   G10 fires with no loss are needed. At ~50 fires a year (7 banks, ~8
   meetings each, ~90% fire), that is about 2.5 years of recording.
5. **The 0.80–0.90 band remains untested and is not a rule.** The ten
   G10 rows in it all won (Fed 4, the others 6), but 3 of the 13 non-G10
   rows lost.

**What changes.** Nothing trades. CLAUDE.md's Fed bullet gains the
G10/non-G10 finding. On the operator's go-ahead (2026-10-13) the recorder
now covers the six other G10 banks: `arb-scanner/src/cb_watch.py`, every
arb-scanner cycle and `python -m src.cb_watch --report`. Kalshi lists all
six (`KXCBDECISION{EU,ENGLAND,JAPAN,CANADA,AUSTRALIA,NZ}`), so the Fed
gates apply unchanged: ask >= 0.90, within 7 days of the earliest close,
other venue's mid >= 0.85. A bucket with no Kalshi market at all is
recorded as `single_venue`, with a 1.5-day lead floor because of the late
`endDate`, and scored separately. A bank whose Kalshi read fails is skipped
for that cycle rather than treated as single-venue. This builds the
out-of-sample record about seven times faster than the Fed alone.

## Result 21 (2026-10-14): wallets, big moves and the crypto reference: five more non-members, one lead to test forward

The user asked for a sweep of everything not yet measured: variations,
opposites and combinations, wallets worth copying in any category, and
the crypto and stock side. Each test below was specified before its run.
All are public reads and none places an order.

### 21a. Leaderboard wallets in every category: no copyable skill (`sportsbot wallet-scan`)

The pool was the public leaderboard's top wallets by P&L in all ten
categories, all time and this month: 47 wallets, 36 usable. Overall,
politics, sports, crypto, economics, finance, culture, weather, tech and
mentions were all covered. Each wallet's latest 3,000 rows were split in
time:

- the older half ranks the wallets;
- the newer half is graded by its 24 h mark-out;
- a copier enters 10 minutes later at the then-current price plus a
  half-spread and the taker fee, and holds to settlement.

| measure | value |
|---|---|
| rank correlation, older vs newer mark-out | **+0.12** |
| top quarter by older mark-out (9 wallets), newer-half copy | **+0.0 ± 7.1 pt** per share (2,454 copies) |
| top quarter, newer-half mark-out | +2.3 pt |
| the rest (27 wallets), newer-half copy | +15.7 ± 4.8 pt |

The rest's copy result is a few concentrated election and event
outcomes (Theo4 +51, Fredi9999 +44), not a measured skill. Mark-outs are
±1-2 points almost everywhere and barely persist.

The one category lead, weather wallets with positive copies, dissolved
on inspection. gopfan2's latest 2,642 trades include one weather market;
its copy P&L came from political markets. ColdMath's mark-out was
−0.0.

The largest sports wallets (swisstony: $18M on $1.85B of volume, 30%
two-sided) are makers. Leaderboard P&L is a survivorship list, as
Results 14 and 18 found for MLB.

### 21b. Brand-new wallets buying long shots in size lose; the fade is a lead (`sportsbot fresh-wallets`)

Pre-registered in `sportsbot/backtest/fresh_wallet.py` before the first
run:

- **Universe:** 1,371 resolved non-sports, non-crypto markets with
  volume ≥ $50k, scheduled end in the last 120 days.
- **Trades:** taker buys ≥ $1,000 at ≤ 0.35, the first per (wallet,
  market, outcome).
- **Signal:** the wallet's first-ever activity ≤ 14 days before the
  trade.

| | n / markets | surplus (outcome − price) | copy +10 min | copy +1 h |
|---|---|---|---|---|
| fresh wallets | 659 / 176 | **−9.7 ± 2.7 pt** (t −3.6) | −10.2 ± 2.7 (t −3.8) | −10.7 ± 2.6 (t −4.1) |
| established wallets | 2,365 / 361 | −5.1 ± 2.5 (t −2.0) | −5.8 ± 2.7 (copied on a 1,500 sample) | −5.7 ± 2.7 |

The pre-registered bar (copy > 0) fails decisively. New wallets with
real money on long shots are not, on average, informed. They lose
almost twice what other large long-shot buyers lose.

The inversion, buying the other side 10 minutes later, would have made
roughly +8 points per share after a half-spread and fee. That is a
post-hoc inversion on 176 clustered markets. It also buys the favourite
in news and politics markets, where this repo's resolved-market study
found favourites overpriced at fixed horizons. It is therefore a lead
for a pre-registered forward test, not a trade.

**21b holdout (2026-10-14, the same rule on an earlier window).** The
rule was run unchanged on markets whose scheduled end fell 121-300 days
ago: 2,325 markets, a window the discovery never saw. The bar, written
before the run, was a fade P&L at +10 min > 0 with t ≥ 2 clustered by
market.

| fade +10 min | fades / markets | P&L per share | top-5 markets' share | without the top 5 | mean per market |
|---|---|---|---|---|---|
| discovery (rerun) | 648 / 169 | +7.2 ± 3.0 (t 2.4) | 22% | +7.05 | +3.73 |
| **holdout** | 867 / 183 | **+4.6 ± 3.0 (t 1.5)** | **96%** | **+0.26** | **−2.43** |
| established wallets, holdout | 1,477 / 309 | +0.3 ± 3.5 | — | — | — |

The holdout fails the bar. Its positive mean is five markets: without
them it is +0.26 per share, and the per-market average is negative
(139 of 183 markets win, a few lose big). This is the profile of
selling long shots: short volatility, like the Fed rule, but without a
reference market behind it.

The discovery effect was that window's. The forward test stays on the
server as a data-only record (it costs nothing), but it is expected to
fail, and nothing is built on it.

**21b forward record (2026-11-03): killed by its own rule.** The
server's `sportsbot-freshwatch` record (from telemetry, exported
2026-11-03T17:01Z) reached its pre-set sample:

- **Volume:** 626 signals in 157 markets, of which 382 fades are graded,
  across 90 markets.
- **Bar:** ≥ 200 fades across ≥ 60 markets. Kill if the mean is ≤ 0 at
  that size; pass only with mean > 0 and t ≥ 2, clustered by market.
- **Result:** the fade at +10 min returned **−23.0 ± 11.2 points per
  share (t −2.05)**. The report's verdict is `killed`.

The record has a gap. Polymarket retired Data API v1 on 2026-11-02, and
the recorder read no trades from then until PR #125 reached the server
(2026-11-03 14:17Z). The gap is not backfilled. It removes signals; it
cannot have produced the losses already graded.

Forward, as in the holdout, fading brand-new wallets' long-shot buys
loses. No further reads are needed: the result is recorded in
`docs/research_ledger.json` as a FAIL, and the service can be stopped.

### 21c. Big pre-game moves, followed or faded: both lose the costs (`data/ratings/move_study.py`)

This was the "fade large open-to-close moves" item from the 2026-09
research ranking, never built until now. Both directions were tested.

- **Move:** the price at T−60 min minus the price at T−12 to T−24 h.
- **Entry:** the far side at T−60 min, plus a half-spread and the 0.05
  taker fee.
- **Grading:** against the close and against settlement.

| sport | moves ≥ 3c | follow, CLV | fade, CLV | settlement |
|---|---|---|---|---|
| MLB | 102 | −1.89 ± 0.09 | −1.52 ± 0.10 | spans zero |
| Tennis | 328 | −1.80 ± 0.20 | −1.39 ± 0.20 | spans zero |
| College football | 15 | −1.70 | −1.58 | spans zero |

NHL and NFL had 3-6 such moves each. Fading is 0.3-0.4 points less bad
than following: a trace of reversal, a fifth of the cost.

### 21d. Kalshi's hourly BTC ladder against spot: the book already has it (`kalshi-engine/src/crypto_hourly_study.py`)

KXBTCD settles on the 60-second average of CF Benchmarks' BRTI before
each hour. Coinbase and Kraken spot are among its inputs: the "deep
market, identical event" property the Fed rule has.

Construction:

- **Data:** 14 days, 328 settled events.
- **Strikes:** chosen from spot at T−60, never by volume or result.
- **Book:** Kalshi per-minute candles, stamped by candle end.
- **Spot:** Coinbase 1-minute closes, re-keyed from open to close time.
- **Model:** a driftless lognormal for the final-minute average, sigma
  from the previous hour.

| minutes out | rows | Brier model | Brier book | diff ± se | taker, margin 0 |
|---|---|---|---|---|---|
| 30 | 1,943 | 0.1300 | 0.1281 | +0.0018 ± 0.0010 | −0.09 ± 0.80 pt |
| 15 | 1,303 | 0.1185 | 0.1154 | +0.0030 ± 0.0012 | −1.87 ± 0.82 |
| 10 | 992 | 0.1224 | 0.1175 | +0.0049 ± 0.0014 | −2.57 ± 0.93 |
| 5 | 633 | 0.1219 | 0.1161 | +0.0058 ± 0.0020 | −2.63 ± 0.99 |
| 2 | 318 | 0.1247 | 0.1129 | +0.0118 ± 0.0038 | −2.01 ± 1.34 |

The residual regression's beta is −0.31 to +0.12 with a se of ~0.21 at
every horizon. The book beats the spot model at every decision time, and
the model carries nothing the price lacks. This agrees independently
with the crypto desk's addendum 26 (polymarket-arbitrage, a different
model). It is the sixth measured non-member of the reference-price
class.

ETH (KXETHD, the same 14 days, 328 events) gives the same answer. The
book's Brier is better at every horizon by +0.0011 to +0.0083. The
residual beta runs −0.21 to +0.32 with a se of ~0.2. The taker rule
loses 1.3-3.0 points from 15 minutes in; its one positive, at 30
minutes, is +0.12 ± 0.83.

A forward recorder (`crypto_hourly_recorder.py`) logs the final 20
minutes of each hour every 5 s with live Kraken and Coinbase prices, so
the stale 1-minute spot cannot be the excuse. Its first two hours
(12:00 and 13:00Z, 16 markets) are too few to read. With the book ahead
from 30 minutes out on both coins, it is kept as a tool, not run
continuously.

### 21e. The stock desk's Form 4 study (polymarket-arbitrage `insider-purchases`)

This was built in the crypto/stock desk's own registry, pre-registered
before collection (polymarket-arbitrage PR #3). It covers officer and
director open-market purchases ≥ $25k, 28,706 priced events from 2016
to 2026. The result is inconclusive:

- **Against the same name a quarter later:** +1.21% per trade-month,
  with a PSR of 0.91 against the 0.95 bar.
- **Against SPY:** the window after the filing earns +0.00%. The names
  fall about 3% into the buy, then pause.

So there is no return above the market. This is the stock market's
"public wallets" answer.

### What this leaves

- **The touch-maker's fill-share test:** a measurement of real queue
  position (addendum 3).
- **The Fed and G10 recorders:** forward records.
- **The fresh-wallet fade:** no longer a lead. It failed its holdout
  (21b), and its server record continues only as free evidence.

Everything else measured on 2026-10-13/14 loses to its own costs.

## Result 22 (2026-10-15): Kalshi's hourly S&P 500 and Nasdaq-100 ladders against the index — the seventh non-member

KXINXU and KXNASDAQ100U list a ladder of "index ≥ K at H:00" binaries
for every hour from 11:00 to 16:00 ET. They settle on the index value
at that hour (the official close at 16:00). The index is priced by the
deepest markets there are — futures, options, ETFs — against a thin
Kalshi crowd. On paper that is the Fed rule's property. Crypto had
already failed the same test (21d), and it had never been measured for
indices.

The study (`kalshi-engine/src/index_hourly_study.py`) was
pre-registered and committed before the first fetch. The bar and the
model were not changed afterwards; the fetch was fixed three times, all
before any analysis:

- it reads Kalshi's archive (`/historical/markets`) so the universe
  reaches each series' start, as registered;
- it is resumable;
- it reads an event's archived rungs in parallel.

Construction:

- **Data:** every settled event on both series: 5,597 events, 2,806
  S&P and 2,791 Nasdaq-100. Two events failed to fetch.
- **Index:** Yahoo 60-minute bars, re-keyed from open to close.
  Sessions open on the half hour, so a bar closes 30 minutes before
  each settlement. The zero-length closing-print bar is dropped.
- **Strikes:** the 8 nearest the index at the decision time, within
  0.6%, never chosen by volume or result.
- **Book:** Kalshi 1-minute candles, the latest one that ended by the
  decision time.
- **Model:** driftless lognormal for a point settlement. Sigma comes
  from the previous 35 hourly bars' intraday returns, with no fitted
  parameter.
- **The bar (primary, 30 minutes out, both series pooled):** the model
  must beat the book's Brier with t ≤ −2, AND the taker rule at margin
  0.02 must net > 0 with t ≥ 2 on ≥ 100 trades in ≥ 40 events.

| arm | rows / events | Brier model | Brier book | diff ± se | beta ± se | taker, margin 0.02 |
|---|---|---|---|---|---|---|
| **30 min, primary** | 33,285 / 5,540 | 0.1799 | **0.1756** | **+0.0042 ± 0.0005** | +0.14 ± 0.04 | **−3.64 ± 0.45 pt** (12,466) |
| first half | 16,595 / 3,056 | 0.1760 | 0.1705 | +0.0055 ± 0.0007 | +0.01 ± 0.06 | −3.72 ± 0.66 |
| second half | 16,690 / 2,484 | 0.1837 | 0.1807 | +0.0030 ± 0.0007 | +0.26 ± 0.06 | −3.58 ± 0.60 |
| S&P only | 15,133 / 2,558 | 0.1517 | 0.1480 | +0.0037 ± 0.0006 | +0.17 ± 0.05 | −3.23 ± 0.51 |
| Nasdaq-100 only | 17,330 / 2,526 | 0.2056 | 0.2009 | +0.0047 ± 0.0008 | +0.12 ± 0.06 | −4.13 ± 0.76 |
| 90 min (context) | 7,806 / 2,000 | 0.1918 | 0.1947 | −0.0029 ± 0.0018 | +0.62 ± 0.07 | −1.12 ± 1.22 |
| VIX model, 30 min (context) | 32,484 / 5,096 | 0.1928 | 0.1762 | +0.0166 ± 0.0007 | −0.03 ± 0.02 | −4.14 ± 0.32 |

**Not a member.** Thirty minutes out, the book's Brier beats the index
model by t ≈ 8. Taking the model's side loses 3.6 points per contract
(t ≈ −8). The result is the same in both halves of the sample and on
both indices.

The regression beta is positive (+0.14), so the model carries a sliver
the mid lacks. It is a fraction of the ~1.7-point taker fee and the
spread: a maker-side question at most, not a trade.

At 90 minutes the model's Brier is a little better (t −1.6) and the
beta larger. The taker still loses 1.1 ± 1.2 points. This arm was
context only and cannot pass. A forward look at it would need its own
registration.

The VIX-scaled model is far worse. VIX overstates the intraday variance
left in the session.

That makes seven measured non-members:

1. NWS forecasts on weather;
2. sportsbook consensus on soccer;
3. Polymarket against Kalshi;
4. the CPI nowcast;
5. Deribit on Polymarket crypto digitals;
6. Kalshi crypto hourlies against spot;
7. these index hourlies against the index.

The Fed reference is still the only member. A deep reference is not
enough on its own. The reading here is that these books are quoted by
people watching the same index tick by tick: a thin crowd is not a slow
one.

Rerun: `cd kalshi-engine && PYTHONPATH=. python -m src.index_hourly_study`
(resumable; about two hours of public reads on a fresh cache), then
`--analyse`.
## Result 23 (Polymarket MLB in-play): the venue moves before the official feed; a feed-driven taker earns nothing

_2026-10-13. `sportsbot/backtest/score_latency.py` (`sportsbot score-latency
--days 45 --max-games 200 --out ...`); rows in
`docs/SCORE_LATENCY_ROWS_2026-10-13.csv`. Candidate queue item 4._

**Question.** Does Polymarket's in-play MLB price react to a run before
MLB's official feed records it? If the feed comes first, a bot reading it
could lift stale asks. If the venue comes first, in-play is a maker game
at best.

**Method.** The 200 highest-volume resolved Polymarket MLB moneylines of
the last 45 days (regular-season close and the 2026 postseason, $0.47M to
$2.9M volume each), matched to MLB gamePks on both team names and the
nearest first pitch. Every run-scoring play from the GUMBO feed:
- `t_pitch` is the start of the play's last pitch.
- `t_feed` is the play's `endTime`. The archive's `feed/live/timestamps`
  first carries the new score at exactly this stamp. I checked this on three
  plays of the 2026-10-07 LAD@ATL game. It is the earliest any feed
  consumer could know. Real delivery (CDN, polling) is later, so this choice
  favours the feed.

Prices come from the public taker tape, in the scoring team's frame:
- pre-price is the median of the last 5 prints in the 3 minutes before the
  pitch;
- post-price is the median of the prints 1–4 minutes after `t_feed`;
- a play counts if it moved the price at least 4c toward the scorer.

The venue's reaction is the first print after the pitch that covers half
the move. The taker residual at lag L is the post-price minus the first
scoring-side print (a lifted ask) L seconds after `t_feed`, minus the
0.05·p·(1−p) fee.

The tape's timestamps are settlement times, a few seconds after the
match, so venue times are late if anything.

**Result.** 873 scoring plays in 198 games; the median move is 12c.

| | plays | feed stamp after pitch | half-move after pitch | half-move vs feed | venue first |
|---|---|---|---|---|---|
| all | 873 | 14 s | 6 s | −8 s | 81% (67% by ≥ 5 s) |
| home runs | 308 | 26 s | 5 s | −21 s | 97% |
| other scoring plays | 565 | 12 s | 7 s | −5 s | 73% |
| postseason only | 85 | 12 s | 6 s | −7 s | 88% |

Left for a taker reading the feed, per $1 of price, net of fee, with a
95% CI clustered by game:

| lag after the feed stamp | all plays | jump ≥ 10c (selected on the outcome) |
|---|---|---|
| 0 s | −0.16c [−0.53, +0.20] | +0.65c [+0.15, +1.15] |
| 5 s | −0.34c [−0.68, +0.01] | +0.37c [−0.09, +0.85] |
| 30 s | −0.36c [−0.67, −0.03] | — |

The postseason alone is worse for the taker: −1.6c at 0 s, with the CI
excluding zero.

**Reading.**
1. **The venue moves first.** Half the move is in the tape a median 6 s
   after the pitch, before the play is even stamped in the official record.
   Home runs are stamped last (26 s, after the trot), and the venue
   precedes the stamp on 97% of them. Someone watching the game (the TV
   feed, or being in the stadium) is the price-setter.
2. **Nothing is left for a feed reader.** At zero latency the
   all-plays residual is zero within ±0.5c, and it is negative by 5–30 s.
   The only positive cell is the ≥ 10c subset at 0 s. That subset is
   selected on the post-price it is measured against, which biases it
   upward, and it already needs a delivery delay no real feed achieves.
   By 5 s it is gone.
3. **Item 4 closes for MLB.** In-play is a maker game at best: a resting
   quote is what gets picked off by the faster watcher. No in-play taker
   code should be written. NBA is unmeasured, but the same mechanism
   (TV-speed viewers ahead of the stat feed) applies; measure it with the
   same script pattern before assuming otherwise.

**What changes.** Nothing trades. The candidate queue's item 4 is closed.
CLAUDE.md records the finding.

## Result 24 (Kalshi MLB): the touch edge is there on the US-legal venue too, and the same queue caveat decides it

_2026-10-13. `sportsbot/backtest/kalshi_touch.py` (`sportsbot kalshi-touch`).
Result 15's construction on Kalshi's public tape, which the live maker
test can actually use (Polymarket US publishes no keyless tape)._

**Method.** This uses the 400 most recent settled `KXMLBGAME` games
(2026-09 to the 2026-10-12 postseason). 398 matched MLB's schedule and
396 had a tape, with a median of about 11,600 prints per game.
- A maker rests a bid one tick under each pre-start taker print, on the
  taker's side. 80,000 of these prints were sampled.
- **Front of queue** (the paper venue's rule): a later print at or through
  the rest fills it.
- **Strict**: only a print strictly through the rest fills it, so the
  level was swept and queue position cannot matter.
- CLV is the side's close (the last pre-start print, refused at the rail)
  minus the rest price. It is shown gross and net of
  `kalshi_maker_fee_per_share`, the repo's deliberately non-zero default.
- 95% intervals are clustered by game.

**A leak found on the way.** The first run used the event ticker's time
as first pitch and showed +3 to +4.5c per fill. One game carried +0.23
per fill. The 2026-10-12 LAD@MIL ticker says 20:00 ET, but the game
started at 21:00 UTC, so in-play prints were scored as the close. 7 of
398 tickers ran 0.6–3.5 h late against MLB's scheduled first pitch
(rescheduled doubleheader games and postseason times). The study now
anchors on the earlier of the two. The live bot had the same exposure:
the risk layer's pre-start cutoff and the touch arm's quoting window used
the ticker. `bot/start_check.py` now pulls every baseball start to the
earlier of the venue's time and MLB's schedule, and never later.

**Result** (396 games):

| deadline | fill rule | fill rate | CLV per fill, net of maker fee |
|---|---|---|---|
| 120 s | front of queue | 37.0% | **+0.80c [+0.70, +0.92]** |
| 120 s | strict | 0.7% | +0.14c [−0.18, +0.47] |
| 30 min | front of queue | 82.7% | **+0.91c [+0.77, +1.07]** |
| 30 min | strict | 5.5% | +0.00c [−0.22, +0.23] |
| to start | front of queue | 96.1% | **+0.93c [+0.80, +1.09]** |
| to start | strict | 23.5% | −0.17c [−0.34, +0.01] |

The gross figures are about 0.13c higher.

**Reading.**
1. **Kalshi pays the touch at least as well as Polymarket's main CLOB.**
   At the front of the queue a resting order earns about +0.9c per fill
   after the maker fee, against Result 15's +0.6c gross on Polymarket.
   Kalshi's 1c MLB spread is the spread a maker collects.
2. **The bracket is the same.** On fills that only a swept level
   guarantees, the edge is zero within ±0.3c, and strict fills come only
   once the price has moved through (adverse selection). The truth lies
   between the two rows. Where it lies depends on the share of the touch
   queue a new $1 order gets, which no tape can show.
3. **The live test is worth running on Kalshi as well as Polymarket US.**
   Kalshi has a public tape, so the fill-share denominator (`tape_through`)
   works there today. Polymarket US needs a websocket tape collector
   first. A 1c-spread book pays a maker about 1c gross, and the fee takes
   about 0.13c of it.

**Read with Result 15 addendum 3's queue check.** On 16 NHL games, once
the size already queued in front of a new $1 order is counted, the same
+0.3 to +0.7 points disappears on main and on Kalshi. Joining an existing
queue fills about one time in five, and those fills lose. Being first at a
new best price breaks even. The table above shows only the two bounds and
does not count the queue in front. Kalshi's historical tape carries no
book, so the queue-counted version of this MLB number cannot be rebuilt
from it. Treat the +0.9c as the upper bound it is. The live $1 test
remains the measurement and must not be scaled on it.

**What changes.** No order logic changes. `docs/MAKER_TEST.md` cites the
Kalshi number with that caveat, and `bot/start_check.py` (above) is the
one live-path fix.

## Result 25 (Polymarket NFL in-play): the price moves while the play is still running; a feed-driven taker loses

_2026-10-19. `sportsbot/backtest/nfl_latency.py` (`sportsbot nfl-latency`).
The NFL counterpart of Result 23._

**Method.** Every resolved Polymarket NFL moneyline of the last 45 days
was used: 89 games, $1–7M volume each. Each was matched to its ESPN event
on both nicknames and the nearest kickoff, and all 89 matched.

Scoring plays come from the cumulative score on each play of ESPN's
drive play-by-play: 795 plays, with touchdowns and extra points counted
separately.
- ESPN stamps each play with a `wallclock`. On the DAL@GB game of
  2026-10-19 the stamps run a median ~40 s apart, and the price reacts
  6–12 s after the stamp of a 9-yard touchdown pass. The stamp is
  therefore the **snap**, not the moment the score is known or
  published.
- Prices follow Result 23's rule: the median of the 3 minutes of prints
  before the snap, against 1–4 minutes after.
- A play counts if it moved the price at least 4c toward the scorer.
- The residual is read at snap + L: the first scoring-side print after it,
  minus NFL's 0.03 taker fee, against the post-price.

**Result.** 254 scoring plays in 82 games moved the price at least 4c:
221 touchdowns, 29 field goals and 4 defensive scores. The median move
was 7c.

| | snap + 5 s | + 10 s | + 15 s | + 20 s | + 30 s | + 60 s |
|---|---|---|---|---|---|---|
| half the move already printed | 2% | 50% | 82% | 90% | 94% | 96% |
| left for a taker, per $1 (95% CI, clustered by game) | | +2.53c [+1.85, +3.29] | | −0.32c [−0.66, −0.00] | −0.57c [−0.96, −0.19] | −0.85c [−1.23, −0.47] |

**Reading.**
1. **The book prices a touchdown while the ball is still live or just
   dead.** The median is 10 s after the snap, about the length of the play
   itself. This is the MLB picture (Result 23) on the higher-volume
   sport.
2. **Only sub-10-second information is paid.** The +2.5c at snap + 10 s
   is available only to someone who knows the result within seconds of
   the whistle: a seat in the stadium, or a near-zero-delay broadcast.
   Broadcast and streaming delays run several seconds to tens of seconds,
   and ESPN's play-by-play is later still.
3. **By snap + 20 s the remainder is negative and falling.** That is the
   earliest any feed reader could act, and the cost is net of the fee. The
   +10 s cell is also selected on the post-price it is measured against,
   which biases it upward.
4. **Candidate-queue item 4 is closed for the NFL too.** Write no in-play
   taker code for MLB or the NFL; NBA remains unmeasured. A maker resting
   through a drive is what the faster watcher picks off.

**What changes.** Nothing trades. CLAUDE.md and the plan record it.

## Result 26 (2026-10-20): the US sportsbook close against Polymarket on NFL, NBA, NHL and MLB — not a member, the nearest miss yet

CLAUDE.md left this open: the sportsbook consensus was measured on soccer
and found nothing, but "US sports are unmeasured". ESPN's keyless core API
carries DraftKings' (or ESPN BET's) opening and closing moneyline for every
finished US game. That is enough to answer the question without an
odds-API key.

The study (`sportsbot/backtest/espn_line_study.py`, `sportsbot
espn-lines`) was pre-registered and committed before the first fetch.
One plumbing fix went in before any analysis: MLB outcomes are full team
names and Utah's NHL team is "utah", so teams now match on any of ESPN's
name forms, and both teams must still match.

Construction:

- **Games:** resolved Polymarket moneylines over 400 days (Sep 2025 – Oct
  2026), 6,471 games in all. 6,130 matched an ESPN event with both a close
  and a Polymarket print.
- **The book:** the close, de-vigged proportionally.
- **Polymarket (A):** the last minute print in the 15 minutes before the
  start.
- **The trade (B):** at T−15, buy Polymarket toward the book at a 2c
  margin, paying a 0.5c half-spread and each sport's taker fee.
- **The bar:** (A) the book's Brier better with t ≤ −2, AND (B) at least
  100 trades netting > 0 with t ≥ 2.
- **A caveat in the book's favour:** its close is stamped at kickoff,
  after both Polymarket prices.

| | games | Brier book | Brier PM | book − PM | β (outcome − PM on book − PM) | median gap | trades | net per $1 |
|---|---|---|---|---|---|---|---|---|
| NFL | 391 | 0.2253 | 0.2259 | −0.0006 ± 0.0007 | +1.75 ± 1.41 | 0.90c | 54 | +12.4 ± 6.0 |
| NBA | 1,445 | 0.1992 | 0.2006 | **−0.0014 ± 0.0006** | **+1.26 ± 0.22** | 0.80c | 143 | +0.1 ± 3.7 |
| NHL | 1,605 | 0.2429 | 0.2430 | −0.0001 ± 0.0006 | +0.59 ± 0.51 | 0.64c | 91 | +5.7 ± 5.1 |
| MLB | 2,689 | 0.2428 | 0.2431 | −0.0003 ± 0.0002 | +2.02 ± 0.85 | 0.53c | 77 | +4.2 ± 5.9 |
| **pooled** | 6,130 | 0.2314 | 0.2320 | **−0.0005 ± 0.0002** | **+1.11 ± 0.24** | 0.62c | **365** | **+4.2 ± 2.5** |

**Not a member** by the bar written first, in every sport and pooled. Part
(A) passes pooled (t −2.5) and on NBA (t −2.3): the book's close scores a
hair better than Polymarket's last print, and the residual regression puts
weight on it (β ≈ 1). Part (B) fails: the trade toward the book makes
+4.2 ± 2.5 per $1 pooled (t 1.7). NFL's +12.4 (t 2.05) rests on 54 trades,
and NBA, where (A) is strongest, nets +0.1 ± 3.7.

**Reading.** This is the nearest miss in the reference-price search, and
three things temper it:

1. **The look-ahead.** The close is the line at kickoff, so part of (A) is
   the book seeing up to 15 minutes more than the print it is scored
   against.
2. **β ≈ 1 is what bid-ask bounce in Polymarket's last print produces.**
   If the print is the true price plus noise of a tick or so, the book's
   deviation from it predicts the outcome one-for-one without leading
   anything. Taking toward it still pays the ask, which is why (B) is
   where any edge would have to show, and it does not clear its bar.
3. **The gaps are tiny.** The median is 0.53–0.90c; only 365 of 6,130
   games cross a 2c margin, about 6%.

Eight measured non-members now: NWS weather forecasts, sportsbook consensus
on soccer, Polymarket against Kalshi, the CPI nowcast, Deribit on
Polymarket crypto, Kalshi crypto hourlies, Kalshi index hourlies, and the
US sportsbook close on US sports. The Fed reference is still the only
member.

**What changes.** Nothing trades, and `ODDS_API_KEY` is still not an
unlock for US sports. The pre-registration ties a forward recorder to a
pass, so none is built.

A forward test would be the honest way to settle the one positive sign,
and it would have to be registered on its own:

- record live DraftKings lines from ESPN's `current` odds every few minutes
  before each game, with no look-ahead;
- trade toward them on Polymarket's real ask;
- start with NFL and NBA.

That is a separate decision for the user. It is not implied by this result.

**Addendum (2026-10-20): the user approved the forward record and set its
bar.** The user pointed out that +4.2c per contract is already net of fees
and spread, and asked for a lower bar for sports. The retrospective result
above stands as recorded: re-grading it with a new bar after seeing it
would be moving the goalposts.

The lower bar applies to the forward record instead
(`sportsbot/signals/book_lines.py`, written and committed before its first
row):

- **Inputs:** ESPN's current line, read live, so there is no look-ahead.
- **Venue:** Polymarket US, the venue the user can trade, at its real ask
  and its 0.0695 taker fee.
- **The trade:** at T-15, a 2c margin, one trade per game.
- **Pass:** 100 trades, mean > 0 with **t >= 1.65** (one-sided 95%, down
  from t >= 2). A pass goes to the pre-live gate for a minimum-size live
  test, not to capital.
- **Kill:** a mean <= 0 at 100 trades.
- **Context only:** Polymarket main and the T-30 / T-60 checkpoints are
  reported beside it but cannot pass.

The live smoke test on 2026-10-20 matched all 14 upcoming NBA and NHL
games on ESPN and both venues.

**Forward record, 2026-11-03 (telemetry 17:01Z): the primary cell fills
slowly.** In 14 days the record logged 235 games and 705 snapshots, all
settled. The primary cell has **5 trades of 100**, at −20.3 ± 20.2c
(t −1.00); five trades is noise and is not read.

At 235 games, only about 2% of games show the US book 2c or more under
DraftKings at T-15. At this rate, 100 trades takes roughly nine months
rather than the four first assumed. The 1c cells fill about eight times
faster, but none of them can pass.

The bar and the margin stay as registered. Changing either after seeing
the fill rate would be choosing the test by its data.

Rerun: `sportsbot espn-lines --days 400` (resumable, about 25 minutes on a
fresh cache), then `sportsbot espn-lines --report`.

## Result 27 (Polymarket NBA in-play): the book prices a basket in 2–3 seconds; a feed-driven taker loses

_2026-10-25. `sportsbot/backtest/nba_latency.py` (`sportsbot nba-latency`).
The NBA counterpart of Results 23 and 25, and the last unmeasured league in
candidate-queue item 4._

**Method.** Every resolved Polymarket NBA moneyline from 2026-10-12 to 10-25
was used: 66 games, including the last of the preseason. All 66 matched
their ESPN event on both nicknames and the nearest tip-off.
- ESPN's NBA summary is a flat play list stamped with `wallclock`. Every
  made basket or free throw counts as a scoring play: 6,548 in total.
- On hand-checked late-game plays the price jumps 2–3 s after the stamp, so
  the stamp is the basket itself.
- **Results 23/25's rule does not carry over.** That rule kept plays whose
  price moved >= 4c toward the scorer over the next 1–4 minutes. A team
  scores every ~20 s, so the filter selects the scorer's *future* run. On
  this data it read +3c to +6c per $1 at every lag up to 30 s, which is
  look-ahead, not edge.
- Every scoring play is scored instead, with no filter on what came next.
  A taker buys the scorer's side at the first scoring-side print at or
  after stamp + L, paying the 0.03 taker fee. The position is marked two
  ways: the median print 60–180 s later, and settlement.
- `late_mid` (4th quarter or OT, pre-play price 0.15–0.85) was fixed
  before the subset was scored and uses only what is known at the decision.

**Result.** Per $1, net of fee, 95% CI clustered by game:

| | stamp + 0 s | + 2 s | + 5 s | + 10 s | + 20 s |
|---|---|---|---|---|---|
| all (n ≈ 6,500), markout | +0.75c [+0.57, +0.95] | +0.51c [+0.34, +0.69] | −0.09c [−0.26, +0.09] | −0.43c [−0.58, −0.26] | −0.46c [−0.60, −0.31] |
| all, to settlement | +0.74c [+0.28, +1.21] | +0.52c [+0.04, +0.99] | −0.08c [−0.57, +0.42] | −0.46c [−0.96, +0.04] | −0.53c [−1.00, −0.06] |
| late_mid (n 597), markout | +3.30c [+2.26, +4.53] | +2.44c [+1.38, +3.67] | +0.53c [−0.48, +1.75] | −0.11c [−1.04, +0.98] | +0.22c [−0.63, +1.24] |
| late_mid, to settlement | +5.07c [+2.40, +8.10] | +4.22c [+1.53, +7.23] | +2.33c [−0.35, +5.36] | +1.65c [−1.14, +4.76] | +1.89c [−0.91, +4.99] |

**Reading.**
1. **The fastest of the three leagues.** The basket is priced 2–3 s after
   it falls, against 6 s from the pitch in MLB and 10 s from the snap in
   the NFL. Most of the move is gone by +5 s.
2. **Only arena-speed information is paid.** The positive cells are 0–2 s
   after the basket. No one outside the building has the score that soon:
   broadcasts run several seconds behind, and ESPN's public feed later
   still. By +10 s the full-sample taker loses net of the fee.
3. **The late_mid settlement cells at +5 to +20 s are not a signal.** They
   are positive in mean, their CIs span zero, and they rest on 597 plays in
   66 games, where settlement noise dominates. The markout on the same
   plays is ≈ 0. A subset that "nearly" passes is noise until a
   registered test says otherwise.
4. **Results 23 and 25 stand.** Their 4c filter biases toward the taker.
   Scoring plays are sparse in baseball and football, so the bias there is
   small, and both still came out negative.
5. **Candidate-queue item 4 is closed for all three leagues.** Write no
   in-play taker code for MLB, the NFL or the NBA.

**What changes.** Nothing trades. CLAUDE.md and the plan record it.

## Result 28 (Kalshi daily AAA gas ladder): the book already knows tomorrow's print; yesterday's is not a reference

_2026-10-26. Pre-registered in `docs/GAS_DAILY_PREREG_2026-10-26.md`
(commit 1749d88) before any price was scored.
`kalshi-engine/src/gas_daily_study.py`
(`python -m src.gas_daily_study`, then `--analyse`)._

**Question.** KXAAAGASD lists a daily ladder of half-cent strikes on AAA's US
regular average. Each ladder stops trading at midnight ET, before AAA
publishes that day's figure, so every trader knows yesterday's print. Does
the book misprice the one-day change?

**Data.**
- 215 consecutive daily events, 2026-03-26 to 10-26, with no gaps.
- Each market's settled `expiration_value` gives the AAA series.
- Daily changes have a mean of +0.14¢ and an sd of 2.1¢.
- 986 two-sided strike quotes, taken at close − 2 h (about 22:00 ET the
  evening before).

**Model (fixed in advance).**
- Yesterday's print, plus the mean of the last 5 daily changes.
- A normal error with the residual sd of the prior 60 days (median 1.9¢).
- Its errors are calibrated on the 189 priceable days: standardised mean
  0.05, sd 1.08.

**Result.** 189 events. Taker trades buy at the ask (or NO at 1 − bid)
when the edge is ≥ 0.05, net of Kalshi's fee, errors clustered by event.

| | Brier model | Brier book | diff (95% CI) | taker trades | mean net / contract | t | halves |
|---|---|---|---|---|---|---|---|
| primary (5-day drift) | 0.2454 | 0.0869 | +0.1585 ± 0.0274 | 784 | −5.98c | −4.9 | −5.9c / −6.1c |
| secondary (zero drift) | 0.2400 | 0.0869 | +0.1531 ± 0.0254 | 774 | −3.46c | −2.6 | −3.5c / −3.4c |

**Verdict: FAIL.** Every leg of the pre-registered bar fails.

**Reading.**
1. **The book is the sharper source.** It scores a third of the model's
   Brier, and that is the book's own skill: the model's errors are
   calibrated. By 22:00 ET the crowd is already pricing tomorrow's figure
   from that day's pump prices. A print published once a day lags those
   live prices, so it cannot lead the book.
2. **Same class as weather.** A public number with a faster live
   underlying than the scheduled print is a reverse-class market. The
   eighth measured non-member of the reference class.
3. **A trade against the book's disagreement loses 6c per contract.** The
   disagreement is the book's information, not its error.

**What changes.** Nothing trades. The ledger, CLAUDE.md and the plan record
it.

## Result 29 (2026-12-16): which Kalshi touch joins fill — predictable, and the predictable fills still lose

Pre-registered 2026-10-20 (`docs/QUEUE_FILL_MODEL_PREREG_2026-10-20.md`),
with Amendment 1 (the scoring script) and the 2026-12-10 amendment (the
operator's choice (a): score the holed window as recorded, written before the
scorer ran). Data: `data/queue_forward.sqlite` (the box's `sportsbot-queuelog`,
30 s Kalshi books and Kalshi's public tape). The operator ran the scorer
read-only on the box on 2026-12-16; output exactly as printed:

```
scored joins 377548 on days 7..28 (window days 7..29)
all joins   377548  fill share 4.03%  fills 15234 games 1148  net CLV/fill -0.60c [-0.73, -0.48]
top quintile 75510  fill share 12.11%  fills 9146 games 935  net CLV/fill -0.51c [-0.68, -0.36]  (p >= 0.0000)
VERDICT: PASS
```

(The scorer is the PR #147 speed fix of the registered script. On
2026-12-15 it was checked against the original on six random synthetic
databases, 1,096–1,428 scored joins each: identical rows, probabilities and
decision. The model and rule are unchanged.)

**Verdict: PASS**, as registered. Both legs hold:
- **Lift:** the top quintile fills 12.11% against 4.03% overall, 3.002× the
  overall share. The bar is > 3×, so it needed more than 9,140.4 fills; it
  had 9,146. It passes by six fills.
- **CLV leg:** −0.51c is not worse than −0.60c.

**Reading.**
1. **The fills can be predicted.** A Poisson queue model with rates fitted
   only on earlier days picks out the joins that fill about 3× as often. The
   threshold prints as 0.0000 to four decimals: most joins are scored near
   zero, and the ranking does its work in the tail.
2. **It is not an edge.** Net of Kalshi's maker fee, every interval is
   entirely below zero: −0.60c [−0.73, −0.48] for all fills and
   −0.51c [−0.68, −0.36] for the top quintile. The registered CLV leg only
   asks that the predictable fills are *no worse* than the rest. They are
   not, but both lose. On Kalshi a $1 order behind the queue loses about
   half a cent per fill, filtered or not. This agrees with Result 24
   addendum 3 and the 2026-10-19 queue result (−0.19c [−1.01, +0.04]),
   now on 15,234 fills instead of 17.
3. **Polymarket US is a different venue.** This is Kalshi's book and tape.
   On Polymarket US makers pay no fee. Kalshi's maker fee is about 0.4c at
   mid prices, so before the fee the top quintile is roughly zero (an
   estimate, not measured here). Whether US fills behave the same is what
   the live $1 test measures; the US tape it needs does not exist yet.

**What changes.** Nothing trades. Per the pre-registration, a PASS is a
proposal to the operator: post only joins above the top-quintile threshold,
at $1. That needs a Polymarket US version of the model (fitted on its own
tape, which starts with the operator's keys), new code and a new `golive.sh`
approval. It is not adopted before the first live orders. The live $1 test
stays the unfiltered touch arm as written in `docs/MAKER_TEST.md`. Rule
variants tried this session: 18 (this one).

### Result 15, addendum 5 (2026-12-22): NBA in the regular season — the same touch edge, as an upper bound

_Pre-registered in `docs/NBA_TOUCH_PREREG_2026-12-22.md`. Full result:
`docs/NBA_TOUCH_RESULT_2026-12-22.md`. Command: `sportsbot kalshi-touch
--series KXNBAGAME`._

The 2026-10-13 addendum could not measure NBA (11 pre-season markets) and
asked for a regular-season run with 60 days of games. Result 24's
construction on Kalshi's tape covers 299 games from 2026-10-20 to 12-21.
Tips are ESPN's scheduled times. Rests are placed in the live arm's
window, 8 h to 10 min before the tip. All figures are net of Kalshi's
0.25c maker fee:

* **Front of queue, 120 s:** +0.54c [+0.29, +0.79] per fill, 57.6% filled.
  The earlier and later halves agree (+0.55c, +0.49c).
* **Strict, to the tip:** −0.38c [−0.71, +0.00].
* **Close moved to 10 minutes before the tip:** +0.50c.

The verdict is a **PASS on the tape bar**, with the same bracket as MLB,
NHL and NFL. The tape cannot see the queue in front of a new order. Result
29 counted it on the box's recorded Kalshi books and found −0.60c per fill
pooled over all sports. The prereg's Amendment 1 splits that by sport and
can only remove NBA. Until that per-sport number is in, nothing on NBA
trades.

**Amendment 1, the queue-counted check (2026-12-22): NBA removed.** This
splits Result 29's joins on the box's Kalshi books by sport. Basketball:
3,503 fills in 149 games, gross −0.43c [−0.88, −0.09] per fill (net
−0.79c). The upper bound is below zero, so the tape PASS is not acted on.
Hockey (−0.47c gross) and football (−0.41c) show the same picture, so on
Kalshi joining the queue behind others loses in every sport with a
sample. The live Polymarket US $1 test remains the measurement of that
venue's queue.
