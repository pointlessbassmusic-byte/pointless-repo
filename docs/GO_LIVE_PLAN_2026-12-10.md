# Go-live plan, 2026-12-10 → 12-20

The operator asked on 2026-12-10 for profitable live trading within 10 days.
This is the plan, what the evidence allows it to promise, and who does what.

## Where things stand

- **No strategy has passed.** `docs/research_ledger.json` holds 20 tests: one
  PASS that its own queue-adjusted correction reversed, the rest FAIL or
  INCONCLUSIVE. Nothing with a FAIL gets funded (repo rule).
- **The Fed/G10 rule is negative so far.** Forward record 2026-10-22 .. 11-05:
  12 rows, 10 paid, 2 lost, mean −12.5% per row. It stays a recorder.
- **The touch-maker is unmeasured where it matters.** At the front of the
  queue it earns +0.6 to +0.9c per fill; behind a real queue it earns about
  zero. Only live fills show which one a $1 order gets. The live test was
  built in October and has never started: it waits on the operator's Kalshi
  key and funding.
- **The server has been unreachable since 2026-11-17.** The nightly export
  failed 23 days in a row at the ssh step and nobody was told. The last
  export (11-16) showed 9 units running. Every forward record on the box
  (pre-match, book-lines, queue study, paper sim) may have a 3.5-week hole.
- **The Fed/G10 recorder slept too.** It ran from a chat session's routine,
  which stopped firing after 2026-11-13. The December FOMC (12-09) passed
  unrecorded; it cannot be backfilled, since the rule stores the first price
  it sees.

## What 10 days can and cannot deliver

It **can** deliver real money live, at minimum size, with a hard loss cap,
on the one arm whose open question only live fills answer.

It **cannot** deliver a demonstrated profit. Per-bet noise on these markets
needs thousands of bets to show a 2% edge in PnL, and a few hundred fills to
show it in closing-line value. Ten days at $1 a side gives perhaps 50–150
fills. Day 10 is an interim read, not a verdict, and the money at risk is
sized so that either answer is cheap.

Putting more money on an unmeasured arm to "get there faster" does not speed
up the measurement; it only raises the cost of a no.

## The 10 days

| Day | Date | Who | What |
|---|---|---|---|
| 0 | 12-10 | operator | Bring the server back: Linode dashboard → is it running? Reboot if not; then `ssh` in and run `systemctl list-units 'sportsbot*' --no-pager`. |
| 0 | 12-10 | Claude | Recorders moved to a GitHub schedule (`.github/workflows/recorders.yml`); failure alerts on both scheduled jobs. Done on the branch; needs merging to main to start. |
| 1 | 12-11 | operator | Create a Kalshi API key, type **RSA**. Fund Kalshi with $50–100. On the box: `bash /opt/sportsbot/deploy/keys.sh`. |
| 1 | 12-11 | Claude | Read the queue study's pre-registered verdict (due 11-19, never read) from the box's export. It is the direct evidence on where a new $1 order sits in the queue. |
| 2 | 12-12 | operator | Preflight shows no FAIL → `bash /opt/sportsbot/deploy/golive.sh`, type `LIVE`. Real $1 orders from here. |
| 2–9 | 12-12 .. 12-19 | Claude | Daily: `maker-report` from the export — fills, fill share vs the tape rule, CLV per fill, markouts. Any error in the order path stops the test the same day. |
| 7–8 | 12-17, 12-18 | recorders | ECB, BoE, BoJ decide. Their 7-day windows open 12-11; each fire and settlement extends the Fed/G10 record. Records only. |
| 10 | 12-20 | both | Interim read against the rule below. |

## Limits already in the live config (do not loosen)

- $1 a side, at most $4 per market; post-only, with a venue-side expiry.
- Hockey and football only for now (baseball is out of season).
- Day stops at a $10 realised loss; learning budget $30 with a $15 weekly
  stop; kill switch at a $25 drawdown.
- Two gates: `mode: live` in the local config **and** `SPORTSBOT_LIVE=1`,
  set only by `golive.sh` after a passing preflight and a typed `LIVE`.

## Day-10 rule (fixed now)

- **Continue unchanged** to the test's own end (200 fills or 30 days) unless
  one of the stops below fires. Size does not go up on day 10 whatever the
  PnL shows.
- **Stop early** if: the kill switch trips; the weekly stop trips twice; or
  after at least 60 fills the mean CLV per fill is below −1.0c.
- **Scale-up is decided only at 200 fills**: mean CLV per fill above zero
  with its interval's lower bound above zero, per `docs/MAKER_TEST.md`. Then
  it goes through `pre-live-gate`, and size rises in steps.

## Process changes

1. **Nothing that must run daily lives in a chat session.** Recorders run on
   GitHub's schedule and keep their record on the `records` branch.
2. **Silent failure is an alert.** A failed export or recorder run opens one
   GitHub issue, which emails the owner.
3. **One daily read, one page.** The export is the single source; the daily
   check-in reports the live book first, then the forward records.
4. **No new study until day 10.** Twenty tests have said the same thing. The
   only open questions are answered by live fills and by the calendar.

## Live readiness of the Fed/G10 rule (2026-12-10)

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

**The smallest registered live test, if the operator asks for one.** Written
before any order, as a pre-registration:
- Kalshi only, the rule exactly as recorded (ask >= 0.90 within 7 days, the
  other venue's mid >= 0.85), first fire per meeting, one contract-lot of
  $5, placed by hand or by a separate, reviewed executor — none exists and
  none is to be wired without that request.
- Maximum loss stated up front: $5 a meeting, about $35 in a full month.
- Its purpose would be to measure fills against the recorded ask, not to
  earn: at $5 a meeting the expected profit is cents, and one surprise
  costs the stake. It does not shorten the wait for the settled record.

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
theirs fall on 12-17 / 12-18 and their 7-day windows open 12-11.
