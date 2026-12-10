# Fed / G10 decision rule: live readiness and the December gap (2026-12-10)

Companion to `docs/GO_LIVE_PLAN_2026-12-10.md`, which is the one go-live plan.
This rule is a recorder there and stays one.

## Live readiness

**What the gate requires.** `pre-live-gate` asks, among its checks, for
settled evidence that the signal beats the market baseline on a meaningful
sample (n >= 100 resolved outcomes), a populated settlement record, and the
operator's stated maximum loss. For this rule the binding check is the
settled record: the rule is short volatility, so the quantity that matters
is the surprise rate against the breakeven.

**How far the record is from it.**
- Settled: 6 meetings, 12 two-venue rows, 10 paid, 2 lost, mean −12.5% a row.
- Breakeven surprise rate at the entries seen is about 4–8%. Observed: 1
  surprise in 6 meetings (17%).
- To bound the surprise rate under 5% with no further loss takes about 60
  clean meetings (rule of three). At roughly 7 G10 meetings in a decision
  month, that is most of a year of recording, not ten days.
- The December FOMC (12-09, hike 25, last price 0.98) fell in the recorder's
  gap. It would probably have fired and paid, and it cannot be counted.

**Verdict.** Not ready. The record is negative and a sixth of the way to a
sample that could clear the gate.

**No live test is registered.** A live test of this rule has no pre-registered
bar and no executor, and neither is to be written without the operator asking
for it. The one live test is the touch-maker in
`docs/GO_LIVE_PLAN_2026-12-10.md`.

## Meetings missed while the recorder slept (2026-11-14 .. 12-09)

From Kalshi's settled markets, checked 2026-12-10. None can be added to the
record: the rule stores the first price it sees, and none was seen.

| bank | decision | outcome | last price |
|---|---|---|---|
| RBA | 12-08 | hold | 0.95 |
| RBNZ | 12-09 | hike 25 | 0.99 |
| Fed | 12-09 | hike 25 | 0.98 |
| BoC | 12-09 | hike 25 | 0.99 |

All four closed above the 0.90 bar and paid, so the gap probably cost four
winning meetings (eight rows). That is a guess at what would have fired, not
evidence, and it is not counted. ECB, BoE and BoJ had no decision in the gap;
theirs fall on 12-17 / 12-18. The ECB and BoE windows (7 days before the
decision) open on 12-10, in time for that day's 12:51Z run; BoJ's opens 12-11.
