# Go-live plan: real money within 10 days (2026-12-10 → 2026-12-20)

Written and committed before any live order exists, so the day-10 reading
cannot be argued with afterwards. Companion to `docs/MAKER_TEST.md` (the
test design) and `docs/LIVE_PILOT_PLAN_2026-10-08.md` (the pilot's limits).

## What can and cannot be promised in 10 days

**Can:** real orders on a US-legal venue, at minimum size, behind every
safety the repo already has (two live switches, own database, kill switch,
daily loss stop, drawdown stop, post-only orders with venue-enforced expiry),
with a daily read-out of what the fills actually do.

**Cannot:** profit. Nothing in `docs/research_ledger.json` has passed. The
latest readings, as of the 2026-11-16 telemetry:

| candidate | evidence | status |
|---|---|---|
| Touch-maker (rest $1 at the best bid/ask) | +0.3 to +0.9c per fill **at the front of the queue**; a new order behind the queue filled 1.0% of the time and earned ≈ 0 (2026-10-19) | **the only arm whose open question needs live orders** |
| Book-lines #7 (DraftKings line vs Polymarket US, T-15 taker) | −26.65 ± 8.57c per trade, t −3.11, 12/100 trades | collecting; negative so far |
| Pre-match 7b (NO on US tennis longshots) | +1.31c, t 0.49, n 79/150 | pending |
| Tennis / MLB Elo models | lose to the price on both venues (Results 8, 9) | closed |
| Two-book lead-lag (taker) | gap too small to pay the spread | closed |
| Weather | the market beats NWS on 40 of 42 dates | closed for trading |
| Fed / G10 decision rule | first forward record: 12 rows, 2 lost, −12.5% per row | recorder only |

At $1 a side the best case (front-of-queue CLV on every fill) is cents a
day. Ten days of live trading can answer **one** question: what share of
the fills the tape says were available a real order actually gets. That
number decides whether the touch arm is ever worth more than $1. Sizing up
before it exists would be a bet on the front-of-queue upper bound, which
Result 15 addendum 3 already showed does not survive the queue.

## The exception: money locked by arithmetic (promotion hedges)

A sportsbook bonus bet whose stake is not returned, placed on team X, can
be hedged by buying the other side on Kalshi or Polymarket US. Buy
N = B·(d−1) contracts for a bonus of face B at decimal odds d. The pair
then pays the same whichever team wins: N·(1−q) minus the exchange fee at
hedge price q. `sportsbot bonus-hedge --bonus 100` ranks upcoming
NBA/NHL/NFL/MLB games by that locked amount, using DraftKings via ESPN
against both venues' asks. With `--odds … --price … --venue …` it prices
one pair exactly before placing.

- **It is not an edge.** It is finite: one offer per identity per book.
  It is operator-executed: the bot never touches a sportsbook. It does not
  need the maker test's answer.
- **What it converts.** About 55–70% of bonus face on underdog bonus bets;
  the first live scan, 2026-12-10, showed $54–65 locked per $100.
- **What it ties up.** About 2× the face value on the exchange, until
  settlement.
- **The rules.**
  - Always hedge the full N, immediately.
  - Moneylines only (a draw breaks the lock).
  - Read each book's terms first; a limited account is the normal end
    state.
  - One row per pair in `docs/PERKS_LEDGER.md`.

## What changes in the process

1. **The box comes first.** Its telemetry has been silent since
   2026-11-16T19:35Z. Every live step runs on the box, so the first job is
   to find out why (export timer, update timer, or the host).
2. **The daily check-in becomes a live read-out.** It stops running a
   sandbox paper cycle, the weather cohort, the two-book log and the tennis
   caches every day. Those answer closed questions, and the sandbox has lost
   its state twice. It reads the box's telemetry instead: preflight, tape
   health, live fills, fill share, markout and the loss limits. The research
   recorders keep running on the box, and their numbers come in the Monday
   block.
3. **Staleness is a failure.** Telemetry older than 36 h is reported as the
   first line of every check-in, not a footnote.
4. **The venue is a setting, not a hand edit.** `keys.sh` now asks for the
   venue and writes `exchange:` into the local config (2026-12-10). The
   runbook used to say "also set `exchange: polymarket_us` by hand", from a
   phone with no editor.
5. **One test runs live, and nothing else does.** Book-lines, pre-match,
   queue, fresh-wallet, weather and Fed stay data-only until their own
   pre-registered bars pass.

## The 10 days

| day | date | who | step | done when |
|---|---|---|---|---|
| 0 | Dec 10 | operator | Box health: it pushed nothing from Nov 16 until it was restored from an image on Dec 10 | telemetry fresh (**done**: export 2026-12-10T01:59Z, deployed 27cbed9, 11 units running) |
| 0 | Dec 10 | operator | **Remove the units the image brought back:** `sportsbot-maker.service` (an old live maker unit: `SPORTSBOT_LIVE=1` on the maker config, started without `golive.sh`) and `sportsbot.service`'s paper loop on the sim database. Do this before `keys.sh` | `systemctl list-units 'sportsbot*'` shows neither |
| 0–2 | Dec 10–12 | operator | Decide the queue study's broken window (below) | decision written down |
| 0 | Dec 10 | Claude | This plan; venue fix in `keys.sh`/`golive.sh`; preflight probe of a live Polymarket US config (only the operator's steps fail) | merged |
| 1 | Dec 11 | operator | Polymarket US account + API key (polymarket.us/developer); fund a dedicated account with only what may be lost; `bash deploy/keys.sh` (venue `polymarket_us`, deposit) | doctor shows only the US tape and live-gate items |
| 1–2 | Dec 11–12 | box | `sportsbot-ustape` records the US tape for a few hours of games | `us-tape --verify` ends `OK` |
| 2 | Dec 12 | operator | Kill-switch drill (below); doctor on `config/maker_test.local.yaml` with no FAIL | drill passes |
| 3 | Dec 13 | operator | `bash deploy/golive.sh`, type `LIVE`; hand-check the first order | first order correct on all three points |
| 3–10 | Dec 13–20 | Claude daily | Read-out from telemetry; stop rules below | — |
| 10 | Dec 20 | both | Checkpoint against the rules below | written to the ledger |

**The queue study's window is broken.** `docs/QUEUE_FILL_MODEL_PREREG_2026-10-20.md`
fixed a 30-day test window from the first recorded day (2026-10-20): days
0–29, through 2026-11-18. The host shut down at 2026-11-17 17:47Z (box
journal), so days 0–27 are complete, day 28 is partial, and day 29 was
never recorded. (An earlier version of this plan said the last sample was
2026-11-16 19:34Z. That was the last telemetry export, not the recorder.) The
pre-registration does not say what happens to a window with a hole in it,
so reading the verdict now would be a choice made after the fact. That
choice is the operator's, and it is written down before the script runs:
(a) score days 0–28 as recorded, as an amendment that says so; or
(b) treat the window as void and restart a fresh 30 days once the box is
back.
Either way it does not block the live test, which posts every join at $1
regardless (a PASS would only narrow which joins it posts).

**Kill-switch drill (day 2):** with the live config in place, run
`touch /opt/sportsbot/data/KILL_SWITCH`, then one cycle. Confirm nothing is
posted, any resting order is cancelled, and the log says `manual halt`.
Then remove the file; it is not latched. This is the manual off-switch
and is never skipped (`pre-live-gate` check 5). Until 2026-12-10 sportsbot
did not read this file at all (only the engine suite did), so the drill
would have passed with the bot still trading. It is read every cycle now.

**Pinned code; `golive.sh` is the only way in.** `golive.sh` records the
commit it approves (`SPORTSBOT_LIVE_COMMIT`). Since 2026-12-10 live trading
requires that pin. Any process with `SPORTSBOT_LIVE=1` that did not come
through `golive.sh`, such as the old `sportsbot-maker` unit the restored
image brought back, trades paper and alerts `LIVE REFUSED`. If the daily update moves the checkout and the
live unit then restarts (crash, reboot), it trades **paper** and alerts
`LIVE REFUSED` until the operator reads the change and re-runs `golive.sh`.
The doctor's `live.commit_pin` check shows the state.

**First-order hand check (day 3):**
1. The order is in YES terms: a NO at 0.40 is sent as a short at 0.60.
2. It is post-only (`participateDontInitiate: true`).
3. It carries a `goodTillTime` one TTL-plus-a-minute ahead.

Any one wrong: `bash deploy/golive.sh stop` and fix before the next order.

## Money

The account holds only what the operator states, in their own words, they
accept losing (`pre-live-gate` check 7). Tens of dollars is enough; $50–100
is the design point. On a $60 deposit the config's fraction limits bind:

- **Daily stop:** 10% = $6 realised loss stops the day.
- **Kill switch:** 25% drawdown = $15 latches it; only a manual reset
  clears it.
- **Learning budget:** $30 at risk at once across the three touch arms, and
  each sport capped at 20% of the bankroll.
- **Weekly stop:** a $15 seven-day loss pauses the arms.
- **Stake:** $1 per order, at most $4 of cost basis per market.

## Day-10 rules (pre-registered)

The test itself (`docs/MAKER_TEST.md`) runs to 200 fills or 30 days. Day 10
is a checkpoint, not its verdict, and cannot promote anything.

**Stop at once** (`golive.sh stop`, written to the ledger) if any of these happen:
- the kill switch trips;
- any order is sent that is not post-only, not in YES terms, or rests past
  its `goodTillTime`;
- any fill is booked that the venue does not show, or the reverse;
- the mean markout at +60 s is below −2c on at least 20 fills (the orders
  are being picked off).

**Continue at $1** if none of the above: the read-out keeps running to the
test's own end.

**Never in this window:** more than $1 a side, a second live arm, any taker
order, or any arm whose ledger row is FAIL. Scaling waits for the test's
own bar: ≥ 200 graded fills, CLV interval lower bound above zero, and fill
share × Result 15's CLV clearing the maker fee.

## Commands (operator, on the box, from `/opt/sportsbot`)

All already in the repository; nothing here is new code.

- `bash deploy/keys.sh`: keys, venue, deposit, local config, learning budget, preflight
- `sudo -u sportsbot .venv/bin/sportsbot us-tape --status` and `--verify`
- `sudo -u sportsbot .venv/bin/sportsbot doctor -c config/maker_test.local.yaml`
- `bash deploy/golive.sh`, and `bash deploy/golive.sh stop`
- `sudo -u sportsbot .venv/bin/sportsbot maker-report -c config/maker_test.local.yaml --mode live`

## Incident, 2026-12-10: a leftover live unit tried to trade on Kalshi

**What ran.** The box was restored from an image on 2026-12-10 (booted
01:20:39Z, rebooted 01:53:51Z). The image brought back
`sportsbot-maker.service`, an old live maker unit:
- `Environment=SPORTSBOT_LIVE=1`, running
  `sportsbot run -c /opt/sportsbot/config/maker_test.local.yaml`;
- that config read `mode: live`, `exchange: kalshi`;
- `allocation.local.yaml` had a $30 learning budget;
- `.env` held a Kalshi key.

It started without `golive.sh`, on code that predated the commit pin, so
it was armed to trade real money.

**What it did.** `data/maker_test.sqlite` holds 3 order rows, all
`rejected`, from 01:21:00Z to 01:24:58Z (first boot only), and no bets.
No order row exists from the second boot. Its last visible cycles
(07:23–07:27Z) posted nothing. These figures come from the operator's
read-only counts, relayed by the parent research session.

**What could have rejected them.** Two code paths set `rejected`:
1. a local refusal before sending: `raw.error` = "venue expiry would
   outlive the pre-game window". Nothing reached Kalshi.
2. Kalshi or the transport: `raw.error` holds the exception text.
   - A Kalshi 4xx is a refusal, and nothing rests.
   - A timeout or 5xx is ambiguous: Kalshi may have accepted the order.
     Every order carried `post_only` and an `expiration_time` 240 s out,
     so an accepted one was gone by ~01:29Z whatever the cancel route
     does.

**Confirmed cause (operator's paste, relayed 08:00Z).** All 3 rows are
`KXNHLGAME-26DEC09SJLA-LA`, YES 1.61 @ 0.62, with
`raw.error` = "Ed25519PrivateKey.sign() takes 1 positional arguments but 3
were given". The Kalshi key in `.env` is Ed25519, and the deployed client
signs RSA-PSS only, so each order failed while it was being signed. **No
request reached Kalshi; nothing could rest or fill.** The only thing that
stopped it was a key-type mismatch, not a safeguard. The safeguards are
the pin and the unit's removal below. Note that PR #134 (open, from
another session) adds Ed25519 signing, which would remove that accident;
with the pin that no longer matters.

**Closed by.**
- The operator removed the unit, which is now inactive with its unit file
  deleted, and disabled `sportsbot.service`.
- PR #141 made the `data/KILL_SWITCH` file a real halt.
- PR #142 made live trading require `golive.sh`'s commit pin, now
  deployed (server HEAD 9795463). Any unit that sets `SPORTSBOT_LIVE=1`
  without the pin, on any boot, trades paper and alerts `LIVE REFUSED`.
  No other unit on the box carries a golive drop-in: `sportsbot.service`
  ran the default paper config on both boots.

**No window before LIVE.** `config/maker_test.local.yaml` on the box still
reads `mode: live`, `exchange: kalshi`, and `.env` still holds the Ed25519
Kalshi key. Neither can trade:
- no remaining unit sets `SPORTSBOT_LIVE=1` on that config;
- since PR #142 even one that did would need `golive.sh`'s pin, which only
  the typed `LIVE` confirmation writes.

`keys.sh` with venue `polymarket_us` rewrites `exchange:` in the same
file. Removing the unused Kalshi key from `.env` is optional tidying, not
a safeguard.

**Lesson.** A box restored from an image runs whatever units the image
held, before any review. After any restore, list the units before
anything else (`systemctl list-units 'sportsbot*'`); `services.txt` in
the telemetry now lists them too.

## Checkpoint, 2026-12-20: the window closed without live orders

Read on 2026-12-21 at 01:33Z from a fresh telemetry export. The day-10
check-in was due at 20:30Z on Dec 20 and ran five hours late, after the
session's worker restarted. Nothing is backfilled.

**State.**
- **Not live.** The maker book has posted 0 orders. The kill switch is
  clear.
- **No US tape yet.** The box reports `no tape at
  /opt/sportsbot/data/us_tape.sqlite`.
- **Units.** Exactly the nine data and paper units are running: board,
  boardserve, booklines, freshwatch, lip, prematch, queuelog, sim and
  weather-snapshot. There is no `sportsbot-ustape`, no `sportsbot`, and
  no leftover unit.
- **Code.** The server is at 181ec71 and the daily update ran OK at
  14:17Z.
- **Merges since then.** Main has since merged #149 (Kalshi fee
  multipliers by date) and #153 (BoC rate reference). Neither touches the
  Polymarket US path. The daily update deploys them, and no live pin
  exists yet to invalidate.

**Why.** The operator's steps from day 1 on are outstanding:
1. A Polymarket US API key and a funded dedicated account.
2. The maximum loss, stated in the operator's own words.
3. `bash deploy/keys.sh` with venue `polymarket_us`.
4. An hour of games on the US tape, then `us-tape --verify` ending `OK`.
5. The kill-switch drill and a doctor run with no FAIL.
6. `bash deploy/golive.sh`, typing `LIVE`, then the first-order hand check.

None of these is a code blocker. Nothing failed, so nothing is promoted
or demoted, and no stop rule applies because no order was sent. The
research ledger gets no row, because no test ran and there is nothing to
grade.

**Done in the window.**
- This plan (PRs #140–#144).
- The `data/KILL_SWITCH` file is a real halt, read every cycle (#141).
- Live trading requires `golive.sh`'s commit pin, `SPORTSBOT_LIVE_COMMIT`
  (#142). Without it a live unit trades paper and alerts `LIVE REFUSED`.
- `keys.sh` asks for the venue and writes it into the config.
- The daily update deploys only green main (#146).
- The queue window decision, option (a) (#145), and its verdict:
  Result 29, PASS as printed (#150). The PASS is a proposal only and is
  not adopted before live.
- Per-host HTTP status counts in telemetry (#152).
- An API smoke test on 8e22dc9 (Dec 16).
- Kalshi accepts Ed25519 keys (#134, another session). The pin above,
  not a key-type accident, keeps a leftover unit from trading.

**Box traffic over 24 h.**
- All Polymarket hosts returned only 200s:
  - US gateway: 97,000 from queuelog and 14,005 from prematch;
  - CLOB: 48,330;
  - data-api: 4,554;
  - Gamma: 449.
- Kalshi returned 429s at:
  - 0.5% for queuelog (252 of 51,951);
  - 4.7% for prematch (100 of 2,116).
- Prematch skips a throttled read and retries it on the next pass, so its
  429s cost samples, not correctness. Watch the 4.7%. If it persists, it
  means the two recorders share Kalshi's per-IP token budget (measured
  Dec 16: a 600-token limit, 50 tokens per `/markets/trades` call).

**Caveat from a peer session, checked here.** The "Polymarket's book
follows Kalshi's" result (t 5.3, the reinstated maker experiment) was
measured on the international CLOB: `twobook.py` reads it through
`PolymarketClient`. The only Polymarket US measurement is
`docs/PMUS_KALSHI_RESULT_2026-10-14.md`, from a quiet pre-game hour. It
found each book closing 1–2% of the gap over 3 minutes. The follow is
venue- and session-specific. It supports nothing on Polymarket US until a
test there in active sessions shows it. This does not affect the touch
test, which takes no Kalshi input.

**Next.** The steps are unchanged and the date slips with no new
deadline. The limits stay at $1 per order, $4 per market and $30 at risk.
The test still runs to 200 fills or 30 days from its first order, and the
day-10 rules above apply counting from that first order.

## 2026-12-21: live, then stopped on a fill mismatch

**Go-live.** The operator ran `deploy/golive.sh` at 05:27:43Z on commit
4e4880a. The runner logged "LIVE: armed". The operator's stated maximum
loss for this test: "accept up to 97". The first $1 orders went out on
NHL games that afternoon. They were post-only, joined the best bid, and
expired 120 s after posting (venue `goodTillTime`, confirmed: each order
left the book by itself). At 18:34Z the operator re-armed on fcef775. The
diff since 4e4880a touched no trading-loop code.

**Stop rule hit.** 384 orders had been posted by 18:14Z. The bot's
book showed 0 fills. The venue showed four positions:
- Blue Jackets–Flyers NO 2.04 at 0.49
- Blues–Panthers YES 6.6 at 0.351
- Utah–Vancouver NO 7.4 at 0.27
- Capitals–Leafs NO 2.38 at 0.42

That is about $6.32 at cost. "A fill the venue shows that the bot did not
book" is a stop rule. The operator ran `golive.sh stop` at 19:43Z; the
runner cancelled its 5 resting orders. Nothing was left resting. The
positions were left to settle (selling them would cross the spread).

**Cause.** `PolymarketUSClient` had no `get_order`. When an order left
the book, the executor asked for its final fill. With no way to read
one, it recorded every such order as expired with 0 filled, so the risk
limits never saw the exposure. Tests passed because the executor's fake
venue had `get_order` and the real client did not. Pre-live check 4 in
`docs/POLYMARKET_US_CLIENT_2026-10-09.md` (fill read-back) would have
caught it. A second finding: the venue's position `avgPx` is the held
side's own price, so the client's NO conversion was inverted. That is
display only; no trading path reads it.

**Fix.**
- `get_order` added (`GET /v1/order/{id}`, `cumQuantity`).
- A test that every live client has it.
- A regression test that a Polymarket US order filling and leaving the
  book is booked. It fails on the old code.
- `sportsbot recover-fills --since ... [--apply]`. It reads the venue
  only and books today's missed fills into the live book. Run it first
  without `--apply`: its per-market totals must equal the venue's
  positions above. That check is the read-back's first live test.

**Before re-arming:**
1. The `recover-fills` totals match the venue.
2. The fills are applied.
3. The operator reads the diff and runs `golive.sh`.

Limits are unchanged. The day-10 count starts from the first live order,
2026-12-21.

## 2026-12-22: stake ladder and the $10 underdog bucket (operator's request)

The operator asked for sizes from $0.25 to $8 that scale up as certainty
grows and down as it fades, plus a $10 bucket of $0.25–0.50 bets on
underdogs under 35% and on combos.

**What shipped.**

- **Stake ladder** (`sportsbot/bot/ladder.py`). Order size follows the
  arm's *measured* closing-line value on its own real fills. It never
  follows a model's confidence in one bet, because that sizing rule
  failed on 2026-12-21: return falls as the model-price gap grows
  (`docs/EDGE_BUCKETS_2026-12-21.md`).
  - Size stays at the arm's base until 200 CLV-graded fills. It then
    rises through $2, $3, $5, $6, $7 and $8 at 200, 300, 400, 500, 650
    and 800 fills, provided the CLV 95% lower bound is above zero and
    realised PnL is not negative.
  - It steps down one level when the lower bound, or the mean of the
    last 200 fills, falls to zero or below. It switches off when mean
    CLV is zero or below.
  - A stepped-down or switched-off arm quotes only the side that shrinks
    what it holds. It does so with a maker order, never by crossing.
  - The per-market cap scales with the stake but stays within
    `bankroll.max_fraction_per_market`. Budgets and every config cap
    still bind.
  - At 12 fills the touch arm is at its $1 base, so nothing about the
    live test's sizing changes before its own 200-fill end.
- **Underdog bucket** (`underdog:` block, arm `<sport>/underdog/maker`).
  It places the same join-the-touch maker order, only on the side whose
  own price is under 0.35, at $0.50 (at most $1 per market). Its budget is
  fixed at $5 NHL plus $5 NFL (`budget_usd` in `allocation.local.yaml`),
  separate from the touch arm's $30 learning budget.
  - The basis is Result 15's maker edge, which was measured on every
    pre-start print.
  - Taker underdog buying is a measured loss (Results 6 and 21, ledger
    2026-10-12) and is never done.
  - Its fills sit outside the touch test's maker report:
    `sportsbot maker-report --signal underdog` reads them alone.
- **Combos: not built.** The ledger's 2026-10-14 row finds Kalshi combo
  buyers fairly priced: 15,224 settled, YES settled 20.1% at a 19.5c
  price, NO side −3.7% net. There is no edge on either side to fund.

**Turning it on (box).** Pull the code with `systemctl start
sportsbot-update`, run `bash deploy/enable_ladder_underdog.sh`, then
re-run `bash deploy/golive.sh` at the new commit. The live loss bound
rises by the bucket's $10: $30 touch plus $10 underdog at risk, inside
the operator's $97.

**Live from 2026-12-22 04:40Z at e96543e.** The operator raised the daily
stop from $10 to $20 (`risk.daily_loss_limit: 20.0`, `daily_loss_fraction:
0.20` in the local config, confirmed on the box). Limits now: at most $40
at risk at once, a $20 daily stop, and the $25 drawdown kill switch. All
three sit inside the operator's $97.
