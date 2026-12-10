# Perks ledger

One row per promotion hedged (docs/LIVE_10DAY_PLAN_2026-12-10.md). The
locked amount is known when both legs are placed. `realised` is filled in
at settlement and should equal `locked` within a cent or two; a gap means
a leg settled differently from its pair (void, push, wrong market), which
is worth a note.

Price each pair with `sportsbot bonus-hedge --bonus <face> --odds <book odds>
--price <exchange ask> --venue kalshi|us` immediately before placing it.

| date | book | offer (terms) | kind | face $ | bet on | odds | venue | hedge market | contracts | price | locked $ | realised $ | note |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
