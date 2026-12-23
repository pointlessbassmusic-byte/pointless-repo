# Pre-registration: intra-event no-arbitrage violations on Kalshi (2026-12-21)

Written before any violation was computed. Up to this point the data touched
was schema only: one 3-event page of `GET /events?status=open&with_nested_markets=true`
(field names: `mutually_exclusive`, `strike_type`, `yes_bid_dollars`,
`yes_ask_size_fp`, `rules_primary`, …) and one `/markets/{t}/orderbook`
response (format: `orderbook_fp.{yes_dollars,no_dollars}` = bid ladders,
ascending price, `[price, size]` dollar/fixed-point strings). No sum, pair or
net figure had been computed.

## Why this is a different candidate

Every non-member in CLAUDE.md is a *reference-price* question (does a source
lead the book?). arb-scanner checks *cross-venue* complements and treats big
gaps as wrong-question matches. This test is *structural*: within one Kalshi
event the contracts are linked by construction (one bucket wins; "above X"
is nested in "above X' < X"), so a violation is riskless at settlement with
no model and no second venue. A riskless profit that looks large is a
non-exhaustive event, a frame error or a stale quote until proven otherwise.

## Scope

- **Kalshi:** every open event returned by `/events?status=open&with_nested_markets=true`
  (all pages, cursor-paginated), excluding `KXMVE*` combo shards, with ≥ 2
  markets whose `status` is `active`.
- **Polymarket US:** multi-outcome events from the public gateway, *only* if
  the venue marks the event's outcomes mutually exclusive with an explicit
  field (a neg-risk / mutually-exclusive flag). Without such a flag there is
  no way to know the outcomes are exclusive, and PMUS is reported as
  out of scope rather than guessed. Fee there: 0.0695·C·p·(1−p) per order
  (API taker rate, rebate ignored), ceiled to the cent per order.
- **Window:** one snapshot pass every ~25 min for ~3 h (target ≥ 6 passes;
  ≥ 5 complete passes needed for a verdict other than INCONCLUSIVE). Read-only
  public endpoints, no keys, no orders.

## Price frame

