# NBA touch-maker edge on Kalshi's tape (pre-registered, 2026-12-22)

Written and committed before any NBA tape is read.

## Why now

Result 15's addendum (2026-10-13) found the touch edge on NHL and NFL
but could not measure NBA: there were 11 pre-season markets, and the
intervals spanned zero and leaned negative. It set the condition for a
retest: "a regular-season re-measurement with at least 60 days of games".
The 2026-27 regular season tipped off on 2026-10-20, so that condition is
met today. The user asked for this measurement on 2026-12-22.

## Construction

The construction is Result 24's (`sportsbot kalshi-touch`, EDGE_VERDICT
Result 24), applied to `KXNBAGAME` with the code otherwise unchanged:

* **Games.** The most recent 300 settled `KXNBAGAME` events with both
  teams resolved. Each game is played on the home team's ticker, as MLB
  was. Only games on or after 2026-10-20 count (regular season).
* **Start.** ESPN's scheduled tip for the game: both teams match, and it
  falls within 12 h of Kalshi's derived start (`occurrence_datetime` −
  3.5 h). A game ESPN does not match is dropped. NBA tickers carry no
  time. The derived start runs about half an hour early, so using it as
  the anchor would score the T−30 print as the close. The scheduled tip
  falls at or before the actual tip, so no in-play print can be scored as
  the close.
* **Tape.** Every print from 9 h before the scheduled tip up to the tip
  (`min_ts`/`max_ts` on `/markets/trades`).
* **Rests (primary).** Each sampled taker print whose time falls in the
  live arm's quoting window, 8 h to 10 min before the tip, gets a rest
  one tick under the taker's price on the taker's side. Up to 80,000
  prints are sampled with seed 0.
* **Rests (secondary, reported, not part of the bar).** Every pre-tip
  print in the fetched 9 h tape, which is Result 24's own window.
* **Fills.** *Front of queue*: a later pre-tip print at or through the
  rest fills it. *Strict*: a print strictly through the rest fills it. The
  deadlines are 120 s (the live arm's TTL), 30 min, and to the tip.
* **CLV.** The side's close (the last pre-tip print, refused outside
  0.03–0.97) minus the rest price. It is shown gross and net of
  `kalshi_maker_fee_per_share` (the repo's flat non-zero default). The
  live venue is Polymarket US, where makers pay nothing, so the net
  figure is the conservative one.
* **Intervals.** 95% intervals are bootstrapped clustered by game, as in
  Result 24.

## The bar (primary window, net of the Kalshi maker fee)

**PASS** needs all four:

1. At least 150 games carry a fill at the 120 s deadline, front of queue.
2. Front of queue, 120 s: the CLV interval's lower bound is above 0.
3. Strict, rest to tip: mean CLV ≥ −0.5c. Swept levels must not show
   adverse selection larger than about half the touch. MLB showed −0.17c.
4. Stability: front of queue at 120 s has mean > 0 in both the earlier and
   the later half of the games, split by tip time.

Anything else is a **FAIL**.

## What a verdict does

* **PASS.** NBA has the same upper-bound touch edge as MLB, NHL and NFL.
  The binding queue caveat from Result 15 addendum 3 is unchanged, so a
  PASS sizes nothing. It lets the user decide whether to add `basketball`
  to the live touch arm at $1 a side inside the $97 strategy budget, as a
  new arm `basketball/touch/maker`, where the ladder and the arm's own
  measured CLV govern it like the others.
* **FAIL.** NBA stays off the live touch arm. The row goes into
  `docs/research_ledger.json` and nothing on NBA is funded from this
  construction.

Either way the verdict is a ledger row and an EDGE_VERDICT addendum, and
the verdict is never edited afterwards.

## Amendment 1 (2026-12-22, before the queue-counted numbers are seen)

The tape bar above is a front-of-queue upper bound. Result 29 later
counted the queue on the box's own record (`data/queue_forward.sqlite`,
Kalshi books every 30 s plus Kalshi's tape, days 7..29). A $1 order that
joins the queue loses −0.60c per fill net of the maker fee, pooled over
every sport the recorder logged, NBA included. That pooled number is
Kalshi's, and it includes Kalshi's maker fee. The live venue is
Polymarket US, where makers pay nothing.

This amendment adds a queue-counted check. `scripts/queue_fill_model.py
data/queue_forward.sqlite --by-sport` prints, per sport, every scored
join's fill share and CLV per fill, net of Kalshi's maker fee and gross of
it. It is run read-only on the box. The registered Result 29 lines it
prints are unchanged.

* This check can only **remove** NBA. A tape PASS is recommended to the
  operator only if `basketball`'s **gross** CLV per fill has its 95%
  upper bound at or above zero, and its point estimate is not below the
  lowest of `baseball`, `hockey` and `football`.
* If `basketball` has fewer than 30 filled joins in 10 games, the check
  is reported as "not measured" and the tape verdict stands as written
  above.
