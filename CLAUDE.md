# sportsbot — repo guide for Claude Code

Consolidated sports prediction engine + exchange trading bot.
Polymarket (tennis / MLB / table tennis moneylines) live-capable in paper
mode; Kalshi client implements the same interface for the US-legal path.

## Layout

- `sportsbot/core/` — pure math + shared types (odds, Kelly, Elo, Markov,
  calibration). No I/O here, no venue knowledge; everything imports it.
- `sportsbot/engine/` — `SportModel` per sport: `tennis.py` (surface-blended
  Elo + O'Malley/Markov best-of translation), `baseball.py` (Elo + home adv
  + starting-pitcher overlay), `tabletennis.py` (high-K Elo), `sharpline.py`
  (the Pinnacle-anchored fair value from the harness as a model; selected
  per sport with `sports.<sport>.signal: sharp`).
- `sportsbot/data/` — Sackmann tennis CSVs, MLB Stats API, table tennis
  bootstrap from resolved Polymarket markets; SQLite store; `teams.py`
  (canonical NBA/NFL/NHL names: Kalshi codes/cities, Polymarket nicknames
  and The Odds API full names resolve to one form, ambiguity -> None).
  Basketball/football/hockey have NO rating model: `signal: sharp` is
  required and the Pinnacle line prices them (in season when MLB and
  tennis are not). Kalshi tickers for them carry no time; NHL/NFL/NBA
  start_time is derived as occurrence_datetime − 3.5 h (the scheduled
  end is start + 3.0 h on every game checked, so the estimate runs half
  an hour early, never late). Elsewhere a missing start stays None and
  the risk layer refuses the entry.
- `sportsbot/exchanges/` — `polymarket.py` (Gamma discovery + CLOB;
  trading via the `polymarket-client` py-sdk — the old `py-clob-client` is
  archived/dead, never reintroduce it), `kalshi.py` (2026 API: dollar-string
  prices, Create Order V2 bid/ask semantics and cancels on `/portfolio/events/orders/{id}`
  with `market_ticker` (the legacy order routes are 410 Gone), RSA-PSS or Ed25519 signing —
  Kalshi takes Ed25519 keys since 2026-09-24; `doctor` FAILs any other type),
  `polymarket_us.py` (the CFTC-regulated US exchange: public gateway for
  events/books/settlement, Ed25519-signed orders, prices in YES terms,
  post-only via `participateDontInitiate`, orders ask for `maxBlockTime` 1 s (else a resting order's answer takes 5 s), makers pay nothing (no rebate below
  $10M/month); takers: API flat 0.0695 (70% rebated through 2026-12-31), app/web
  tiered by 30-day taker volume, 0.11 below $10k down to 0.0695 at $250k+; the
  `feeCoefficient` 0.11 on every gateway market is that app tier-1 rate, not the
  API's (docs.polymarket.us/fees.md, read 2026-12-21); no keyless
  trade tape: `polymarket_us_tape.py` records it from the authenticated
  markets websocket (`sportsbot us-tape`, `sportsbot-ustape.service`), and
  `recent_trades` raises `TapeGap` for a window the record does not cover;
  also with no record, so paper orders there never fill and the live
  shadow is absent, never a guessed zero), `paper.py`
  (book-walk fills at placement; a resting order fills only when the
  venue's public taker tape prints through it, for the size printed —
  no tape, no fill; maker fee charged).
