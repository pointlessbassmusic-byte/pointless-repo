# Sports: the pattern search on in-game prices and team form (2026-12-24)

Registered in `docs/SPORTS_PATTERNS_PREREG_2026-12-24.md` before any result was read. **FAIL: 0 of 22 cells.** One
cleared the search and was read once on the held-back games, where it was worth nothing.

3,041 games on Kalshi, 2026-11-08 to 12-24 (NBA 321, NHL 334, NFL 101, college football 265, men's college
basketball 2,020): 2,182 searched, 859 held back. Cents a contract, held to the result, fees in.

- **Against the home team, resting bid:** +2.69c in the search (t 2.4, 1,658 fills), +0.05c held back (t 0.0, 637
  fills) and -0.15c on the worst-case fills. FAIL.
- **Swings during a game:** no edge with them or against them. Betting against a 20c swing is the clearest loser
  (-3.93c, t -3.4): the big moves are real.
- **Fallen favourites:** backing them came out at -2.5c (to 50c) and -7.7c (the heavy ones), betting against them at
  -2.2c and +3.1c. None is distinguishable from zero.
- **The side at 90c, or ahead at minute 75:** neither side covers the costs.
- **Hot, cold and tired teams:** no side clears its bar. Tired teams look underpriced (+5.1c) on 83 games, t 0.9:
  too few to mean anything.

Kalshi's game prices take in scores, form and rest well enough that nothing here covers a fee, and mostly not even
the maker fee. That agrees with Results 23, 25 and 27 (no feed race) and the exchange-wide price survey.

## How the data was made

A game is matched by the day and a team's exact name (plus its code in the NBA, NHL and NFL), and dropped when Kalshi
and ESPN disagree on the winner (one game). Matching was fixed before any scoring: by code alone, 122 NBA games were missed.
Team form uses every finished ESPN game since 2026-10-15, not only the matched ones; the registration did not say which.
Lower-division college football is not on the ESPN board read here, so 162 of Kalshi's 427 games are out.

## Output

