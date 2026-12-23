# Settlement lag on US-legal venues — result (night of 2026-12-21/22)

Pre-registration: `docs/SETTLEMENT_LAG_PREREG_2026-12-21.md` (written before
the recorder started; amendments there are operational and none touches the
bar). Recorder: `kalshi-engine/src/settlement_lag_recorder.py`; tests:
`kalshi-engine/tests/test_settlement_lag_recorder.py`. Public keyless reads
only, no orders. Raw data (not committed): the recorder's SQLite file in the
session scratchpad (`settlement_lag/rec.sqlite`, 46k ESPN rows, 2.4k Kalshi
and 1.3k Polymarket US book snapshots, 110k Kalshi prints).

## Verdict: **FAIL** on both venues (first look, one night)

| venue | games observed at t0+30 s | qualifying (ask ≤ 0.98, ≥ $10 shown, net ≥ 1c, open) | verdict |
|---|---|---|---|
| Kalshi | 15 | 0 | FAIL |
| Polymarket US | 15 | 0 | FAIL |

FAIL by the registered rule: each venue had ≥ 10 games observed and ≤ 2
qualified. The result is stronger than the rule needs. In 15 decided games ×
2 venues, no snapshot from ESPN-final onward ever showed an ask to buy the
winner below $1, at any price. There was no ask at all.

## Games

10 NBA, 4 NHL, MNF NE @ KC (NE 23-20). All 15 mapped on both venues; none
excluded; no ties. ESPN `t0` was set by an observed in-progress → final
transition in every game (15 s polls).

## Ask distribution after ESPN final

Winner's YES ask, in the winner's own frame. On Kalshi that is 1 − best NO
bid on the winner's market. The loser-market route is 1 − loser YES bid and
was checked too: the loser had no YES bid either. On Polymarket US the
winner is bought at the long offer if the winner is the long side, else at
1 − long bid.

| venue | moment | observed | trading open | winner ask present | ≤0.99 | ≤0.98 | ≤0.97 | size | net/contract |
|---|---|---|---|---|---|---|---|---|---|
| Kalshi | t0 | 15 | 14 | 0 | 0 | 0 | 0 | — | — |
| Kalshi | +30 s | 15 | 9 | 0 | 0 | 0 | 0 | — | — |
| Kalshi | +2 min | 15 | 3 | 0 | 0 | 0 | 0 | — | — |
| Kalshi | +10 min | 15 | 0 | 0 | 0 | 0 | 0 | — | — |
| Polymarket US | t0 | 15 | 13 | 0 | 0 | 0 | 0 | — | — |
| Polymarket US | +30 s | 15 | 11 | 0 | 0 | 0 | 0 | — | — |
| Polymarket US | +2 min | 15 | 0 | 0 | 0 | 0 | 0 | — | — |
| Polymarket US | +10 min | 15 | 0 | 0 | 0 | 0 | 0 | — | — |

What the books did show at final was the other side. The winner's YES was
**bid** at 0.99 with very large size: on Kalshi 83k–7.8M contracts, on
Polymarket US 2k–1.2M. The NFL game on Polymarket US was bid at 0.9975 on
its 0.0025 tick. The ask side was empty.

The ask disappears before ESPN calls the game. Pre-final snapshots are once
a minute. In games decided early, the last one with a winner ask showed
0.96–0.99, 1.5–29 min before t0. In SAC @ ORL and DEN @ LAC, no pre-final
snapshot had one at all. In close finishes the last ask was lower and
later:

| game | ask | before t0 |
|---|---|---|
| CBJ @ PHI | 0.53–0.55 | 45 s |
| IND @ LAL | 0.69 | 45–105 s |
| NE @ KC | 0.94 | 60 s |
| STL @ FLA (Polymarket US, 0.1 shares) | 0.84 | 240 s |
| CHI @ MIA | 0.88 | 390 s |

## When trading halted (seconds relative to ESPN t0)

| | median | range |
|---|---|---|
| Polymarket US event `finishedTimestamp` | −21 | −63 … −1 |
| Polymarket US last open snapshot | +30 | −30 … +75 |
| Polymarket US first closed/expired snapshot | +45 | 0 … +90 |
| Kalshi `close_time` | +41 | −115 … +291 |
| Kalshi last `active` snapshot with a quote | +75 | −75 … +345 |

ESPN's scoreboard is itself the lagging feed. Polymarket US stamps the game
finished about 20 s before ESPN reads final, and its book is
`MARKET_STATE_CLOSED`/`EXPIRED` within a minute. Kalshi closed before ESPN
final in 4 of 15 games. In others it stayed `active` for minutes, but only
with the 0.99 bid.

## Settlement vs ESPN

Every market settled on both venues, and all 30 settlements match the ESPN
winner. Kalshi results were `finalized`. Polymarket US settlements were 1 or
0 on the long side. No disagreements. That is 15 games, so the
dispute/error tail is unmeasured, not zero.

## What actually traded after final (descriptive, Kalshi public prints)

From t0 to the last print, Kalshi printed 1,472 trades, 264,362 contracts in
13 games. **Every one was a taker selling the winner at 0.99**: a YES sell
on the winner's market or a NO sell on the loser's. There were no taker
buys of the winner at any price. Prints ran up to 346 s after t0; NE @ KC
alone had 110k contracts. Polymarket US has no public tape. Its `/bbo`
`sharesTraded` counter rose after final (NFL: about 67k shares in the 30 s
after t0), but the book showed no winner ask, so those were almost surely
sells into the bid as well.

So the lag exists in the opposite direction from the candidate. Holders who
want their cash before settlement pay about 1c to resting 0.99 bids. That is
a **maker** question, not the registered taker one. The queue at 0.99 is
enormous (up to 7.8M contracts against 110k sold on MNF), and the bid rests
through the end of play, when the game is not yet over. Untested here.
Measuring it would need its own registration with queue position, as
Result 15 / 24 did for the touch maker.

## Caveats

- One night, 15 games: a first look by design.
- Kalshi's top of book after 02:06Z came from the `/events` payload every
  ~15 s, with the full orderbook at most once a minute per game (amendment:
  Kalshi 429s this sandbox at about 12 requests/minute). A fleeting ask
  between polls could be missed. The Kalshi print record shows no taker buy
  of the winner after t0, which closes that gap on Kalshi. On Polymarket US
  the full book was read every poll.
- t0 is ESPN's scoreboard as a keyless client sees it, so it is late by
  construction; the venues knew earlier. A faster feed would move t0 closer
  to the horn. Because the ask had already gone before t0 in every decided
  game, a faster feed would not change this result.
- The recorder was down about 2.5 min (03:48–03:51Z container restart) and
  was restarted at quiet moments to reset the background-task limit. State
  resumes from the DB, and no final fell in a gap.

## Reproduce

```
cd kalshi-engine
python -m src.settlement_lag_recorder --db <db> --until 2026-12-22T06:45:00Z   # record
python -m src.settlement_lag_recorder --db <db> --trades                        # Kalshi prints around each final
python -m src.settlement_lag_recorder --db <db> --report                        # JSON: summary, verdict, halts, settlement, paths, prints
```
