# Ten days to live money (2026-12-10 → 2026-12-20)

The user's ask: profitable live trading within ten days. This plan is what
the evidence allows in that time.

**Companion plan:** `docs/GO_LIVE_PLAN_2026-12-10.md` (#140) holds the $1
maker test's day-by-day steps, venue (Polymarket US by default), stop rules
and day-10 checkpoint. This plan adds the profit arm (promotion hedges), the
outage alert and the Kalshi fixes. Where the two overlap, the maker test
follows #140.

## Where we are (2026-12-10)

- **The server has been unreachable since 2026-11-17.** The nightly
  telemetry job has failed at its first ssh contact every night since.
  The recorders, the sim, the daily update and the queue recorder are
  presumed stopped. The fill-model data (2026-10-20 .. 11-16) is on that
  disk.
- **No strategy has cleared the pre-live gate.** The research ledger holds
  20 pre-registered tests: 18 FAIL, 1 INCONCLUSIVE and 1 PASS. The PASS
  (touch-maker at the front of the queue) was corrected the next day by
  counting the queue in front.
- **The central-bank rule's forward record is negative.** It covers 6
  meetings and 12 rows: 10 paid and 2 lost (RBNZ Oct), −12.5% per row.
- **The book-lines forward record is negative so far.** Its primary rule
  stands at 7 of 100 trades, −18.6c.
- **The live $1 maker test never started.** The Kalshi keys were never
  entered.

Ten days of live trading cannot show an edge either way. Per-bet return SD
on 50c binaries is ~1.0, so even a 2% edge needs ~10,000 bets (PR #22).

## What changes

1. **Split money that is locked by arithmetic from money that bets on an
   edge.** Only the first can be expected to profit within ten days.
   Edge-dependent arms go live only at measurement size ($1 orders,
   bounded budgets), and nothing with a FAIL in the ledger gets funded.
2. **Promotion hedges are the profitable arm.** A sportsbook bonus bet
   (stake not returned) on team X, hedged by buying the other side on
   Kalshi or Polymarket US, locks the same dollar result whichever team
   wins. `sportsbot bonus-hedge` (this PR) ranks the hedges on today's
   slate and prices one order exactly. On 2026-12-10 a $100 bonus bet
   locked $54–65 on the best NBA/NHL candidates.
   - It is finite: one offer per identity per book.
   - It is operator-executed: the bot never logs into a sportsbook.
   - It is US-legal where the books are. Moneylines only: a draw breaks
     the lock.
3. **Close the open research instead of opening new tests.**
   - Read the fill-model verdict once on the data recorded so far, with
     an amendment noting the outage.
   - Leave the other forward records running.
4. **Make an outage impossible to miss.** A failed telemetry run now
   posts to Discord when `SPORTSBOT_DISCORD_WEBHOOK` is set as a
   repository secret. Three weeks of silence was the real failure here.

## Schedule

| day | who | step |
|---|---|---|
| 0 (12-10) | operator | Linode dashboard: is the box running? Boot or reboot it, then reply here; Claude re-runs telemetry to confirm. |
| 0 | operator | Merge #134 and this PR (Claude merges on "merge"). |
| 0–1 | operator | List the sportsbooks legal in your state that you have **never** taken an offer from, and each one's sign-up offer and terms. Fund Kalshi or Polymarket US with ~2.1× the bonus face you will hedge: a $100 bonus at +276 ties up $211 until the game settles. |
| 1–10 | operator, Claude | Per offer: `sportsbot bonus-hedge --bonus <face>` → pick a game → re-price with your book's exact odds (`--odds … --price …`) → place the book bet → hedge on the exchange **right away** → add a row to `docs/PERKS_LEDGER.md`. |
| 1 | operator | `bash /opt/sportsbot/deploy/keys.sh`, then `golive.sh`: the $1 maker test goes live. This is a measurement with an expected cost in the tens of dollars, not a profit arm. |
| 2 | Claude | Fill-model verdict: one read, pre-registered rule, ledger row. |
| 10 (12-20) | both | Review: locked hedge profit (known when placed), the maker test's fill share so far, and what any arm needs next. |

## What does not go live

The central-bank rule (negative forward record), every model arm (MLB and
tennis Elo, sharp line), weather (the book beats NWS on 40 of 42 dates),
book-lines (collecting, negative), and anything else with a FAIL.

## Guardrails

- **Hedging.** Always hedge the full N. Never leave a bonus bet
  unhedged to "let it ride": that turns locked money into a bet.
- **Offers.** One offer per identity per book: no multi-accounting, no
  referral self-dealing, no automated sign-ups. Read each book's terms.
  Some void or limit "bonus abuse", and a limited account is the normal
  end state of this arm.
- **Taxes.** Sportsbook and exchange winnings are taxable; the hedge does
  not change that. Keep the perks ledger as the record.
- **Losses.** Loss response only reduces risk (CLAUDE.md). Nothing here
  scales up after a loss.
- **Expectation.** What this arm makes is roughly 0.55–0.70 × the bonus
  face available to you, once. Repeatable profit still needs an edge we
  have not found. The maker test and the forward records keep looking.