```
3041 games: {'NBA': 321, 'NHL': 334, 'NFL': 101, 'NCAAF': 265, 'NCAAMB': 2020} | searched 2182 held back 859
SEARCH                                  |  take: n  c   t |  touch: n  c  t | through: n  c  t
swing 10c in 10 min             back    |  1720  -2.24  -2.1 |  1490  -0.59  -0.5 |  1209  -1.56  -1.2 |
swing 10c in 10 min             against |  1720  -1.81  -1.7 |  1534  -0.37  -0.3 |  1252  -1.36  -1.1 |
swing 20c in 20 min             back    |  1471  -0.04  -0.0 |  1311  +1.08  +0.9 |  1028  +0.41  +0.3 |
swing 20c in 20 min             against |  1471  -3.93  -3.4 |  1341  -2.66  -2.2 |  1052  -4.85  -3.7 |
favourite 65c+ fell to 50c      back    |   374  -2.54  -1.0 |   337  -2.03  -0.7 |   299  -3.87  -1.4 |
favourite 65c+ fell to 50c      against |   374  -2.20  -0.9 |   356  -0.61  -0.2 |   321  -0.75  -0.3 |
favourite 80c+ fell to 65c      back    |   121  -7.68  -1.7 |   106  -5.65  -1.2 |    94  -8.09  -1.6 |
favourite 80c+ fell to 65c      against |   121  +3.12  +0.7 |   115  +6.09  +1.3 |   103  +4.42  +0.9 |
first to reach 90c              back    |  1433  -1.46  -1.9 |  1266  -0.57  -0.7 |   951  -1.05  -1.1 |
first to reach 90c              against |  1433  -0.80  -1.1 |  1338  -0.03  -0.0 |  1090  -1.12  -1.5 |
ahead at minute 75              back    |  1553  -2.41  -2.3 |  1378  -1.28  -1.1 |   960  -2.43  -1.7 |
ahead at minute 75              against |  1553  -1.19  -1.1 |  1441  +0.44  +0.4 |  1045  -0.64  -0.5 |
quiet game, favourite           back    |   146  -0.52  -0.1 |   116  +0.82  +0.2 |    53  +1.61  +0.2 |
quiet game, favourite           against |   146  -3.67  -0.9 |   132  -1.53  -0.4 |    62  -4.16  -0.7 |
home team                       back    |  1838  -4.61  -4.4 |  1258  -2.80  -2.2 |   630  -1.12  -0.6 |
home team                       against |  1838  +0.77  +0.7 |  1658  +2.69  +2.4 |   816  +0.35  +0.2 | -> rest
hot team (3+ wins)              back    |   465  -0.77  -0.4 |   385  +1.89  +0.8 |   190  +1.72  +0.5 |
hot team (3+ wins)              against |   465  -3.00  -1.4 |   385  -0.92  -0.4 |   173  -0.17  -0.0 |
cold team (3+ losses)           back    |   366  -4.90  -2.1 |   282  -3.14  -1.2 |   114  -2.29  -0.6 |
cold team (3+ losses)           against |   366  +1.13  +0.5 |   288  +3.49  +1.3 |   139  +2.53  +0.7 |
tired team                      back    |    83  +5.08  +0.9 |    78  +7.77  +1.4 |    12 +14.11  +0.9 |
tired team                      against |    83  -9.03  -1.7 |    68  -7.61  -1.3 |    11  -9.25  -0.6 |

BY SPORT, search days, take (shown only)
swing 10c in 10 min             NBA  199  -1.0 t-0.3  NHL  228  -3.3 t-1.1  NFL   64  -0.2 t-0.0  NCAAF  204  -3.6 t-1.2  NCAAMB 1025  -2.1 t-1.5
swing 20c in 20 min             NBA  173  +3.0 t+0.9  NHL  210  -1.2 t-0.4  NFL   52  -4.3 t-0.7  NCAAF  154  -0.3 t-0.1  NCAAMB  882  -0.1 t-0.0
favourite 65c+ fell to 50c      NBA   59  -3.1 t-0.5  NHL   14  -9.6 t-0.7  NFL   12  -8.1 t-0.6  NCAAF   30  +0.6 t+0.1  NCAAMB  259  -2.1 t-0.7
favourite 80c+ fell to 65c      NBA   14  +1.1 t+0.1  NHL    0  +0.0 t+0.0  NFL    1  +0.0 t+0.0  NCAAF   12 -15.9 t-1.0  NCAAMB   94  -8.5 t-1.6
first to reach 90c              NBA  176  +1.8 t+1.0  NHL  155  -2.3 t-1.0  NFL   47  -0.9 t-0.2  NCAAF  139  -3.0 t-1.2  NCAAMB  916  -1.7 t-1.8
ahead at minute 75              NBA  192  -2.3 t-0.8  NHL  217  -2.9 t-0.9  NFL   62  +6.4 t+1.3  NCAAF  197  -2.5 t-0.8  NCAAMB  885  -2.9 t-2.1
quiet game, favourite           NBA   14  +5.8 t+0.5  NHL   47  +6.6 t+0.9  NFL    8 +16.3 t+1.2  NCAAF   16  +0.6 t+0.0  NCAAMB   61  -9.9 t-1.6
home team                       NBA  210  -4.5 t-1.4  NHL  229  -8.8 t-2.8  NFL   71  +0.2 t+0.0  NCAAF  236  -3.9 t-1.4  NCAAMB 1092  -4.2 t-3.1
hot team (3+ wins)              NBA   64  +3.4 t+0.6  NHL   55  +5.9 t+0.9  NFL   20  -4.7 t-0.4  NCAAF   65  -1.7 t-0.3  NCAAMB  261  -2.7 t-0.9
cold team (3+ losses)           NBA   64  -9.2 t-1.7  NHL   61  -9.9 t-1.6  NFL   23  +0.8 t+0.1  NCAAF   50  -2.4 t-0.4  NCAAMB  168  -3.0 t-0.8
tired team                      NBA   47  +5.2 t+0.7  NHL   36  +5.0 t+0.6  NFL    0  +0.0 t+0.0  NCAAF    0  +0.0 t+0.0  NCAAMB    0  +0.0 t+0.0

HELD BACK, read once: 1 cells
home team                       against |   678  -1.37  -0.8 |   637  +0.05  +0.0 |   329  -0.15  -0.1 | rest, bar t 1.64: FAIL
```
