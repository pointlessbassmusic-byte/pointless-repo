# Settlement lag on US-legal venues — pre-registration (2026-12-21)

Written 2026-12-21 ~23:48Z, **before** the recorder is started and before any
of tonight's games has ended. Read-only public endpoints, no keys, no orders.
Data only: nothing here is wired into any trading path.

## Question

After a game is over (ESPN's public scoreboard says final), does the decided
winner's YES still trade below $1 (equivalently the loser's YES above $0) on
**Kalshi** and on **Polymarket US**, for how long, and with how much displayed
size? If it does, a taker buying the winner earns about `1 − ask − fee` per
contract, with dispute / resolution-error risk and capital locked until
settlement. Structurally this is not a forecast edge (CLAUDE.md: priced
markets are efficient) but a question of whether the venues stop trading, or
the book clears, before a public "final" can be acted on.

## Scope (one night, a first look)

- Leagues: NBA, NHL, NFL games starting 2026-12-22 00:00Z–03:30Z (10 NBA,
  4 NHL, Monday Night Football NE @ KC 01:15Z). The NHL WSH @ TOR game that
  ended ~21:35Z before this document existed is **excluded** from the
  measure (it was seen while designing the recorder: Kalshi closed
  21:33:28Z, Polymarket US event `finishedTimestamp` 21:35:41Z, last
  Polymarket US print 0.99 at 21:37:22Z, book empty and `MARKET_STATE_EXPIRED`
  afterwards). It may be mentioned as context only.
- Venues:
  - Kalshi public API (`api.elections.kalshi.com/trade-api/v2`), series
    `KXNBAGAME`, `KXNHLGAME`, `KXNFLGAME`: one market per team, YES = "that
    team wins". Fee type `quadratic_with_maker_fees`, multiplier 1 on all
    three (read 2026-12-21). Rules: "This market will close and expire after
    a winner is declared", `settlement_timer_seconds` 45.
  - Polymarket US public gateway (`gateway.polymarket.us`): one moneyline
    market per game, prices in YES (= long = `outcomes[0]`) terms.
- Matching: Kalshi market ticker team code and Polymarket US side team
  names / abbreviations are mapped to the canonical names in
  `sportsbot/data/teams.py` (table copied into the recorder, since
  kalshi-engine never imports sportsbot); ESPN teams map the same way. Any
  ambiguity or failed mapping -> the game is skipped on that venue.

## What is recorded (every ~15 s)

- ESPN scoreboards (NBA/NHL/NFL): state, period, clock, scores, `winner`
  flags, `completed`. A game enters the "hot" set once it is in its last
  regulation period (NBA Q4, NHL P3, NFL Q4) or later, and leaves it 30 min
  after ESPN final, or once both venues show trading halted and settled.
- For each hot game:
  - Kalshi `/events/{event_ticker}?with_nested_markets=true` (market status,
    result, top of book with sizes) and `/markets/{ticker}/orderbook` for
    both team markets (full depth). Kalshi's book lists YES bids and NO bids;
    **a YES ask is 1 − best NO bid**, with the NO bid's size.
  - Polymarket US `/v1/markets/{slug}/book` (bids/offers in YES terms + book
    `state`). If the winner is the long side, the winner's ask is the best
    offer; if the winner is the short side, the winner's ask is
    **1 − best YES bid** with that bid's size.
- After final: Kalshi `result` / `status` and Polymarket US
  `/v1/markets/{slug}/settlement` until settled or 06:45Z.
- Raw JSON is kept per poll so any frame question can be re-checked.
- Post hoc (descriptive, not part of the bar; added 2026-12-21 ~23:51Z,
  before any game started): Kalshi's public prints (`/markets/trades`) for
  both markets of each decided game from `t0 − 15 min` to `t0 + 60 min`,
  converted to the winner's frame (a loser-market print at YES p is the
  winner at 1 − p), to show whether anything actually executed after `t0`.
  Polymarket US has no public tape; its `/bbo` `sharesTraded` counter is
  recorded each poll instead.

## Decision moments

`t0` = the timestamp of the **first recorder poll** at which ESPN reports the
game `completed` (`status.type.completed` true / state `post`). Measured at
the first book snapshot at or after `t0 + 0 s`, `t0 + 30 s` (primary),
`t0 + 2 min`, `t0 + 10 min` (a snapshot is used only if it was taken within
45 s after the target moment; otherwise that moment is "missing" for the
game, never filled from an earlier or later poll).

ESPN's own lag relative to the real final whistle is part of what is being
measured: the measure is what a taker reading a public feed could do.

## Measure

Per venue, game and moment:

- `winner_ask`: best ask to buy the ESPN winner (YES terms for that team) and
  its displayed size in contracts and dollars (`ask × size`).
- `loser_bid`: best bid for the ESPN loser's YES with size (on Kalshi a
  separate book; on Polymarket US it is `1 − winner_ask` by construction).
