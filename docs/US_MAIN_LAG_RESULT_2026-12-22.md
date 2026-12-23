# Does Polymarket US lag Polymarket main? Result (2026-12-22): FAIL

Pre-registration: `docs/US_MAIN_LAG_PREREG_2026-12-22.md`, committed with
its scorer in 1941f5f before any run. The operator ran it read-only on the
box against `data/queue_forward.sqlite`. Output exactly as printed:

```
games with US and main books 3226, US samples 2026-10-20..2026-12-21 (cut 2026-12-22)
primary main theta 0.03: entries 527 games 102 net CLV/contract -0.94c [-1.54, -0.03] halves -1.05c / -0.83c
VERDICT: FAIL mean / lower bound / halves not all above zero
  main theta 0.02                      entries  1381 games  277  -0.49c [-0.96, -0.00]
  main theta 0.05                      entries   289 games   34  -1.71c [-2.28, -0.86]
  kalshi theta 0.03                    entries   101 games   15  -0.82c [-1.71, +2.33]
  main theta 0.03, mark +90 s          entries   527 games  102  -2.14c [-2.40, -1.94]
  main theta 0.03, mark +7.5 min       entries   512 games  100  -1.98c [-2.22, -1.74]
  main theta 0.03, same-sample entry   entries   559 games  127  -0.82c [-1.43, +0.07]
  primary, football                    entries    69 games    1  -
  primary, tennis                      entries   458 games  101  -0.79c [-1.48, +0.26]
  follow-through   90 s: US mid change on (main - US) gap, slope +0.025 over 3913706 samples
  follow-through  450 s: US mid change on (main - US) gap, slope +0.052 over 3873645 samples
```

## Verdict: FAIL

Of the bar's three conditions, the sample passed (527 entries in 102
games) and the other two failed:
- The mean is −0.94c per contract after the full fee, and the whole
  interval [−1.54, −0.03] is below zero.
- Both halves are negative (−1.05c and −0.83c).

## Reading

* **Polymarket US does not lag main in any way a taker can use.** Over
  3,226 games and about 3.9 million paired 30 s samples, the US mid closes
  2.5% of the gap to main in 90 s and 5% in 7.5 minutes. Where the US
  quote sits apart from main, it mostly stays there.
* **Large gaps are rare on team sports, and they lose.** Of 527
  entries, 458 are tennis. The rest are 69 entries on a single football
  game, a persistent gap that looks like a stale or mismatched book rather
  than a lag. NBA, NHL and MLB never showed a 3c gap that survived to the
  next sample.
* **Every variant loses.** That includes a smaller gap (2c), a larger
  one (5c), Kalshi as the reference, and the optimistic same-sample entry
  (−0.82c). Marked at +90 s and +7.5 min, the trade is −2c, so the gap
  does not close in our favour before the US spread and fee take their
  share.
* **The class result is unchanged.** Main is deep and identical, but
  the thin venue already prices off it. Of the cross-venue pairs measured
  here, Kalshi against main, Kalshi against US and now main against US,
  none leaves a taker trade after costs.

Nothing is built. The ledger row is added.
