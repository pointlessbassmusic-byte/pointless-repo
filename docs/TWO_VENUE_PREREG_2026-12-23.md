# Two venues, one game: best price and locked pairs (Kalshi vs Polymarket US)

Pre-registered 2026-12-23, before any paired Kalshi / Polymarket US quote was read for it.
The question and both bars come from another session's registration (T-995, "every sport on two
venues, in case price gaps appear"); they are copied here, not chosen here.

Data: `data/queue_forward.sqlite` on the box (`sportsbot-queuelog`), not `prematch.sqlite`. The queue
recorder stores both venues' best bid and ask WITH sizes in one pass about every 30 s, already matched to
the same game and in one frame. `prematch.sqlite` has no sizes and one snapshot per 5 minutes. Only
pre-start samples exist. Scorer: `scripts/two_venue.py`, read-only.

A pair is a Polymarket US sample and the nearest Kalshi sample within 60 s, both two-sided. A pair whose
mids are 10c or more apart is set aside and counted (wrong game or a dead book). Fees are both takers' in
full: 0.0695 x p x (1-p) on Polymarket US, 0.07 x p x (1-p) on Kalshi. The 2026 rebate is ignored.

**(a) Best price.** For each pair and each side, the saving is the Polymarket US cost minus the cheaper
venue's cost, fees included. It is averaged within a game, then over games, so a long-listed game counts once.
PASS: mean >= 0.30c a share and lower 95% bound (bootstrap over games) > 0.15c, on >= 200 games, last
3 hours before the start. It cannot be negative by construction, so only the size means anything, and a PASS
says "route a bet you already have a reason to make", never "make a bet".

**(b) Locked pairs.** One side on each venue for less than $1 after both fees, >= 10 shares displayed on
each leg, in two consecutive pairs (<= 90 s apart). PASS: >= 1 such episode per recorded day over >= 14 days,
last 3 hours before the start. One-pair gaps are counted apart. An episode that opened when only one venue's
quote moved is flagged: that is what a stale quote looks like.

For information only: by sport, by time to start (all recorded hours), (a) with >= 10 shares displayed and
with Kalshi's fee rounded up to the cent on a ten-share order.

Prior: (b) failed on 114 games on 2026-10-14 (ledger; best pre-game pair -1.4c), so it should fail again.
Data after 2026-12-23 00:00Z is not read. Nothing here places or prepares an order.

## Amendment 1 (2026-12-23, before any run)

Polymarket US's public book and bbo are cached copies: `cache-control: public, max-age=30`. On 8 live
markets read 5 times each on 2026-12-23, the copy's age had median 14 s / max 29 s (book) and 10.5 s / 24 s
(bbo). The database stores no quote age. So a gap seen on one row can be nothing but an old copy.

A second reading is printed beside the registered one, for information. **Both bars are unchanged.** It keeps
a gap only if a later consecutive pair still shows it with a US quote that was read again: changed (price or
size), or at least 30 s later. For (a) each pair counts the smaller of its saving and the next re-read pair's.
A PASS that this second reading does not support is reported as resting on old copies.
