Search scripts behind `docs/COIN_PATTERNS_2026-12-28.md`, kept as they were run. Public reads only, nothing here trades.

Run from this folder with `COIN_DATA` naming a folder that holds `nov.jsonl`, `dec.jsonl` and `fresh28.jsonl` from
`../coin_breakaway/fetch.py` (2026-11-02 to 11-30, 12-01 to 12-23 04:00Z, 12-23 04:00Z to 12-28 16:15Z).
`pat.py nov,dec 30` and `cause.py nov,dec` take period names; `cb.py` fetches Coinbase minutes; `pm5.py`, `old5.py` fetch
international Polymarket 5-minute results and prices (`res5.json` is `pm5.py`'s result step from November 1); the rest read those files.