All prices are dollars in [0,1]. From the order book: best YES bid `b` =
highest price in `yes_dollars`; best NO bid `nb` = highest in `no_dollars`;
**YES ask `a = 1 − nb`** with size = size at `nb`; **NO ask = 1 − b** with
size = size at `b`. The listing's `yes_bid_dollars / yes_ask_dollars /
*_size_fp` are used only to choose which books to pull; every counted number
comes from an order book.

## Violation definitions

**(a-YES) Exhaustive buckets, buy every YES.** Event with
`mutually_exclusive = true` AND verified exhaustive (exactly one bucket must
pay). Legs: YES on every active market at its ask. Payoff exactly $1 per set.
Gross edge per set = 1 − Σ a_i. Not executable if any bucket has no ask.

**(a-NO) Mutually exclusive buckets, buy NO on a subset S.** Needs only
mutual exclusivity (at most one YES), not exhaustiveness: NO on |S| = m
buckets pays m − 1 if the winner is in S and m if it is not, so the payoff is
≥ m − 1 and the gross edge per set is ≥ Σ_{i∈S} b_i − 1. S is chosen as the
best prefix of the markets ranked by YES bid (each prefix evaluated at its own
executable size; the best net is reported). A non-exhaustive event can only
help this side, so it is *not* excluded for (a-NO); it is excluded only if
the rules allow two buckets to pay (e.g. dead-heat / multiple-winner clauses).

**(b) Monotone ladder.** Markets in one event with the same `strike_type`
direction on one underlying at one settlement time. For "greater"-type
(`greater`, `greater_or_equal`) with strikes X_i < X_j: P(above X_i) ≥ P(above X_j),
so buying YES at X_i (ask a_i) and NO at X_j (ask 1 − b_j) pays ≥ $1 in every
state; gross edge per pair = b_j − a_i. For "less"-type the order reverses
(YES on the higher strike, NO on the lower). Every ordered pair is checked;
the best pair per event is reported. Strikes come from `floor_strike` /
`cap_strike` when present, else are parsed from the rules text; markets whose
strike cannot be read are dropped.

**Exhaustiveness (a-YES).** Automatic classification is a filter, not a
verdict:
- ranged ladders (`between` buckets plus tails): exhaustive only if there is
  a lower tail (`less*`), an upper tail (`greater*`), and consecutive buckets
  leave no gap wider than the settlement value's resolution as stated in the
  rules (whole degrees, cents, …);
- named-outcome events (`custom` strike type: candidates, teams, "who wins"):
  exhaustive only if the rules guarantee one listed outcome pays (e.g. a
  two-team game, or a listed "Tie"/"Other"/"None" bucket). A "who will be X"
  list with no catch-all is **not** exhaustive (if nobody listed wins, every
  YES pays 0).
- Every event counted toward the bar is checked **by hand against its
  `rules_primary` / `rules_secondary`** before it counts; doubtful events are
  excluded, not counted. Cancellation / postponement clauses that settle at a
  non-binary price are noted; an event whose rules can settle the basket
  below cost is excluded.

## Fees and size

- Kalshi taker fee per order: `ceil_to_cent(0.07 · Q · p · (1 − p))`
  (`sportsbot/exchanges/kalshi.py::kalshi_taker_fee`), one order per leg, so
  an n-leg basket pays n ceilings. NO legs use the NO price (p·(1−p) is
  symmetric). Some series carry a lower fee multiplier; 0.07 is used
  everywhere (conservative), noted for any counted example.
- **Executable size Q** = floor(min over legs of the size displayed at the
  best level used), whole contracts, Q ≥ 1.
- **Net (primary)** = Q · (payoff − Σ leg prices) − Σ leg fees, at the best
  level of every leg. **Secondary (reported, not the bar):** a book walk that
  takes deeper levels while the marginal set is still profitable, one order
  per leg, fee ceiled once per leg on that leg's total.

## Sampling

Per pass: (1) the full open-event listing; (2) order books for every event
whose listing quotes show a gross edge > 0 under (a-YES), (a-NO) or (b)
(prioritised by listing gross × size, capped at 400 events per pass);
(3) order books for every event that had a book-confirmed positive net in
the previous pass (persistence check); (4) order books for a random sample of
30 other eligible events (base rate / listing-vs-book agreement). Throttle
~0.4 s per call, exponential back-off on 429. Stored in SQLite
(`scan.sqlite` in the session scratchpad: passes, events, markets, books,
violations).

## Bar for "worth building" (fixed now)

A **qualifying observation** is an event × type with book-confirmed primary
net ≥ **$0.50** after all fees at executable size, in an event that passes the
hand check. It **persists** if the same event × type (same leg set for (b))
qualifies in two consecutive passes.

- **PASS** (worth a multi-day forward recorder): ≥ **10 distinct events**
  with a persistent qualifying observation, from ≥ **3 distinct series**, and
  no single event > 50% of the summed per-event maximum net.
- **INCONCLUSIVE:** 3–9 such events, or fewer than 5 complete passes.
- **FAIL:** ≤ 2 such events with ≥ 5 complete passes.

Reported regardless: events and markets scanned per pass, books pulled,
counts of positive-gross and positive-net violations by type (book-confirmed,
any size), the distribution of net, persistence rates, the largest examples
with tickers and the hand-check outcome, and listing-vs-book agreement on the
random sample.

Any change made after looking at results is recorded below as an amendment
and does not change the registered verdict rule.

## Implementation notes (written before the first pass finished; no violation seen)

- Order books are pulled through the batched public endpoint
  `/markets/orderbooks?tickers=A&tickers=B…` (50 tickers per request; same
  `orderbook_fp` payload as the single-market route), so the 1,500-request
  budget is not binding. A size-only read of the listing (no prices used):
  16,179 open events, 14,955 with ≥ 2 active markets, 140,030 markets,
  9,761 of them flagged `mutually_exclusive`, no `KXMVE*` events in the
  `/events` listing.
- Event-level books for a candidate event are pulled for every market of
  that event (not only the listing's legs), so the book-confirmed check sees
  the whole event.

## Amendments

**A1 (2026-12-21 ~00:05Z, after the first pass; frame fix, bar unchanged).**
The first pass (`scan_shakedown_pass1.sqlite`, discarded from the bar)
grouped every "greater"-type market in an event into one ladder. Sports
spread / team-total / player-prop events list *several underlyings* in one
event (NE's "wins by more than X" ladder and KC's), so a high KC bid against
a low NE ask read as a "riskless" pair: 364 events at up to $88k "net" — a
frame error, exactly as warned. (b) now groups strikes by underlying: the
market's `rules_primary` with every number blanked must match (the
definition already required "one underlying at one settlement time"; this
implements it). The sampling restarted with pass 1 of `scan.sqlite`; an
offline test pins the fix. The same pass showed the (a-YES) filter's
"two outcomes" case catching `KXPRESSTATE-*-28` (D vs R): a third-party
winner pays both NO, so these are not exhaustive — the hand check excludes
them, as registered; the automatic filter is unchanged.

**A2 (2026-12-22 ~00:15Z, after the restarted first pass; frame fixes, bar
unchanged).** Two more frame errors surfaced in the hand check of that pass,
and the sampling restarted again (`scan_shakedown_pass2.sqlite` set aside):
(i) `KXSTARSHIPSPACE-26` lists "exactly N" buckets with `strike_type: less`
and floor = cap = N; a market carrying both bounds is now a bucket, never a
ladder strike (it was read as "below N" and paired, $0.98/set "gross");
(ii) blanking *every* number merged `USCLIMATE-2025` (≤ 4,909.9 Mt by 2025)
with `USCLIMATE-2030` (≤ 3,317.5 Mt by 2030); the underlying key now blanks
only the market's own strike, so dates and other numbers still separate
underlyings. Market metadata and rules text are now stored per pass with the
books, and `--rescan` re-scores stored books, so any later frame fix is
applied to every pass without new reads. Tests pin both fixes.

**A3 (operational, 01:35Z).** Pass 4 died on a listing page that kept
failing (rate limit / server error through nine back-offs) and is recorded
incomplete; it is skipped, so passes 3 and 5 count as consecutive (50 min
apart instead of 25 — a stricter persistence test, not a looser one). The
client now halves the page size on a page that keeps failing (same cursor)
for the passes after it.
