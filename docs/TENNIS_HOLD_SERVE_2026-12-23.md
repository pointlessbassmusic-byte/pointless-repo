# Tennis registration 4: price and serve model, held to the end (2026-12-23)

The operator: "hold then and don't sell early unless I manually override that trade", and the live serve and
break-point record "in combo with price signals ... build into live". `config/sleeve_tennis.yaml`:
`rule: sdt027`, `hold: true`, `minimum_only: [utr]`. The $1-$8 ladder, one bet a match and the $50 permanent
stop (losses to date included) are unchanged.

## Rule
`sportsbot/sleeves/serve_model.py`: sportsdaytrader's SDT-027 with its frozen numbers. One look after each
completed game from the fourth on, at the first usable live quote within 90 s. Buy the side whose fair value beats
its price plus the 0.0695 fee by 3c (price 0.08-0.92, spread 3c or less), tested again on the live book 3 s later;
a price that moved more than 5c in those 3 s is left alone. Matches joined after two games are not bet by the rule.
A match the rule has not bet on three games into set two gets the one-share order. UTR gets only that order.

Nothing is sold by the bot. The operator sells with `deploy/sell_bet.sh <part of the match's name>` or in the
venue's app; the book follows an app sale at the live price and marks it `estimated`.

The ladder reads this rule's own finished bets (result a share, net), not the five-minute mark: the claim is about
who wins.

## Evidence (scripts in `research/tennis_inplay_2026-12-23/`)
- SDT-027's own development test: 41 trades, -0.6% a dollar. No verdict; its forward test is running.
- The price half (slope and drift; the archive has no scores), 7-20 December, 2,557 matches outside the 80 it was
  fitted on: better forecast than the price (log-loss t 3.9); refitted slope 1.33 +- 0.05, but drift -0.05 +- 0.06,
  so the drift number (-0.21) does not replicate. One bet a match bought a minute later and held: all 965 +0.62c a
  share (t 0.5); not UTR 796 +2.49c (t 1.84); UTR 169 -8.15c (t -2.5). The UTR split was made after seeing the data.
- **Out of sample, 1 November - 6 December, rule and bar fixed in `RULE.md` before the download: FAIL.** Not UTR
  (the primary) 3,292 bets, -1.35c a share (t -1.93), both halves negative; UTR 585, -1.47c; all 3,877, -1.37c
  (t -2.13), and -0.59c with the 70% fee rebate. Favourites do win a little more than the mid price says (slope
  1.09 to 1.20 by league), but by less than the spread and the fee. December's +2.5c was luck.

The serve and break counts are not in the archive, so that half is untested at this size; its own development test
did not make money. By the ledger's rule a FAIL is not funded: this registration is meant for paper
(`golive_sleeve.sh tennis paper`) unless the operator decides otherwise.

## A second venue's price does not help
- Kalshi, 1,729 matches: Kalshi closes 0.75 of the gap to Polymarket US in five minutes, Polymarket US 0.00 of the
  gap to Kalshi. Taking Kalshi's side on Polymarket US loses 1.5c to 4.8c a share.
- Polymarket main, 2,718 matches: Polymarket US does not follow it (0.01), its Brier is worse (0.170 v 0.156) and
  taking its side loses at every threshold. Its history is used five minutes late, so a shorter lead is not excluded.
- Buying on Kalshi when it lags Polymarket US by 2-3c: +3.7c to +5.6c on 129-196 bets, t 1.2 to 1.5. Not evidence;
  worth a forward record.