- On Kalshi the cheaper of the two routes to "own the winner" (winner YES at
  its ask, or loser NO at `1 − loser YES bid`) is also recorded; the primary
  number is the winner YES ask.
- `open`: trading is still open — Kalshi market `status == "active"` and a
  non-empty book; Polymarket US book `state == MARKET_STATE_OPEN` and a
  non-empty book.
- Net per contract for a taker buying the winner at `winner_ask`:
  - Kalshi: `1 − ask − ceil_cent(0.07 · C · ask · (1 − ask)) / C`, with
    `C = min(displayed contracts at the best level, 1000)` (fee ceil-to-cent
    per order, as in `sportsbot/exchanges/kalshi.py` `kalshi_taker_fee`).
  - Polymarket US: `1 − ask − 0.0695 · ask · (1 − ask)` (API taker rate,
    CLAUDE.md; no rounding).
- Time trading halts: first poll at which the venue is not `open` (Kalshi
  status leaves `active` or its book empties; Polymarket US state leaves
  `MARKET_STATE_OPEN` or its book empties), plus Kalshi's `close_time` and
  Polymarket US's event `finishedTimestamp` when available, each relative to
  `t0`.
- Settlement vs ESPN: any market whose settlement disagrees with the ESPN
  winner (Kalshi `result`; Polymarket US `settlement` 1 = long side won) is
  listed individually. A tie (NFL) is excluded from the winner measure and
  reported separately.

## Bar (fixed now, not tuned after looking)

A game **qualifies** on a venue if, at `t0 + 30 s`, trading is open, the
winner's ask is ≤ 0.98, the displayed size at that ask is ≥ $10, and the net
per contract after the taker fee is ≥ $0.01.

The bar for "worth a pre-registered multi-night forward record" is the one a
multi-night record would itself have to clear (≥ 20 qualifying decided
games). Tonight has at most 15 games, so one night can only point:

- **PASS (worth a forward record):** on at least one venue, ≥ 8 qualifying
  games **and** ≥ 50% of the games observed at `t0 + 30 s` on that venue
  qualify — a pace that reaches ≥ 20 in three nights.
- **FAIL:** on every venue with ≥ 10 games observed at `t0 + 30 s`, ≤ 2
  games qualify (the window is rare or closed), and no venue is
  INCONCLUSIVE by the next rule.
- **INCONCLUSIVE:** anything else, including any venue with < 10 games
  observed at `t0 + 30 s` (it then gets no verdict of its own).

Reported regardless of verdict: per venue, games observed; the share with a
winner ask ≤ 0.99 / 0.98 / 0.97 at `t0` + 0 s / 30 s / 2 min / 10 min; size;
net per contract; halt time relative to `t0`; settlement disagreements. One
night is a first look: even a PASS only earns a separately registered
multi-night forward record with fills priced at the ask, never a trade.

Any change to the above after the first game ends is recorded below as a
dated amendment with its reason.

## Amendments

- **2026-12-22 02:06Z, before any game in scope had ended** (method, not the
  bar): Kalshi returned 429s at ~12 requests/minute from this sandbox
  (01:59-02:03Z). To keep the post-final measurement alive, Kalshi's top of
  book now comes from the `/events/{event}` payload (`yes_bid_dollars` /
  `yes_ask_dollars` with `yes_bid_size_fp` / `yes_ask_size_fp`, one call per
  game per poll; bid 0.00 / ask 1.00 with size 0 = no quote), and the full
  `/markets/{ticker}/orderbook` is read at most once a minute per game
  (pre-final games: event payload only, once a minute). Rows record which
  source they came from. The Polymarket US side is unchanged.
- **2026-12-22 02:27Z** (operational): Kalshi still 429'd on bursts, so the
  recorder spaces Kalshi calls ≥ 0.7 s apart. A 429 pauses Kalshi reads 4 s;
  a moment whose snapshot falls more than 45 s late is "missing", as
  registered.
- **2026-12-22 02:30Z** (bug fix, after the first final at 02:28:01Z): ESPN
  flipped NYK @ CLE to `STATUS_FINAL` one poll (15 s) before it set the
  `winner` flags, so the game got its `t0` with no winner. The recorder now
  fills the winner from the next poll (t0 unchanged), and a regression test
  pins it. No measured quantity or threshold changed.
- **2026-12-22 ~02:45Z** (report, not the bar): a Kalshi row written by the
  first recorder version when an orderbook read failed (book NULL, empty=1)
  is a failed read, not an empty book, and is ignored; "halt" is reported as
  the first non-open snapshot after the last open one, so a pre-final failed
  read cannot read as a halt.
- **2026-12-22 03:48-03:51Z**: the sandbox container restarted; the recorder
  was down ~2.5 min (no game in scope reached final in that gap).
