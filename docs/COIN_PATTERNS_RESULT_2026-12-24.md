# Kalshi 15-minute coins: the pattern search (2026-12-24)

Registered in `docs/COIN_PATTERNS_PREREG_2026-12-24.md` before any result was read. **FAIL: 0 of 38 cells reached the
held-back days.** The last 15 days were therefore not read.

What the search says (30 days, 24,876 coin-windows, resting bid at the end of the first minute, no fee):

- Betting with a run loses: after three or more, -2.1c to -4.5c a contract in most cells. The other side of that, the
  live streak bet, is +1.5c in the best case (t 1.3) and +0.3c in the worst (t 0.3): not a proven edge.
- With no run (one or two windows) neither side makes money.
- How many coins move together, how big the last move was and how volatile the coin is do not separate good bets
  from bad ones.
- Nearest misses, all versions of the live streak bet: weekdays only (+2.63c touch, t 1.99, against a bar of 2;
  +1.51c through; weekends -1.24c), runs of five or more (+3.94c, t 1.8), and 14-21 UTC (+3.75c, t 1.8). With 38 cells
  tried, one or two this good are expected from luck.
- A coin that went against a big Bitcoin move kept going its own way (+7.4c, t 1.7, 178 bets). Same sign as the
  breakaway arm, too few to say more.

## Registered now: one more read, on 2027-01-10

The three near misses only, betting against the run: (a) weekday, (b) run of five or more, (c) 14-21 UTC. Same bet and
same fill rules, on every window closing after 2026-12-09 10:30Z (the search's cut) up to 2027-01-10 00:00Z: the 15
unread days plus 16 new ones. One read, no look before. Pass: mean above zero on *through* fills and t >= 2.13 on *touch*
(three cells). Until then nothing in the bot changes. A pass is a proposal, never a size.

## Output

```
37593 coin-windows; 24876 searched, 12717 held back; 11-10 to 12-24 10:30Z
SEARCH                                       bet     touch: n   c      t     through: n   c      t
run of 1                                     fade     11814  -0.25  -0.3        11163  -1.70  -2.0 
run of 1                                     follow   11910  -0.84  -1.0        11309  -1.96  -2.3 
run of 2                                     fade      5890  -1.39  -1.3         5581  -2.44  -2.2 
run of 2                                     follow    5939  +0.08  +0.1         5663  -0.94  -0.8 
run of 3                                     fade      2981  +1.50  +1.1         2789  +0.34  +0.2 
run of 3                                     follow    3005  -2.14  -1.5         2856  -2.96  -2.0 
run of 4                                     fade      1437  -0.70  -0.3         1361  -1.90  -0.9 
run of 4                                     follow    1433  -0.20  -0.1         1369  -0.98  -0.5 
run of 5+                                    fade      1261  +3.94  +1.8         1180  +2.81  +1.3 
run of 5+                                    follow    1262  -4.53  -2.1         1212  -5.56  -2.6 
run 3+, 8-9 coins same way                   fade      3408  +1.04  +0.6         3215  -0.08  -0.1 
run 3+, 8-9 coins same way                   follow    3431  -1.60  -1.0         3283  -2.41  -1.5 
run 3+, 6 or fewer same way                  fade      1619  +0.93  +0.6         1525  -0.32  -0.2 
run 3+, 6 or fewer same way                  follow    1608  -1.91  -1.1         1520  -3.00  -1.8 
last move over 1.5 sd                        fade      2494  +0.84  +0.4         2339  -0.88  -0.5 
last move over 1.5 sd                        follow    2580  -2.21  -1.2         2470  -3.19  -1.7 
last move under 0.5 sd                       fade     11429  -1.07  -1.8        10810  -2.27  -3.7 
last move under 0.5 sd                       follow   11425  -0.01  -0.0        10836  -1.02  -1.7 
four-window move over 2 sd                   fade      1166  -0.38  -0.1         1110  -1.38  -0.5 
four-window move over 2 sd                   follow    1190  -0.29  -0.1         1129  -1.22  -0.5 
Bitcoin over 1 sd, coin went the other way   fade       176  -8.15  -1.8          163  -9.77  -2.1 
Bitcoin over 1 sd, coin went the other way   follow     178  +7.42  +1.7          169  +6.36  +1.4 
run 3+, 00-08 UTC                            fade      2048  +1.44  +0.7         1920  +0.38  +0.2 
run 3+, 00-08 UTC                            follow    2049  -1.77  -0.9         1964  -2.21  -1.1 
run 3+, 08-14 UTC                            fade      1367  -1.08  -0.5         1286  -2.41  -1.1 
run 3+, 08-14 UTC                            follow    1396  -0.19  -0.1         1333  -1.44  -0.7 
run 3+, 14-21 UTC                            fade      1542  +3.75  +1.8         1449  +2.98  +1.4 
run 3+, 14-21 UTC                            follow    1523  -4.23  -2.0         1443  -5.10  -2.4 
run 3+, 21-24 UTC                            fade       722  +1.64  +0.5          675  -0.43  -0.1 
run 3+, 21-24 UTC                            follow     732  -2.86  -0.9          697  -4.17  -1.2 
run 3+, weekday                              fade      3999  +2.63  +2.0         3771  +1.51  +1.1 
run 3+, weekday                              follow    4009  -3.56  -2.7         3818  -4.44  -3.3 
run 3+, weekend                              fade      1680  -1.24  -0.6         1559  -2.58  -1.2 
run 3+, weekend                              follow    1691  +1.11  +0.5         1619  +0.27  +0.1 
run 3+, volatile                             fade      2791  +1.16  +0.7         2632  +0.29  +0.2 
run 3+, volatile                             follow    2800  -1.48  -0.9         2675  -2.27  -1.4 
run 3+, calm                                 fade      2888  +1.80  +1.2         2698  +0.33  +0.2 
run 3+, calm                                 follow    2900  -2.85  -2.0         2762  -3.79  -2.6 

HELD BACK, read once; 0 cells
```
