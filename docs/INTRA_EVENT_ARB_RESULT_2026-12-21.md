# Result: intra-event no-arbitrage violations on Kalshi (2026-12-21/22)

Pre-registration: `docs/INTRA_EVENT_ARB_PREREG_2026-12-21.md` (bar fixed
before any violation was computed; amendments A1–A3 are frame fixes and one
operational note, none touching the bar). Code:
`kalshi-engine/src/intra_event_arb_scan.py`, tests
`kalshi-engine/tests/test_intra_event_arb_scan.py`. Data: `scan.sqlite` in
the session scratchpad (`intra_arb/`), plus the two discarded shakedown DBs.

## Verdict: **FAIL**

After the hand check of the rules text, **zero** events carry a persistent
riskless net ≥ $0.50 (bar: ≥ 10 events, ≥ 3 series). Before the hand check
the automatic count reads 18 persistent events and would have "passed" —
every one of them is a non-exhaustive event, exactly the failure mode the
registration warned about. Six complete passes (≥ 5 required).

## What was scanned

| | |
|---|---|
| Window | 2026-12-22 00:06Z – 02:38Z (Monday-night US: NFL MNF, NBA, NCAAB live) |
| Passes | 8 started, **6 complete** (1, 2, 3, 5, 6, 7); 4 and 8 died on rate limits (A3) |
| Open events per pass | 16,208 – 16,330 (all `/events` pages; no `KXMVE*` in the listing) |
| Events with ≥ 2 active markets | 14,976 – 15,100 per pass, 140,889 – 143,541 markets |
| Listing candidates (gross > 0 at listing quotes) | 116 – 125 events per pass |
| Order books pulled | 900 event-pulls (310 distinct events), 4,262 market books |
| Random base-rate sample | 180 event-pulls, **0** book-confirmed violations of any type |
| Listing vs book | 697 of 708 listing-flagged event-passes confirmed by the book (the listing's nested quotes are live) |

Polymarket US: out of scope by the registered rule. Its gateway lists
multi-outcome futures (e.g. "UFC Lightweight Champion on Dec 31, 2026",
11–115 markets) but carries no mutually-exclusive / neg-risk flag, and the
rules show why it matters (a vacant title pays every YES zero).

## Violations by type (book-confirmed, all six passes)

| type | event-passes gross > 0 | distinct events | max gross / set | net > 0 events | net ≥ $0.50 events | persistent ≥ $0.50 | after hand check |
|---|---|---|---|---|---|---|---|
| (a-YES) buy every YES | 497 | 99 | 0.41 | 40 | 20 | 18 | **0** |
| (a-NO) NO on a subset | 185 | 46 | 0.04 | 0 | 0 | 0 | 0 |
| (b) monotone ladder | 15 | 4 | 0.03 | 0 | 0 | 0 | 0 |

- **(a-YES) on ladders verified exhaustive by structure** (both tails,
  contiguous buckets — temperature, price ranges, counts): 4 events ever had
  sum(asks) < 1, max gross $0.08/set, and **none** had positive net: the
  cheap leg was dust (0.01–0.02 contracts displayed, e.g.
  `KXLOWTATL-26DEC22`, floor size 0) or the per-leg ceilings ate it
  (`KXLOWTMIN-26DEC22`, 5 sets, gross $0.15, fees $0.26). A one-read census
  of all 146 exhaustive ranged events: sum(YES asks) p5/p50/p95 = 1.03 /
  1.09 / 2.47; two below 1.
- **(a-NO)**: subsets with sum(YES bids) > 1 exist (46 events, Grammys,
  Fed March 2027, award shows), max gross $0.04/set, but every NO leg sits
  at 0.5–0.99 where each leg pays its own ceiled fee; best net −$0.04, and
  at size the Grammy baskets lose $50–$130.
- **(b)**: after the underlying fix (A1/A2) only 4 ladders ever crossed
  (`KXCPI-27SEP` T0.0/T0.1, `KXZYNPOS-03JAN27B` T84/T85, `KXGOVTCUTS-28`,
  `KXNCAAMBTOTAL-26DEC21LAFRICH` 145/147), each by 1–3 cents on 0–5
  contracts; net ≤ $0.00. Kalshi's ladders are internally consistent to
  the tick.

## The "violations" that look large, checked by hand

All 20 events with a book-confirmed net ≥ $0.50 in any pass:

| event | max net | Q | gross/set | persistent | rules check |
|---|---|---|---|---|---|
| `KXPRESSTATE-{VA,KY,ID,AR,NM,LA,UT,SD,WV,WA,TN,AL,OR,CA}-28` (14) | $5.86 – $184.77 | 76 – 32,756 | 0.6 – 4.6c | 13 of 14 (OR one pass) | **Excluded.** D vs R only: "If the Democratic/Republican Party wins the most electoral votes in <state> in the 2028 presidential election". A third-party or independent plurality pays both NO. Settles 2029-11-07: the 1.3–4.6c gap is ~23 months of capital plus that tail (VA 4.6% ≈ 2.4%/yr, under cash yields). |
| `KXMODELHIGH-27-1550` | $23.69 | 73 | 36–41c | yes | **Excluded.** "Which AI will be the first to hit 1550 on Text Arena before Jan 1, 2027": the "Other" bucket covers other labs, not *nobody*. If no model reaches 1550 in the next 10 days every YES pays 0 — that is what the 36–41c gap prices. |
| `KXHOKKAIDOGOV-27APR11` | $2.41 | 200 | 2c | yes | **Excluded.** Two named candidates; any other winner pays both NO. |
| `KXADELAIDEMAYOR-27APR07` | $1.64 | 5 | 36c | yes | **Excluded.** Same: two of the field listed. |
| `KXNBANEXTGOVERNOR-27JAN01LAL` | $1.51 | 5 | 34c | yes | **Excluded.** Rules: "If no new team governor … by Jan 1, 2027, then all markets resolve to No." |
| `KXHOUSERACE-LA01-28` | $0.51 | 34 | 2c | yes | **Excluded.** D vs R; a non-major-party member sworn in pays both NO; settles 2029. |
| `KXNBAH2HWINS-27BOSPHI` | $1.62 | 55 | 6c | **no** | **Genuinely exhaustive** (Boston more wins / Philadelphia more wins / tie → "all markets resolve to 50/50", so one YES of each pays $1 in every state). Seen in pass 1 only (BOS ask 0.65 + PHI ask 0.29 = 0.94); by pass 2 the 0.65 offer was gone (ask 0.78, gross −7c). Settles July 2027. |

The one riskless instance in three hours was $1.62 on 55 sets, gone within
25 minutes, with capital locked for six and a half months.

## Why it fails (mechanism)

1. **Exhaustive ladders carry a positive overround** (median 9c on ranged
   events, 5c on two-outcome events), and Kalshi's per-order fee ceiling
   charges every leg at least a cent, so an n-leg basket needs n cents of
   gross per contract-set at Q = 1 before it breaks even.
2. **Every sum(asks) < 1 that survives at size is a non-exhaustive event**
   (missing third party, "nobody" outcome, all-NO clause) or a two-year
   capital lock — the gap is a price, not a free lunch.
3. **Monotone ladders do not cross** beyond 1–3 ticks on dust size.
4. Frame errors produced every large number seen during development:
   multi-underlying sports events (A1: "$88k" spread pairs) and a
   mislabelled `exactly N` bucket / a two-date ladder (A2).

## Caveats

- One evening window (≈2.5 h, six snapshots). The registered bar was
  missed by the full margin (0 of 10), so a longer window would have to
  find a different population, not more of the same.
- Order books were pulled for listing candidates (+ carry-overs + 30
  random events per pass), not for all 15k events; the random sample (180
  event-pulls, 0 violations) and the 697/708 listing-to-book agreement say
  the listing filter missed little.
- Taker fee at 0.07 everywhere; series with a lower multiplier would pay
  less, but no counted-eligible event was within a fee multiplier of
  passing (verified-exhaustive best net $0.00, except BOS/PHI above).
- Kalshi's interest on positions and the MECNET collateral netting were not
  modelled; they change capital cost, not the riskless payoff.

## Reproduce

```bash
cd kalshi-engine
INTRA_ARB_DB=<scratch>/intra_arb/scan.sqlite python -m src.intra_event_arb_scan --loop 7 --interval 1500
python -m src.intra_event_arb_scan --db <scratch>/intra_arb/scan.sqlite --rescan --analyse \
  --exclude <comma-separated hand-check rejects>
python -m pytest tests -q
```
