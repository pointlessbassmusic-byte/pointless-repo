# Live readiness: Kalshi, 2026-12-10

Nothing is armed. This note records what stands between the repo and
a live Kalshi order today. Plan context: `docs/GO_LIVE_PLAN_2026-12-10.md` (#140).
The maker test's default venue is Polymarket US (`docs/GO_LIVE_PLAN_2026-12-10.md`,
#140: makers pay nothing there). This note covers the Kalshi path, which
`keys.sh` selects when you choose it.

## Which live path

| config | what it trades live | eligible? |
|---|---|---|
| `config/maker_test.local.yaml` via `deploy/golive.sh` | the $1 touch-maker on MLB/NHL/NFL, through a $30 learning budget | **Yes, as a measurement** (fill share and CLV per fill; `docs/MAKER_TEST.md`). Expected cost: tens of dollars. |
| `config/pilot.yaml` (`docs/LIVE_PILOT_PLAN_2026-10-08.md`) | model and sharp-line arms | **No.** Every arm it would fund is FAIL in the research ledger (model vs market, sharp line). Its allocation file funds nothing (`weight: null`, `learn: false`, budget 0), so it would fail closed and place no orders. Leave it off. |

## Doctor on live-mode copies (this container, no keys, 2026-12-10)

Both configs give `overall: FAIL` for the same three rows:
- `secrets.KALSHI_API_KEY_ID` FAIL;
- `secrets.KALSHI_PRIVATE_KEY_PATH` FAIL;
- `net.kalshi_auth` FAIL (no signed request possible).

There are also WARNs for a database not yet created, missing ratings files and
`KALSHI_ENV` not set to prod. Every FAIL is an operator step below.
`keys.sh` sets `KALSHI_ENV=prod`.

## API drift since November (checked against live prod and the docs today)

- **Fixed: cancels were broken.** Kalshi removed `DELETE
  /portfolio/orders/{id}` (410 Gone). Cancels now go to `DELETE
  /portfolio/events/orders/{id}?market_ticker=…`, and the ticker is required
  to find the order's shard. The maker test cancels and re-posts resting
  orders all the time, and cancels everything at shutdown. Live, every one
  of those cancels would have failed and left orders resting into the game.
  Regression tests: `tests/test_kalshi_client.py`.
- **Changed: Ed25519 keys work now.** Kalshi accepts them since 2026-09-24,
  and the client signs with either RSA or Ed25519. `doctor`, `keys.sh` and
  `apply_keys.sh` accept both. The Ed25519 key made in October may work if
  it is still active on Kalshi.
- **Unchanged.** Create Order V2 is unchanged (path, bid/ask, fixed-point
  `count`, dollar `price`, `time_in_force`, `post_only`, `expiration_time`
  in seconds, and the required `self_trade_prevention_type`). Market
  discovery (40 NHL, 30 NBA, 31 NFL game markets, all with starts and
  paired opponents), order books (`orderbook_fp`), trades and series fees
  read correctly.

## Executor: a fill before a cancel (both venues), fixed

A fill that landed between a cycle's reconcile and a successful cancel
(TTL expiry or shutdown) was never booked. The order was marked canceled
and dropped, so the venue held a position the book did not know. #140's
stop rule (a venue-versus-book fill mismatch) would have stopped the test
on its first such fill. A cancelled live order now stays tracked until
reconcile reads its final fill. A shutdown cancel books what the venue
reports at once, and restore re-reads it without cancelling again. There
are regression tests for both paths (`tests/test_restart_safety.py`).

## Polymarket US (the maker test's default venue), checked against its docs the same day

- **Unchanged.** Create order (`POST /v1/orders`), cancel
  (`POST /v1/order/{id}/cancel` with `marketSlug`), get order, open
  orders and Ed25519 signing all match. No endpoint our client uses is
  deprecated or removed.
- **Fixed: no fill reports at placement.** The create response lists
  executions (fills, a post-only rejection) only "if synchronous
  execution was requested". The client now sends
  `synchronousExecution: true`; before, a rejected maker order read as
  OPEN until the next reconcile.
- **Fixed: rounded positions.** Positions read `netPositionDecimal`
  first. `netPosition` is deprecated and whole-contract, so it misstates
  fractional $1 positions.
- **Fees, conservative as modelled.**
  - Makers pay no fee on single-game markets, and the rebate starts only
    at Tier 2 (≥ $10M a month).
  - The 0.0695 taker coefficient matches.
  - Two published discounts are ignored, which only makes our fee figures
    higher than reality: a 70% taker rebate for API traders through
    Dec 31, and the docs' lack of the 0.10 table-tennis coefficient we
    charge.
- **Watch: a newer order API.** Orders v2 (`POST /v2/orders`, Nov 25)
  exists alongside v1 and has no removal date. If v1 is ever retired,
  the client moves.

## Pre-live-gate checklist, item by item (the maker test)

| # | check | today | evidence / next step |
|---|---|---|---|
| 1 | dry-run history ≥ 7 days | PASS | The paper sim ran the touch arm for weeks (572 bets by 2026-11-08); the live-shaped config ran end to end unarmed on 2026-10-26. |
| 2 | beats the market | **FAIL as an edge** | Front-of-queue CLV is positive, but queue-counted it is ≈ 0 (ledger 2026-10-15 / 10-19). That is why this is a $1 measurement and not a funded arm. |
| 3 | settlements populated | PASS (by code) | `run` settles open positions every cycle. The live database starts empty. |
| 4 | risk config sane | PASS, pending your confirmation | $10 daily loss stop, kill at $25 drawdown, $30 learning budget, $15 weekly loss stop, 20% per-sport cap. |
| 5 | kill switch tested | **OPEN** | Needs the server: `touch /opt/sportsbot/data/KILL_SWITCH`, run one cycle, see it blocked, remove the file. |
| 6 | credentials scoped | **OPEN** | Keys go into `.env` via `keys.sh` only, never into config or chat. |
| 7 | bankroll confirmation | **OPEN** | You state, in your own words, the most you accept losing on this test. |
| 8 | weather signals | N/A | Weather is excluded from trading. |

## Operator steps still open, in order

1. Bring the box back: `docs/BOX_RECOVERY_2026-12.md`.
2. Merge PR #134, which carries the cancel fix. Without it, live cancels fail.
3. On the box, `systemctl start sportsbot-update`. Then check that
   `update_status.json` says ok.
4. Fund Kalshi with what the test may lose (the $1 test needs well under
   $100).
5. `bash /opt/sportsbot/deploy/keys.sh`: Key ID, private key (RSA or
   Ed25519), deposit. It ends with the doctor; nothing may say FAIL.
6. State your maximum acceptable loss for the test (check 7).
7. Kill-switch drill (check 5).
8. `bash /opt/sportsbot/deploy/golive.sh`: it re-runs the doctor and asks
   you to type `LIVE`. Stop any time with
   `bash /opt/sportsbot/deploy/golive.sh stop`.
