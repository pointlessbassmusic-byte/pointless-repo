# Edge buckets: does a bigger model-vs-price gap earn more? (2026-12-21)

**Question.** The operator asked whether to stake more on high-conviction
predictions and less on coin flips. That only helps if a larger gap between
our probability and the price earns more per $. So: bucket every decision
by |model − price| and measure the return per $ in each bucket.

**Rule.** Fixed in `scripts/edge_buckets.py` before its first run:
- Take the model's side at the recorded price when |gap| ≥ 0.5c.
- Measure return per $, net of a Polymarket taker fee of 0.05·p·(1−p) per
  share.
- Prices outside 0.03–0.97 are skipped.
- Buckets: 0.5–1c, 1–2c, 2–4c, 4–7c and 7c+.
- Standard errors are clustered by match.
- Each panel also reports an OLS slope of return on gap.

Conviction sizing is supported only if the return rises with the gap, with
the slope's t ≥ 2 and the top buckets positive. The recorded price is a
print or mid, not the ask, so every number here is before the spread, an
upper bound.

## Data (every "model" vs price source with settled outcomes we still have)

| Source | Model | Rows |
|---|---|---|
| `polymarket-edge/docs/sportsbook_rows.csv` | Sportsbook opening consensus (known in advance); Pinnacle close (stamped at kickoff, so look-ahead: an upper bound) | 1,048 EPL / La Liga / Bundesliga / Ligue 1 matches, 1 h / 6 h / 24 h |
| `polymarket-edge/docs/venue_rows.csv` | Kalshi mid | Same soccer games listed on both venues |
| book-lines forward record (`sportsbot book-lines --report`, server telemetry) | ESPN's live DraftKings line | 660 NFL/NBA/NHL/MLB games, Polymarket US at the ask net of its taker fee |
| Earlier in-house model studies (EDGE_VERDICT Results 8, 9 and PR #24) | MLB Elo, tennis Elo | Already reported; their regression slopes are restated below |

The sim's own decision log (`decisions` table on the server) is not
exported by telemetry and was not read.

## Results

**Soccer, sportsbook opening consensus vs Polymarket** (net per $, t in
brackets):

| Gap | 1 h | 6 h | 24 h |
|---|---|---|---|
| 0.5–1c | −9.2% (−1.75) | −2.3% (−0.46) | −6.9% (−1.52) |
| 1–2c | +3.8% (+0.59) | −1.4% (−0.25) | +3.5% (+0.55) |
| 2–4c | +4.8% (+0.66) | −1.6% (−0.22) | +9.1% (+0.86) |
| 4–7c | −12.9% (−1.28) | −1.2% (−0.09) | −7.6% (−0.22, n 35) |
| 7c+ | −30.0% (−1.14, n 25) | −30.9% (n 10) | n 2 |
| Slope per +1c gap | −1.29% (t −0.57) | −1.38% (t −0.56) | +3.16% (t +0.67) |

**Soccer, Pinnacle close (look-ahead upper bound).** Every bucket is
negative at 1 h, −13% to −40%. At 24 h the slope is +2.4% per cent of gap
with t +0.42.

**Kalshi mid vs Polymarket.**
- At 1 h the 0.5–1c bucket loses −13.6% (t −2.66). The slope reads
  t +2.46, carried entirely by 7 rows in 5 matches at 2–4c.
- At 6 h and 24 h the slopes are t +0.73 and +0.22.
- Eight slopes were tested across the panels, so one reading above t 2 is
  about what chance gives. It is also the gap trade that Results 10 and
  PR #33–#39 already measured at −10% to +6% with t under 1.

**US sports, DraftKings live line vs Polymarket US at T−15** (forward
record, net of fee):

| Margin | Net per $ | n |
|---|---|---|
| 1c | −5.0 ± 4.3c | 96 |
| 2c | −19.3 ± 9.4c (t −2.06) | 18 |
| 3c | −29.7 ± 18.0c | 2 |

This is the cleanest panel, and it is monotone the wrong way: the bigger
the disagreement, the bigger the loss.

**In-house models.** These are restated, not re-run.
- MLB Elo on 910 Kalshi games: weight on the model beyond the price 0.065
  (t 0.2).
- The same model on Polymarket: −0.95 (t −1.8).
- Tennis Elo: its bets lose about 18% per bet (t −2.2), and "the market
  is right when they disagree".

For the in-house models, a bigger gap is mostly model error.

## Verdict: FAIL

No source shows return rising with the gap. The one panel with a clean,
fee-netted entry price (DraftKings vs Polymarket US) falls with it. The
in-house models put zero or negative weight on their own disagreement with
the price. Sizing up on high conviction would put the most money on the
bets most likely to be the model's error (the winner's curse). Stakes stay
flat at the minimum. `portfolio.py` keeps sizing budgets from realised CLV
evidence, never from the model's own confidence.

**What would reopen it.** A source whose CLV is positive in aggregate and
rises across gap buckets in a pre-registered forward record. Nothing
measured so far qualifies.

## Data note found on the way

Polymarket's CLOB `/prices-history` is retired (`410 Gone`, "CLOB price
history has been retired"). Its replacement,
`data-api.polymarket.com/v2/prices-history`, takes `token_id` plus `start`
/ `end`, `interval` or `as_of`. For a game four months old it serves only
3-hour buckets (`as_of`) or 12-hour buckets (`interval=max`); minute
buckets come back empty. Minute-level pre-start prices for past games are
therefore no longer recoverable. `espn-lines`, `polymarket_market.py`,
`wallet_review`, `fresh_wallet` and polymarket-edge's `calibration_study`
cannot be re-run at their original resolution. The forward recorders
(prematch, book-lines, queue-log, us-tape) are now the only fine-grained
price record, so keep them running.
