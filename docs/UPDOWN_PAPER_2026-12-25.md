# Polymarket US 5- and 15-minute coin test, on paper (T-1068, T-1069)

The user asked on 2026-12-24 for a Polymarket 5- and 15-minute strategy beside the Kalshi 15-minute one, and on
2026-12-25 to build and test the paper version. **It sends no order. There is no order route in the code.**

## The rule (Mandel's, registered before the first paper order)

`sportsbot/signals/updown_core.py` is an exact copy of `mandel/live/updown_core.py` (sha256 `12216bd5...0776`, pinned by
a test). A changed rule is a new registration, never an edit here.

BTC, ETH and SOL only. After three or more windows of one length that ended the same way, one contract rests on the
other side at that side's best bid. It is cancelled 40 s into a 5-minute window, or 120 s into a 15-minute one. A fill is
held to the end. A bid above the cap (0.5053 for 5 minutes, 0.5246 for 15) is written down but judges nothing.

- **Read once:** 5 minutes at 600 fills, 15 minutes at 300. Until then only counts are shown.
- **Pass:** the price 60 s after a fill is above what was paid (t 2.5 or more, both halves positive) and the settled
  result is above zero.
- A pass is a candidate for a minimum-size live test, which only the user can start. A fail parks it.
- Mandel's own prior is low: 0.12 for 5 minutes and 0.15 for 15.

## The host (`sportsbot/signals/updown_paper.py`)

| Question | Answer |
|---|---|
| Live prices and trades | One websocket connection carries both, with the box's Polymarket US key |
| The value that decides a run | The settlement index candle stamped one second before the boundary |
| Is that value right? | 12 of 12 equal to the published settlement on 2026-12-25; every order is checked again later |
| Wrong run found later | The order is dropped and counted (`bad_run`) |
| Hole in the trade record | `no_tape`, with the reason: late, refused or dropped subscription, a quiet connection, or a restart |
| Second check on the record | The venue's share counter rose but no trade arrived: `no_tape` |
| Trade with no taker side | Worked out both ways. The same answer stands, otherwise `no_tape` |
| 15-minute orders | Kalshi's best bid is stored at the same moment, with the one venue the order would go to |
| Public reads | One a second at most. A 429 ends them until the next five-minute mark |

About one print in six had no taker side in the box's sports record (8 of 50). The registration calls the test void when
over 10% of orders have no complete record, so that count is the first thing to look at.

## Running it

It is its own service (`sportsbot-updown`) with its own file (`data/updown_paper.sqlite`). A deploy starts it and never
touches a live unit. Without the key it exits cleanly.

    sudo -u sportsbot /opt/sportsbot/.venv/bin/sportsbot updown-paper --status     # counts only
    systemctl stop sportsbot-updown                                                # stop it (the next deploy starts it again)

The daily export writes the same counts to `updown_paper.txt`.

## Not tested before it ran on the box

The real websocket needs the key, which exists only on the box. The message formats come from the venue's documentation
and from the sports feeds that already read the same socket. The first messages of each kind are kept and shown by
`--status`, and so are the errors, the time to the first book and the delay of trades.

## What the first minutes on the box showed (2026-12-26)

- **Works:** the connection, live books (first one 0.01 s after asking) and trades (0.05 s behind the venue's own time).
- **Broken, then fixed:** a connection may hold 10 subscriptions ("max subscriptions per connection reached"), and the host
  asked for two per market. Now all books go in one request and all trades in another (up to 100 markets each), tries are
  10, 20 and 40 s apart, and a fresh connection is made between windows after every second boundary.
- The rule did not change. A market with no book was skipped, never guessed, so the first runs give few windows, not wrong ones.
- 197 of 2,918 trades (7%) had no taker side.
- **Second flaw, fixed the same day:** a market sends no book until its window opens, so the host asks for it again, and the
  venue answers "slug already subscribed". That was read as a refusal, which turned good orders into `no_tape`. It now counts as
  what it is: the first request stands. A market that was never accepted is still a refusal.

## Trades with no taker side (amendment of 2026-12-26, recorded by Mandel before any mark or result was seen)

Since the fix of 05:45:57Z, 5 of 22 orders at 15 minutes and 5 of 52 at 5 minutes were dropped because a trade that
decided the fill named no taker side. Dropping them would have voided the test. From this change on:

- Such an order keeps **both answers**: `a`, blank trades can fill us, and `b`, they cannot. Each has its own fill time, 60 s
  mark and settled result.
- The one read is made when an arm has its 600 or 300 fills under the reading with fewer. A pass needs every registered
  condition under both readings.
- Orders lost for any other reason still void the arm over 10%. Blank-side orders void it over 35%.
- Counting starts at 2026-12-26T05:45:57Z. The blank-side orders between then and this change kept their trades but not their
  books, so they are left out and counted.
- The status shows counts only, also when the fills are there. The read itself is a separate step.
- `updown_core.py` did not change.

The venue also sends a plain `side` beside the taker's intent. The host now counts how often the two agree
(`side_ORDER_SIDE_SELL_down` and so on). It decides nothing yet: if they always agree, the blank sides can be known.

## Kept with each order for a later test (it judges nothing here)

Asked for by Mandel after T-1091, T-1092 and T-1094 on international 5-minute books: the touch sizes each second from one
second before the order to its end, the run's index move, and the usual 5-minute move over the 288 before the run (empty
until the index record reaches back that far). A skip rule built on them would be a new registration.

## A second reading of the 5-minute orders (2026-12-28)

Each 5-minute order now also keeps the run of finished 15-minute windows it was placed in. `updown_combo.py` counts the ones placed
against both streaks as its own registered paper test (`docs/COIN_PATTERNS_2026-12-28.md`). Nothing in T-1068 changes.
