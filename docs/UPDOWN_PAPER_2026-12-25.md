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
