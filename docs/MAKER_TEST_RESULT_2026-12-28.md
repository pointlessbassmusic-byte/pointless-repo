# The maker fill-share test: verdict (2026-12-28)

The test registered in `docs/MAKER_TEST.md` (2026-10-12) ends at 200 fills or 30 days. It passed 200 graded fills on
2026-12-28; this is the read of the report the server exported at 15:08Z. **Verdict: FAIL.**

The report counted 227 graded fills, not 200: no reading was taken at exactly 200.

| Registered condition | Got | |
|---|---|---|
| (1) Fill share times Result 15's CLV clears the maker fee | 6.1% of orders, times +0.6c = +0.04c a posted order; the maker fee is 0 | met on paper only: the real fills earned less than zero |
| (2) At least 200 graded fills | 227, in 82 markets | met |
| (2) CLV interval lower bound above zero | -0.48c a fill [-0.82, -0.16] | **not met: the whole interval is below zero** |
| (2) Brier under 0.25 | 0.2432 | met |
| (2) Fees verified | not re-checked for this read | cannot change the verdict |

"Either failing closes rank 2 as a standalone arm": it is not funded beyond the test size.

- **Waiting makes it worse (3).** Filled after 30-120 s: -0.40c [-0.85, -0.01], n 176. After more than two minutes: -0.89c
  [-1.40, -0.38], n 47. Neither group is above zero, so no cancel time in this data makes it pay.
- **Why.** Orders were filled when the queue in front had cleared (47 of 47) and seldom otherwise (130 of 3,049). The +0.6c of
  Result 15 belongs to the front of the queue, which is not where a new order stands.
- **Money.** 242 settled bets, underdog bets included: +$22.14 on $230.90 staked. That is not evidence of an edge: a $1 bet
  near 50c swings by about $1, so 242 of them swing by about $15.
- **What is pooled.** Every sport the live book traded. Mean CLV by arm: basketball -0.35c (77), football -0.64c (41), hockey
  -0.21c (34), soccer -0.40c (29), college football -1.73c (24), cricket +0.21c (21). Cricket is the best of six on 21 fills and
  was not registered on its own.
- **What changed during the test,** all on the operator's word and before this read: more sports, bigger loss limits, a fresh
  start of the limits on 2026-12-23, and staying on NBA and NFL books after their gap fell to 0.1c.

Whether the live bids go on is the operator's decision. Nothing here switches them off.

## The report, verbatim (exported 2026-12-28T15:08:48Z)

```
maker fill-share test, arm signal 'touch': 12159 orders
  status: {'canceled': 11922, 'filled': 232, 'rejected': 1, 'open': 4}  
(orphaned by a restart, no shadow, excluded from the share: 4)
  contracts posted 28854.26, filled 555.74 (244 orders)
  tape shadow on 7299 orders: the tape rule would have filled 3096 orders / 
6920.42 contracts
  fill share: orders 6.1%, contracts 6.4%  (paper self-check mismatches: 0)
  by queue at entry (tape printed through): queue cleared 47/47 (100%), not 
cleared 130/3049 (4%)
  real fills vs the three references (1.0 = real fills match that rule):
    front of queue (upper)   reference 6920.42 contracts on 7299 orders -> 
real/ref 0.06
    behind the queue         reference 116.38 contracts on 7299 orders -> 
real/ref 3.79
    level swept (lower)      reference 166.92 contracts on 7299 orders -> 
real/ref 2.64
  CLV per fill vs venue close: -0.0048 [-0.0082, -0.0016] n=227 markets=82
  CLV per fill vs sharp close: —
    wait < 30 s    —
    wait 30–120 s  -0.0040 [-0.0085, -0.0001] n=176 markets=72
    wait > 120 s   -0.0089 [-0.0140, -0.0038] n=47 markets=33
  locked pairs: 35 of 90 markets with fills have both sides filled; 87.99 
contracts locked at +0.61 pt per contract ($+0.5363 before fees, 
outcome-independent); naked yes 225.12 / no 154.64 carry direction
  gate: 227/200 graded fills; interval lower bound not above zero; realised PnL 
+22.10 on 236 bets
```