- `sportsbot/bot/` — scanner (entity matching is conservative: unmatched =
  skip), strategy (market blend, book-walking, maker-first), risk (fails
  closed; kill switches; fractional limits follow the live bankroll),
  executor, arb, runner, `touch.py` (touch-maker arm: rests at the best
  bid/ask at minimum size, no model; measured edge on MLB/NHL/NFL (NBA: tape
  upper bound PASS 2026-12-22, then FAIL once Kalshi's queue is counted; live on
  Polymarket US since 2026-12-23 by the operator's fresh start), and in
  the paper sim it quotes every game book the venue carries with size —
  including `signal: touch` sports with no model at all (soccer, esports,
  mma, college_football, cricket, tennis-in-sim); Result 15's live fill-share test,
  `docs/MAKER_TEST.md`), `portfolio.py` (strategy ARMS `sport/signal/style`,
  per-arm evidence + gate, capital from manual weights → evidence → a
  bounded learning budget, tighten-only; operator file
  `config/allocation.yaml`; see `docs/ALLOCATION.md`; an arm may carry a
  fixed `budget_usd`), `ladder.py` (order size follows an arm's MEASURED
  CLV on its own fills, $0.25..$8, steps down/off and only reduces when it
  weakens; never a model's confidence — that FAILED,
  `docs/EDGE_BUCKETS_2026-12-21.md`), the `underdog:` block of `touch.py`
  (arm `<sport>/underdog/maker`: the touch, side priced < 0.35 only, $0.50,
  fixed $10 budget; never taker), `markout.py`
  (every booked fill marked at +5 s/+60 s/+5 min/+30 min against the live
  book — adverse selection, data only). Resting orders a previous process
  left are restored (fills booked, the rest cancelled) at `run` start,
  never in `__init__`, so a read-only `scan` cannot touch a running book.
- `sportsbot/sleeves/` — small, separately guarded live tests, each one
  registered rule at minimum size on its own sqlite file
  (`docs/SLEEVES_2026-12-22.md`): `crypto15` (Kalshi 15-minute crypto streak
  maker, Mandel T-967: $1-3 fixed order, $250 permanent stop since 2026-12-28) and `tennis`
  (Polymarket US in-play micro book, sportsdaytrader SDT-017: $1 a bet moved
  only by the maker test's ladder on the sleeve's own graded fills, $50
  permanent stop (registration 2, the operator's 2026-12-22 instruction); decision code ported line for line, a parity test
  replays it against the paper book). Same three live gates as the main
  loop, set only by `deploy/golive_sleeve.sh`; `data/KILL_SWITCH` halts
  them too. `tabletennis` (Polymarket US, SDT-018, $0.50 flat on its own $10; entries only on
  LIVE prices; contrarian versions recorded on paper under `shadow:*` modes, never an order). Never change a sleeve's rule or size in code: that is a new
  registration. Since the operator's instructions of 2026-12-22: tennis runs
  `rule: sdt007` (the $50 paper book's entry test: one re-check after 3 s plus touch depth, no cooldown;
  `sdt017` kept for the parity test) and reads live prices from the venue's markets websocket once
  they have matched the public `/bbo`, which is a 30 s cached copy (`exchanges/polymarket_us_quotes.py`);
  crypto15 lists the coin series (real money goes nowhere else: `crypto15.COINS`, checked at the start and at the order; the rest run on paper as `other15`, `record_only`; operator, 2026-12-23), orders tagged `arm` `t967` (BTC/ETH/SOL, read
  alone), `wide15` or `explore` (untested, never pooled; their own stop: $85, was $34). UTR is in. Every match gets
  one one-share order and every window an order ($0.50-$0.99 by the group's own 60 s markout; over $1 only on BTC/ETH/SOL after a run of three), tagged `explore`. Since the operator's instruction of 2026-12-23 a coin's own win rate on one kind of bet multiplies that size: over 55% x1.875, 75% or more x3.75 (both raised 1.5 times 2026-12-26, `win_x_55`, `win_x_75`; stops unchanged; a win rate did NOT predict the next bet, `docs/COIN_WIN_RATE_SIZING_2026-12-23.md`). On top of that (operator, 2026-12-24) the no-streak arm bets x1.5 (`breakaway_x`) and the smaller coins' streaks x0.5 (`wide_x`), and since 2026-12-28 BTC, SOL, ZEC and BNB x2 on both venues and both kinds of bet (`coin_x`), and any coin over 60% won on one kind of bet bets at least $2.81 there on both venues (`floor_usd`), over 65% at least $11.14 on Kalshi, $5.57 on Polymarket US (`floor_top_usd`); stops $250 (of which $85 outside the BTC/ETH/SOL streaks) and $150 (of which $51), one window at most $100 and $50 (`window_usd`), `docs/COIN_BET_SIZES_2026-12-24.md`. XRP and Dogecoin run on paper only since then (`crypto15.PAPER_COINS`, in `other15` with both rules). Coins with no run of three: arm `breakaway`, a no-fee bid behind a coin 20c+ away from the BTC/ETH/SOL average; arm `lean` (operator, 2026-12-27): BTC and SOL without that gap, flat $0.50 (Polymarket US $0.25), own stop $10 ($5), LOSES in history, OFF since 2026-12-28 by the operator (`lean_series: []`) (`docs/COIN_BREAKAWAY_2026-12-23.md`; its taker version FAILED, the resting one is a candidate judged only on bets from now on; the older no-streak reversal had no edge at best fills). `pmus15` (operator, 2026-12-26: "Go live with it on Polymarket with 1/2 bet sizes of current kalshi"): the same code on Polymarket US (`sleeves/coins_us.py`, only the venue and the sizes differ), six coins (no NEAR there), each bet half of the Kalshi bot's at that moment, read from its book read-only; own stops $150 / $51 (operator, 2026-12-28), streak bids only in a book 3c wide or less; same windows as Kalshi, so not an independent bet (`docs/COINS_POLYMARKET_US_2026-12-26.md`). Everything outside the registered BTC/ETH/SOL test stops at that limit and
  may exit or switch only while `sleeves/learner.py`'s own graded calls pay (they do not yet: holding beats selling, `docs/KALSHI_EXITS_2026-12-22.md`). Tennis: the $1-$8
  ladder, ONE bet a match (the rule's, else the one-share order in set two). Registration 4 (operator, 2026-12-23): `rule: sdt027`, the price-and-serve model (`sleeves/serve_model.py`), HELD to the end; only the operator sells (`deploy/sell_bet.sh` or the app); UTR one share only (`docs/TENNIS_HOLD_SERVE_2026-12-23.md`). An order row is written BEFORE the order is sent; an unclear
  answer is resolved from the venue, never booked as a miss. Kalshi serves a series' market LIST from a 15 s edge cache
  (one market's page 5 s, the book uncached): read a just-closed window by
  ticker, never from the list.
- `sportsbot/backtest/` — walk-forward with side randomization.
- `sportsbot/substrate_bridge/` — data adapters feeding `substrate/`
  (bot-log export, Kalshi weather snapshots) and venue measurements
  (`twobook.py` lead-lag, `queue_study.py`: touch queue, strict fills per
  market-hour and CLV per fill on Polymarket US vs main vs Kalshi for the
  same games, US side from its public `/bbo` trade counter). Data only;
  never wires substrate output into trading.
- `substrate/` — Substrate/Echo certification engine, consolidated
  VERBATIM from its own handoff. Read `substrate/HANDOFF.md` before
  touching it. `substrate/PROTOCOL_v1.md` is FROZEN (hash-committed):
  never edit it; parameter changes require a new v1.x per its amendment
  policy. Shadow mode is non-negotiable — do not wire live staking.
- `sportsbot/signals/` — external signal collectors, DATA ONLY (never
  wired into trading without backtest/CLV evidence): `nws.py` (NWS point
  forecasts -> weather-arm baseline, lead-aware sigma, no-backfill rule),
  `chatter.py` (Bluesky public search chatter counts + correlation report;
  Reddit's public `.json` endpoints are not used — they refuse datacenter
  clients), `reddit.py` (team-news post titles via Reddit's OFFICIAL OAuth
  API, app-only/read-only, `sportsbot reddit-watch`; feeds only the
  pre-registered news-VETO test on touch-maker fills,
  `docs/NEWS_VETO_PREREG_2026-10-13.md` — a veto can only remove trades,
  and even a PASS goes to a paper shadow first),
  `sharp.py` (sharp-line CLV harness: budgeted The Odds API snapshots,
  Shin de-vig, grades every decision/bet against the Pinnacle close with a
  pre-registered pass criterion — see `docs/SHARP_CLV.md`; its only
  trading-path effect is tighten-only via the adaptive layer),
  `book_lines.py` (Result 26's forward record: ESPN's live DraftKings line
  vs the Polymarket US and main books at T-60/30/15 for NFL/NBA/NHL/MLB,
  settled from ESPN; pre-registered bar set by the user: >= 100 T-15 trades
  on Polymarket US at the ask net of its 0.0695 taker fee, mean > 0 with
  t >= 1.65 -> pre-live gate; `sportsbot book-lines`,
  `sportsbot-booklines.service`).
  `prematch.py` (keyless top-of-book recorder for both venues' match-winner
  markets + the pre-registered T−30 forward test; the forward dataset for
  any later test, so verdicts stop depending on venue price-history feeds).
  `updown_paper.py` + `updown_core.py`: Mandel's Polymarket US 5/15-minute coin test (T-1068, T-1069), PAPER ONLY, no order
  route; the core is an exact copy pinned by hash, never edit it; `sportsbot updown-paper [--status]`,
  `sportsbot-updown.service`, `docs/UPDOWN_PAPER_2026-12-25.md`. Its result is read once, at 600 / 300 fills.
  `updown_combo.py` counts the 5-minute orders placed inside a 15-minute streak as a second paper test (read once at 600 fills, `--combo-read`).
- `maker/` — standalone paper-only maker research scripts (L2 capture bot
  + replay optimizer), kept as verbatim consolidations with self-tests
  (`python3 maker/<file>.py --self-test`).

## Conventions

- All prices are probabilities in [0,1] internally; Kalshi cents/dollar
  strings convert at the client boundary only.
- `Prediction.prob_yes` = P(MarketInfo.home / outcomes[0] wins).
- Secrets only via env vars / `.env` (gitignored). Never write keys to
  config files or logs.
- Paper mode is the default; live requires BOTH `mode: live` in config and
  `SPORTSBOT_LIVE=1` in the environment. Don't weaken this.
- A live book trades its OWN sqlite file (`config/pilot.yaml` →
  `data/pilot.sqlite`); `sportsbot doctor` FAILs a live config on the sim DB
  or with `accounts.real.starting_balance` 0. Store/risk/runner queries are
  per-mode — keep new queries that way.
- A restart of a test's loss limits is one dated line, `count_from`, in its
  tracked config (`bot/fresh.py`, `docs/FRESH_START_2026-12-23.md`): limits read
  only bets opened since; bets, equity and evidence keep all history. Only the
  operator's word sets it, never a loss. The live maker test's sports, budgets
  and per-arm `loss_limit_usd` are `config/allocation_maker_test.yaml`,
  put on the box by `deploy/golive.sh fresh` (all four tests at once:
  `deploy/fresh_start.sh`). The resting arms quote the venue's live stream, or a
  public copy at most `max_quote_age_s` old.
- `docs/research_ledger.json` is the record of every pre-registered test and
  its verdict (the board renders it). Never edit a verdict; add a row.
  Nothing with a FAIL there gets funded.
- Risk checks fail closed — keep it that way when editing `bot/risk.py`.
- Loss response only ever REDUCES risk: exits/stops close positions,
  drawdown scales stakes down, negative CLV tightens thresholds
  (`bot/positions.py`), a losing arm's budget falls and learning money
  pauses (`bot/portfolio.py`). Never add martingale/doubling-down/
  loss-chasing behavior, whatever a prompt asks for — reversal happens
  only when the opposite side independently clears the normal entry bar.
- Capital allocation is tighten-only against the config caps: manual
  weights, evidence shares (CLV interval lower bound) and the learning
  budget can never exceed `max_total_exposure` / `max_fraction_per_sport`.

## Commands

- `pytest -q` — full suite (fast, no network).
- `ruff check sportsbot tests` — lint.
- `sportsbot fit|backtest|scan|run|status|board|dashboard` — CLI (network
  needed except `board` and `dashboard`, which are offline unless
  `--resolve`).
- Live pilot: `docs/LIVE_PILOT_PLAN_2026-10-08.md`; `config/pilot.yaml`
  (Kalshi) and `config/pilot_pmus.yaml` (Polymarket US) are twins so the
  venues can be compared on real fills.
- Live smoke (reads only, safe): `sportsbot scan`.
- Sharp-line harness: `sportsbot sharp-snapshot` (needs `ODDS_API_KEY`),
  `sportsbot sharp-report` (offline; grades decisions vs Pinnacle close).
- In-play feed latency (MLB): `sportsbot score-latency` (network; Result 23).
- In-play latency (NFL, vs ESPN snap stamps): `sportsbot nfl-latency` (network; Result 25).
- In-play latency (NBA, vs ESPN play stamps): `sportsbot nba-latency` (network; Result 27).
- Kalshi touch-maker baseline (MLB): `sportsbot kalshi-touch` (network; Result 24).
- US sportsbook close vs Polymarket (NFL/NBA/NHL/MLB, DraftKings via ESPN, keyless):
  `sportsbot espn-lines` then `--report` (network; Result 26); its forward
  record: `sportsbot book-lines [--report]` (public reads, no keys).
- Pre-match forward test (NO on Polymarket US tennis longshots at T-30,
  `docs/PREMATCH_FORWARD_PREREG_2026-10-12.md`): `sportsbot prematch
  [--db data/prematch.sqlite]` prints the read-only report; the recorder runs
  as `sportsbot-prematch.service`.
- Promotion hedges (`docs/GO_LIVE_PLAN_2026-12-10.md`, locked money, not an edge):
  `sportsbot bonus-hedge --bonus 100` ranks today's NBA/NHL/NFL/MLB games by how
  much of a sportsbook bonus bet a Kalshi / Polymarket US hedge locks (DraftKings
  via ESPN, public reads); `--odds +276 --price 0.75 --venue kalshi` prices one
  pair exactly (`core/hedge.py`). Operator-executed; log rows in `docs/PERKS_LEDGER.md`.
- Sleeves (`docs/SLEEVES_2026-12-22.md`): `sportsbot sleeve-run|sleeve-status|sleeve-doctor
  crypto15|other15|pmus15|tennis|tabletennis`; on the box `deploy/golive_sleeve.sh <name> [paper|stop]`,
  Kalshi key alone via `deploy/keys_kalshi.sh`.
- The one registered read of T-967 (live BTC/ETH/SOL streaks, 150 fills): `sportsbot t967-read` (`docs/T967_READ_2026-12-25.md`);
  `sleeves/fill_read.py` is Mandel's scorer copied unchanged (hash pinned). Read once, kept in `data/t967_read.json`.
- Maker fill-share test: `sportsbot maker-report` (offline; fill share vs
  the tape rule, CLV per fill, adverse selection by wait; `docs/MAKER_TEST.md`).
- Polymarket US tape: `sportsbot us-tape` (needs the US keys; data only),
  `sportsbot us-tape --status`, `sportsbot us-tape --verify` (first keyed
  session: field names + YES price frame vs the public `/bbo` last trade).
- Venue queue study: `sportsbot queue-log` (public reads, no keys) then
  `sportsbot queue-report` (offline).
- All live money on one page: `sportsbot live-report [--notify]` (both coin bots + the sports maker, warnings; offline, read-only;
  exported hourly as `telemetry/latest/live_report.txt`). `sleeves/bet_groups.py` sorts finished coin bets into steady/choppy streaks and big/small gaps there: tracking only, no bot reads it, judged once at 800 bets (`docs/COIN_PATTERNS_2026-12-28.md`, which also lists the patterns that failed). `pmus15` halves a kind of bet on its own losing record (`own_x`), never raises one.
- Operator: `sportsbot digest [--post]` (daily lines, Discord webhook via
  `SPORTSBOT_DISCORD_WEBHOOK`), `sportsbot board-serve` (board on localhost
  for Tailscale Serve; whitelisted pages only).

## Compliance notes (do not remove)

- Polymarket main-CLOB order placement is geoblocked for US IPs; never add
  code that evades geoblocking. US-legal live venues: Polymarket US, Kalshi.
- Sackmann tennis data is CC BY-NC-SA (non-commercial); the upstream GitHub
  repos were removed in Sep 2026, so `data/tennis_data.py` falls through to
  the `Aneeshers/tennis-sackmann-archive` mirror (same licence, snapshot
  June 2026). MLB Stats API terms permit personal/non-commercial use; its
  CDN wants a browser-like User-Agent from datacenter IPs (406 otherwise).
- Table-tennis fast leagues carry documented match-fixing risk — their
  higher `min_edge_override` / lower stake caps are deliberate.

## Weather modeling invariants (repo-wide)

Both weather paths in this repo — `sportsbot/signals/nws.py` +
`substrate_bridge/` (data only) and the engine suite's forecast arms — price
daily temperature extremes, and both are exposed to the same two mistakes.
Reference implementation and regression tests:
`kalshi-engine/src/substrate/generators/weather.py`,
`polymarket-edge/src/models/weather.py`.

- Measure lead time and the day's extremum window in **station-local** time,
  never UTC. Forecast feeds key their daily values by local date, so a UTC
  `.date()` reads a day behind for US stations for the first third of the UTC
  day. Open-meteo returns `utc_offset_seconds`; use it (DST-correct, needs no
  tzdata). NWS's `startTime` is already local.
- A forecast only beats the book while the outcome is still unrealized. The
  daily low is set overnight and the high by late afternoon (the arms abstain
  at 10:00 / 17:00 local). Past that the market prices an observed value and a
  forecast is strictly worse information — a live dry-run staked 356 contracts
  against an already-settled low before this rule existed.
- A bucketed temperature event's own prices are a distribution over whole
  degrees; its mean is the market's expected temperature, available with no
  settled history. A forecast several degrees off that mean is a mismatched
  input (grid cell vs. settlement station), not an edge: stand down past
  ~1.5 sigma and fit the offset from settled truth only (`city_bias`,
  `bias_f`). `python -m src.weather_divergence` prints the table in both
  engines. Never fit bias to market prices — that just copies the book, even
  when two venues agree: Miami reads -4.4F against both Kalshi's bands and
  Polymarket's buckets, which says our grid cell is wrong but still is not a
  settled outcome.
- Empirically (Kalshi settlements, n=14): sigma ~= 2.4F same-day + 1.0F per
  lead day, i.e. **wider** than the 1.8 + 0.55 ramp in `signals/nws.py`, and
  roughly twice what bucket prices imply. Where those disagree, settled
  outcomes decide, not priors — and `sportsbot weather-score` has the larger
  sample (168 settled rows: coin 0.2500 -> climatology 0.1828 -> market
  0.0751), so refit against it rather than against either prior. Measured, our
  sigma is a median 1.85x the sigma bucket prices imply, so narrow centre
  buckets always look overpriced to us: treat a NO on one as a variance bet
  needing settled evidence, not a temperature call.
- That evidence now exists and it goes against us. Two independent lines agree
  the book's weather distribution beats ours: the live sigma ratios above, and
  settled Brier scores — on the five-date NWS cohort (168 rows, PR #27) coin
  0.2500 > climatology 0.1954 > NWS 0.1408 > market 0.0802; the NWS arm beats
  climatology (paired per-date +0.049, t 2.9, 4 of 5 dates) and the market
  beats NWS by more (station-day -0.061, t -4.0), a gap that widened as dates
  were added (`docs/SIGNALS_2026-09-17.md`, `sportsbot weather-score`). sportsbot already
  keeps weather out of trading for this reason (`bot/allocation.py`). The
  engine suite still takes these bets in **dry run**, deliberately, because
  that is how its own settled record gets built — but treat a weather signal
  as unproven until that record exists, and see the `pre-live-gate` skill
  before any of it meets real money.
- Lead time in `substrate_bridge/kalshi_weather.py` counted from the target
  date's **UTC** midnight (two call sites), 4-8h short for US stations. Fixed
  2026-10-26: `lead_days` measures to the settlement station's local
  **standard** midnight (`STANDARD_UTC_OFFSET_H`; the NWS CLI climate day
  ignores DST), and a series with no offset gets no NWS probability. On the
  684 scored rows it moved `weather-score`'s NWS Brier 0.15172 -> 0.15167.
  The daily NWS cohort (`substrate/reports/weather_nws_cohort_*.csv`) is
  pre-registered under the old rule and stays on it: re-scoring it is the
  v2 cohort question, which needs the user's go-ahead.

## What resolved data says about edges (repo-wide)

`docs/RESOLVED_MARKET_STUDY_2026-09-23.md`, rerun with
`python -m src.calibration_study` in polymarket-edge. Measure horizons from a
market's **scheduled** end, never from `closedTime`: a "by <date>" market that
resolves YES closes when the event happens, so time-before-close conditions on
the outcome and fabricates longshot edge.

- Liquid Polymarket markets are calibrated to within noise. Buying favorites
  loses 0.5-2% per $1 at every threshold and horizon before spread; buying
  underdogs loses more. A strategy that uses price alone — mean reversion,
  momentum, "buy the favorite" — starts from a negative base rate. A backtest
  that finds edge there is suspect until settled outcomes confirm it. Kalshi
  is the same (PR #25, `docs/EDGE_VERDICT_2026-09-23.md`): tennis calibrated
  within three points in every bucket on 3,122 side-observations, favorites
  -0.4% as taker, longshots -16% — which is the fee and spread on a small
  stake, not a bias anyone can earn.
- The edges that exist are **reference-price** edges: a public source sharper
  than the book. FOMC decision buckets paid every time at >= 0.90 within a
  week across 18 meetings (+2.1% at 24h, +3.4% at 168h net of 1c) because
  fed-funds futures lead the book. Regime matters: that is 1-3c when the
  decision is telegraphed (2024-25); in a contested cycle (2026) the bucket
  sits at 0.80-0.88 and the rule does not fire — the 0.80-0.90 band is
  untested, do not lower the threshold on two meetings. No public history
  reaches June 2022, so the surprise tail is unmeasured. Weather is the
  reverse class: the book is the sharper source.
- The sportsbook-consensus model is NOT a reference-price edge on liquid
  soccer (`docs/SPORTSBOOK_VS_POLYMARKET_2026-09-23.md`, rerun with
  `python -m src.sportsbook_study` in polymarket-edge, no key needed): on
  1,048 settled EPL / La Liga / Bundesliga / Ligue 1 matches, Polymarket an
  hour before kickoff scores the same Brier as the market-average, Bet365 and
  Betfair closing lines to within ±0.0006, beats Pinnacle's closing line, and
  a regression puts all the weight on the Polymarket price. Median
  disagreement is 0.8c; buying the book's side of a 2-3c disagreement loses.
  A reference must LEAD the market (fed-funds futures do); a consensus of the
  books the crowd already reads does not. `ODDS_API_KEY` is not an unlock.
  US sports are now measured too (EDGE_VERDICT Result 26, `sportsbot
  espn-lines`). Pre-registered, over 6,130 NFL/NBA/NHL/MLB games, the
  DraftKings close via ESPN (keyless) is the nearest miss yet but NOT a
  member. It beats Polymarket's last pre-start print on Brier pooled
  (-0.0005, t -2.5; NBA t -2.3), with beta ~1, partly from look-ahead (the
  close is stamped at kickoff) and partly from the print's bid-ask bounce.
  The T-15 taker toward it nets +4.2 +- 2.5 per $1 (t 1.7, 365 trades),
  under its bar, and NBA, where the Brier gap is largest, nets +0.1. Only a
  separately registered forward record of live lines could settle it.
- Polymarket is not a leading reference for Kalshi either
  (`docs/VENUE_LEAD_LAG_2026-09-23.md`, `python -m src.venue_study`): on 148
  matches listed on both venues the quotes sit 0.5c apart at the median,
  inside Kalshi's 1c spread, Brier identical, and from a day out it is
  Polymarket's price that moves toward Kalshi's (beta 1.07, t 7.6), not the
  reverse. PR #31 (Result 10) reaches the same verdict independently on 294
  MLB games and 215 tennis matches at hourly resolution: gap sd 0.8-2.1
  points, Briers equal to the fourth decimal, Polymarket closing 37-71% of
  the gap toward Kalshi per hour with the same last-trade staleness caveat,
  and the gap trade at -10% to +6% with t under 1. PR #33 then sampled both
  order books every 20s for 40 tennis matches in a quiet session: neither
  book closes the other's gap at 30s-450s, and the hourly "convergence" was
  the stale last-trade print updating. PR #34's second sample (62 matches,
  European daytime) finds Polymarket's book does follow Kalshi's, closing a
  third of the gap in 7.5 minutes (t 2.1-2.6 pair-clustered, one half hour),
  and Kalshi follows nothing — but the gap is 0.6 points mean, so hitting
  the lagging ask marks out at -1.2 to -2.2 points at every horizon. Not a
  taker trade. PR #35's third sample (25 matches) shows no lag either way
  that Polymarket follows, and a weak drift the other way: three half-hours,
  three answers. Samples 4-6 (PRs #36-#39) settle it by session activity:
  quiet sessions show nothing to follow, and in the busiest (sample 6, 40
  pairs) Polymarket's book closes 23% of the gap to Kalshi's in 90 s and
  half in 7 minutes (t 4.6-6.0); pooled over the four active samples the
  90 s estimate is +0.126 ± 0.024 (t 5.3), and Kalshi never follows
  Polymarket. Still not a taker trade (-1.9 to -2.2 points marked out at
  every horizon on a 0.6-point mean gap). The maker version is reinstated
  as the best-evidenced experiment: a resting Polymarket bid one tick
  inside the gap in the direction Kalshi already moved (no fee, rebate) —
  but whether it fills before the gap closes is adverse selection only real
  fills measure, so it is a minimum-size, pre-live-gate experiment, not a
  strategy. Polymarket US does not lag main either (2026-12-22,
  `scripts/us_main_lag.py`, `docs/US_MAIN_LAG_RESULT_2026-12-22.md`): on
  3,226 games of the box's 30 s books the US mid closes 2.5% of the gap
  to main in 90 s, and the taker at a 3c gap nets −0.94c per contract after
  the fee (FAIL; every variant negative). The maker version failed the same
  day (`scripts/skew_touch.py`, `docs/SKEW_TOUCH_RESULT_2026-12-22.md`):
  queue-counted Kalshi joins kept only when main's mid is >= 1c in our
  favour net −0.24c [−0.64, +0.09] per fill (2,468 fills); the filter sorts
  fills (−1.74c when the reference is against us) but not into profit. Picking the cheaper of Kalshi and Polymarket US saves a taker 0.20c a share
  [0.19, 0.22] on 2,378 games (bar 0.30c, FAIL), and opposite sides lock under $1
  about once in 21 days (FAIL; `docs/TWO_VENUE_RESULT_2026-12-23.md`). Cross-venue gaps on the same event are suspect matches, not edges; a
  lead-lag reading from last-trade prints is not evidence of anything until
  fresh prints or books say the same.
- The Cleveland Fed inflation nowcast is not a leading reference for
  Polymarket's CPI buckets either (`docs/CPI_NOWCAST_VS_POLYMARKET_2026-09-29.md`,
  `python -m src.cpi_study`): with the nowcast's own error sigma fitted on
  137 months out-of-sample, the price beats the nowcast-implied bucket
  probabilities by 0.018 Brier a day out and 0.029 an hour out (CIs exclude
  zero) on 279 buckets across 37 events, the regression puts all the weight
  on the price, and taking the nowcast's side loses. One confirmed member of
  the reference class, four measured non-members: the Fed reference is a
  deep market pricing the identical event, not a model the crowd already reads.
- Deribit's option market is not a leading reference for Polymarket's BTC/ETH
  price digitals either (`docs/CRYPTO_DERIBIT_VS_POLYMARKET_2026-09-29.md`,
  `python -m src.crypto_study --analyse`): on 17,425 settled digitals in
  1,795 events (Mar 2024 - Sep 2026) a lognormal on Deribit spot and DVOL
  scores the same Brier as the price at 1h, 6h and 24h (diffs within
  +-0.0002, CIs span zero), the regression splits the weight in half, and on
  prints under 10 minutes old the market is slightly better at every horizon
  with the take-the-DVOL-side trade at -0.8% / +3.7% / -17% per $1. Digitals
  priced >= 0.90 return -0.5% to -1.3%: no favourite footprint. Fifth
  measured non-member. A deep reference market is not enough; the Fed
  reference prices the identical event against a crowd that is thin next to
  it, and that is the property to look for. The first pass of this study
  showed a +122%/$1 edge that was a one-hour look-ahead from candle
  timestamps (see the landmine below): a result that good against a liquid
  market is a leak until the leak is found.
- Kalshi's hourly ladders are not slow to their own underlying either. The
  sixth non-member is BTC/ETH (KXBTCD/KXETHD) against Coinbase spot, with
  328 events each (EDGE_VERDICT 21d). The seventh is S&P 500 / Nasdaq-100
  (KXINXU/KXNASDAQ100U) against the index (EDGE_VERDICT Result 22,
  `kalshi-engine/src/index_hourly_study.py`). The index study was
  pre-registered and covers 5,597 settled events back to each series'
  start. Thirty minutes out, the book's Brier beats a lognormal on the
  index by t ≈ 8, and taking the model's side loses 3.6 points per
  contract. Both halves and both indices agree. Kalshi serves events
  settled before its historical cutoff (about two months back) only
  through `/historical/markets` and per-ticker
  `/historical/markets/{t}/candlesticks`. Those candles carry `close`
  rather than `close_dollars`. Yahoo stamps intraday bars by OPEN time,
  and a zero-length bar at 16:00 ET is the closing print, i.e. the
  settlement itself.
- Kalshi's daily AAA gas ladder (KXAAAGASD) is the eighth non-member, and of
  the reverse class (EDGE_VERDICT Result 28, pre-registered,
  `kalshi-engine/src/gas_daily_study.py`): on 189 settled days yesterday's
  AAA print plus drift, calibrated on its own errors, scores Brier 0.245 to
  the book's 0.087 at close - 2 h and its taker side loses 6c per contract
  (t -4.9). The crowd prices tomorrow's print from live pump prices; a
  once-a-day published number does not lead it.
- Three more weekly data-release ladders failed on 2026-12-21. All were
  pre-registered, tested at the ask net of fees, and recorded in the
  ledger. The ninth to eleventh non-members:
  - **Mortgage rates** (FRM / KX30YMORTW vs Optimal Blue's daily index):
    149 events, book Brier 0.133 vs model 0.174, taker t 1.2, later half
    negative.
  - **TSA check-ins** (TSAW vs the published days plus a forecast of the
    rest): 201 weeks, Brier 0.098 vs 0.142, taker −2.9c (t −1.55).
  - **Weekly gas** (KXAAAGASW vs AAA daily): 38 events, Brier 0.122 vs
    0.221, taker −2.6c.

  The pattern holds: a free number the crowd can read itself, partial sums
  included, is already in the price. Every reference that cleared the bar
  was a deep market on the identical event. Conviction sizing is ruled out
  too: across every model-vs-price source, return does not rise with the
  gap, and on DraftKings vs Polymarket US it falls
  (`docs/EDGE_BUCKETS_2026-12-21.md`).
- Favorites in news and geopolitics markets are overpriced (-10% to -37%
  with real losses). Do not buy certainty there.
- In-house models lose to the price too. sportsbot's MLB Elo, walk-forward on
  910 settled Kalshi games at real quotes and fees, has no information the
  price lacks (`docs/EDGE_VERDICT_2026-09-23.md`: beta 0.065, t 0.2; market
  Brier 0.2399 vs model 0.2422). Its bootstrapped tennis Elo is worse: on
  1,577 settled Kalshi matches it scores below the base rate (Brier 0.2589
  vs market 0.2024), its bets lose ~18% per bet (t ~ -2.2), and the market
  is right when they disagree (PR #24; sleeve zeroed, provisional ratings
  untradeable). The same MLB model against Polymarket's price (PR #29,
  Result 8: 392-408 games, model Brier 0.2403 vs mid 0.2344, beta -0.95,
  t -1.8) gives the same answer on the second venue, and so does tennis on
  Polymarket (PR #30, Result 9: ~600 priceable rows per lead, model Brier
  0.244 vs mid 0.203, negative taker CLV at 6h and 2h). Calibrated is not
  the same as profitable: score a model against the price it would have
  paid, not against outcomes.
- The weather market already contains the forecast (PR #28, Result 7): the
  regression of (outcome - market) on (NWS - market) over 168 settled
  strike-band rows, clustered by station-day, gives beta +0.036 with a 95%
  CI of [-0.106, +0.222]. Beating climatology is not carrying anything the
  price has not absorbed.
- The Fed rule runs as a recorder, not a trader: `arb-scanner/src/fed_watch.py`
  fires on a decision bucket at >= 0.90 within 7 days when the other venue
  agrees, stores the first price it saw as the entry, and scores rows from
  Kalshi settlements. That settled record is the pre-live-gate evidence; do
  not wire it to an executor before it exists. `arb-scanner/src/cb_watch.py`
  runs the same rule and gates for ECB, BoE, BoJ, BoC, RBA and RBNZ (Kalshi
  `KXCBDECISION*` + Polymarket). A bucket with no Kalshi market is
  `single_venue`, needs a 1.5-day lead (Polymarket's endDate can trail the
  announcement by a day) and is scored apart. A failed Kalshi read skips the
  bank; it must never downgrade it to single-venue. Same rule: records only.
  They run twice daily from `.github/workflows/recorders.yml` (never from a
  chat session: one slept 2026-11-13 .. 12-10 and the December FOMC went
  unrecorded). GitHub starts a scheduled run hours after its cron minute
  (12:51Z asked, 17:21Z .. 21:26Z got), so a row's `detected_at` is the
  hour the run really started, never the schedule's. The live record is the two CSVs on the `records` branch;
  main's copies under `arb-scanner/docs/` are the seed.
  One writer only: a second recorder with its own table gives a meeting a
  second "first" price. The forward record's bar is pre-registered in
  `docs/FED_G10_FORWARD_PREREG_2026-12-10.md`. From 2026-12-16 each new
  `cb_watch` row also stores the bank's free rate-market reference as read at
  the fire (`arb-scanner/src/rate_refs.py`: BoE OIS forward, Montreal Exchange
  one-month CORRA futures, ASX cash-rate futures; `none` for ECB, BoJ and
  RBNZ, `failed` on a bad read). A column for a later test: it gates nothing,
  and it is never backfilled or updated, since a later read knows the decision.
  From 2026-12-21 both recorders also store the firing venue's best bid and
  spread at the fire (`bid`, `book_spread`); the reports score books under
  5c and 5c or wider apart. Same status: a column, not a filter.
- The Fed trade is short volatility: a surprise costs the stake, and one
  loss erases ~40 wins. Zero losses in 18 meetings bounds the surprise rate
  at ~16% (rule of three), six times the 2.4% breakeven, so the sample does
  not prove the trade; the mechanism's longer record does. Size it so a total
  loss changes nothing. It is not a rule for every central bank. Across 15
  banks on Polymarket (EDGE_VERDICT Result 20, `python -m src.cb_study`) it
  fired 87 times, lost 3 (Colombia twice, Israel once, entries at
  0.90–0.94) and returned −0.7%. The G10 banks, whose decisions a deep OIS
  market prices, fired 57 times with 0 losses (bound 5.3%). That split was
  drawn after the losses were seen, so only a forward record can confirm it.
- Informed wallets are a pointer to a source, not a signal to follow
  (EDGE_VERDICT Result 18): the best-CLV MLB wallets trade hours earlier,
  larger and independent of the tape; copying them loses the fee at any
  delay, and a resting-bid follow is ≈ 0 under strict fills but +1.1 to
  +1.8 pt on the fills it gets at the front of the queue (Result 15), so
  queue position decides and only the live touch-maker test measures it.
  Read their
  source (the sharp-line harness) instead. Maker paired positions on crypto
  Up/Down windows lose in every configuration: the leg left unpaired is the
  loser by construction (0 of 701 won).
- In-play MLB is not a feed race anyone outside the stadium wins
  (EDGE_VERDICT Result 23, `sportsbot score-latency`): on 873 scoring plays
  Polymarket's price covers half the move 6 s after the pitch, 8 s before
  MLB's own feed stamps the play, and a taker reading the feed at zero
  delay nets -0.16c per $1 (CI spans zero), going negative within 5 s.
  The NFL is the same (Result 25, `sportsbot nfl-latency`): on 254 scoring
  plays in 82 games, half the move prints 10 s after the snap (90% by
  20 s). A taker at snap + 20 s nets -0.32c, falling to -0.85c by 60 s;
  only sub-10-second information (the stadium) is paid. The NBA is faster
  still (Result 27, `sportsbot nba-latency`): on 6,548 scoring plays in 66
  games a basket is priced 2-3 s after it falls; a taker at +0-2 s nets
  +0.5-0.75c, at +10 s -0.43c. Score every scoring play there, never a
  move-filtered subset (in the NBA that filter selects the scorer's future
  run). Write no in-play taker code for MLB, the NFL or the NBA.
- The touch edge holds on Kalshi too, as an upper bound (EDGE_VERDICT Result 24,
  `sportsbot kalshi-touch`): on 396 settled MLB games a bid one tick under
  each pre-start print earns +0.80 to +0.93c per fill net of the maker fee
  at the front of the queue, and zero (+-0.3c) on strict through-fills, the
  same bracket as Result 15; Result 15 addendum 3 counts the queue in front
  on NHL and the edge goes, so this is an upper bound, never a sizing
  input. Kalshi's MLB tickers are not first pitch: 7 of
  398 ran 0.6-3.5 h late, so baseball starts are pulled to the earlier of
  the venue's time and MLB's schedule (`bot/start_check.py`), never later.
- PnL from hundreds of bets cannot settle an edge claim: per-bet return SD on
  50c binaries is ~1.0, so 2% ROI needs ~10,000 bets (PR #22's power
  analysis). Closing-line value needs ~80-500 observations. Judge strategies
  by CLV against the price paid, not by realized PnL.

---

## Additional modules: polymarket-edge / kalshi-engine / arb-scanner

Everything below applies ONLY to these three directories (an independent
engine suite that predates the sportsbot consolidation — deployed separately,
never importing sportsbot code or vice versa).

Three independent prediction-market engines, deployed together to a Linode box
(97.107.138.196, `/opt/pointless-repo`, systemd). Each module is a standalone
Python 3.10+ project with its own venv, `config.yaml`, `.env`, SQLite DB, and
pytest suite — there is no shared package; a few small modules (`http_util.py`,
`risk.py`) are deliberately copied per project and must be kept in sync when
edited.

| Module | What it does | Money risk |
|---|---|---|
| `polymarket-edge/` | Sportsbook-consensus fair value vs Polymarket order books | dry-run by default |
| `kalshi-engine/` | Pluggable signal-generator substrate + ensemble on Kalshi | dry-run by default |
| `arb-scanner/` | Cross-platform Polymarket↔Kalshi complement arbitrage detection | never trades |

### Commands (run inside a module directory)

```bash
python -m pytest tests -q          # every module
python -m src.main --once --dry-run  # one scan cycle (arb-scanner: --once)
python -m src.report               # calibration vs real settlements (bot/engine)
python -m src.weather_divergence   # bot/engine: forecast vs market-implied temps
python -m src.backtest             # kalshi-engine: replay history offline
python -m src.fed_watch --report   # arb-scanner: FOMC rule state on both venues + settled record
python -m src.cb_watch --report    # arb-scanner: the same rule for the six other G10 banks
```

### Safety invariants — do not weaken

- Live trading needs BOTH `live: true` in config AND `--live` on the CLI.
  Never flip these without running the `pre-live-gate` skill checklist.
- Executors check `RiskGate` before live orders: `data/KILL_SWITCH` file halts
  trading; daily realized-loss limit (`risk.max_daily_loss_usd`) blocks the day.
  The trading loop resolves settlements for open positions every cycle
  (`settle_open_positions`) — the circuit breaker is blind without it.
- Never re-order a market with a `placed%` order; settled positions release
  exposure (`live_exposure` excludes settled tickers/tokens).
- HTTP retries are GET-only except read-only POSTs (CLOB `/prices`); order
  placement must never auto-retry.
- arb-scanner is detect-only. Cross-platform gaps above `max_net_edge` are
  `suspect_match` (wrong-question pairs), not opportunities — judged on the
  GROSS gap, since fees shrink net but never make two questions the same.

### API landmines (all discovered the hard way — tests cover them)

- Kalshi serves string dollar/fixed-point fields (`yes_bid_dollars`,
  `volume_fp`); the old integer-cent fields are None on prod.
- Kalshi `expiration_time` is a far-future legal bound; use `close_time`.
- Kalshi's raw `/markets` feed is buried in auto-generated `KXMVE*` shard
  markets — discover through `/events` (`with_nested_markets=true`).
- Demo-exchange (`demo-api.kalshi.co`) market data is synthetic; public reads
  default to prod (`read_prod: true`) while orders stay on demo.
- `Market.mid` falls back to stale `last_price` on one-sided books: never
  record it as price history; strategies require two-sided books.
- The Odds API meters CREDITS, not requests (free tier 500/month; one h2h
  call per sport per bookmaker-group costs 1) — odds are TTL-cached; don't
  add per-cycle fetches.
- Polymarket CLOB `/prices`: side BUY = best bid, SELL = best ask.
- Polymarket's Data API v1 (`data-api.polymarket.com/trades`, `/activity`, `/positions`,
  `/v1/leaderboard`, ...) was retired on 2026-11-02: every v1 read is `410 Gone`. Use `/v2/...`:
  `condition=` (v2 rejects `market`), cursor pages via `pagination.next_cursor` (v2 rejects
  `offset`), rows inside `{"data": [...]}`, snake_case fields (`token_id`, `condition_id`,
  `proxy_wallet`, `outcome_index`, `transaction_hash`); `/v2/trades` keeps `taker_only=true` by
  default (one row per fill). **v2 has no end-time filter**: `end`, `end_ts`, `before`, `to`,
  `until`, `max_ts` and the rest are silently ignored and the newest prints come back, so a
  port that keeps `end=` scores post-decision prices as "the price before" (look-ahead). Walk
  the newest-first cursor pages back past the timestamp instead; polymarket-edge's
  `src/trades_v2.py` (`last_print_before`) does that and answers None, never a later print,
  when the walk cannot reach it. On v2: the paper tape, `fresh_watch`, `wallet_follow.fetch_trades`
  (so the in-play latency studies) and polymarket-edge's `cb_study` / `calibration_study` /
  `crypto_study`. Still v1 and failing until ported: `wallet_review`, `wallet_scan`,
  `fresh_wallet`, `updown_maker` and the `research/` scripts.
- Polymarket's CLOB `/prices-history` is retired too (`410 Gone`, found
  2026-12-21). The replacement is `data-api.polymarket.com/v2/prices-history`:
  `token_id` plus `start`/`end`, `interval` or `as_of`; `market` is
  rejected. It downsamples old history: a game four months back returns
  only 3-hour (`as_of`) or 12-hour (`interval=max`) buckets, and minute
  buckets come back empty. Past pre-start prices at minute resolution are
  gone. `espn-lines`, `backtest/polymarket_market.py`, `wallet_review`,
  `fresh_wallet` and polymarket-edge's `calibration_study` cannot be re-run
  as built. The forward recorders (prematch, book-lines, queue-log,
  us-tape) are now the only fine-grained Polymarket price record, so never
  let them lapse (`docs/EDGE_BUCKETS_2026-12-21.md`).
- Polymarket's `closedTime` on sports markets is resolution time, not kickoff:
  on tennis it trails `gameStartTime` by a median 14h (p90 21h). Anchor
  every pre-match measurement on `gameStartTime`, skip markets whose start
  is not before their close, and refuse closing prints at the rail
  (outside 0.03-0.97). A `closedTime - 3h` anchor scored in-play and
  post-result prints as the closing line and manufactured an "+18% ROI"
  favourite bias (PR #30) — the same endogeneity as measuring horizons from
  `closedTime` in the resolved-market study.
- Deribit stamps candles (`get_tradingview_chart_data`, DVOL
  `get_volatility_index_data`) by their **open** time; the bar stamped
  15:00Z closes at 15:59. "Last close at or before ts" keyed on those stamps
  hands you the price an hour into the future, which for a digital settling
  on the hour is the settlement price. `HourlySeries` keys bars by close
  time and a test pins it. Check any candle feed's stamp against a finer
  resolution before scoring a model with it.
- Polymarket is not fee-free. Takers pay rate x p x (1 - p) per share, the
  rate set per market in Gamma's `feeSchedule` when `feesEnabled`: 0.03 NFL
  and NBA, 0.05 most other sports, weather and most politics, 0.01 on the
  Fed and other central-bank decision buckets (every open one, read
  2026-12-10; they showed 0.05 in October), 0 where fees are off (most geopolitics) — 92.5% of
  top-event volume pays (EDGE_VERDICT Result 11). Makers pay nothing and get
  a 15-25% rebate. Gamma's raw `takerBaseFee` is not the fee. arb-scanner and
  the Fed recorder read each market's own rate (`BinaryMarket.fee_rate`) and
  assume 0.05, not zero, when Gamma is silent. Cost it in any strategy.
- Live orders use the official `polymarket-client` py-sdk (same SDK as
  sportsbot), lazily imported so dry-run needs nothing installed. The old
  `py-clob-client` is archived/dead — never reintroduce it.

### Conventions

- Config: every knob lives in `config.yaml` with an inline comment; secrets in
  `.env` only (documented in `.env.example`), never committed.
- SQLite is the source of truth for scans/signals/orders/settlements; schema
  changes go in the `SCHEMA` string plus a `PRAGMA table_info` migration.
- Every bug fix lands with a regression test; CI runs all three suites on
  every push (`.github/workflows/tests.yml`).
- Repo skills: `pre-live-gate`, `engine-health` (see `.claude/skills/`).
- `docs/MASTER_PLAN.md` is the roadmap/decision log; update it when adding
  capabilities. Old chat transcripts belong in `docs/chat-imports/`.
