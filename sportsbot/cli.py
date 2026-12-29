"""sportsbot CLI.

  sportsbot fit tennis            # download data, train ratings, save
  sportsbot fit baseball
  sportsbot fit table_tennis
  sportsbot backtest tennis       # walk-forward evaluation
  sportsbot scan                  # one discovery+prediction pass, no orders
  sportsbot run                   # the live/paper loop (what systemd runs)
  sportsbot status                # exposure, PnL, calibration, kill switch
  sportsbot sharp-snapshot        # one Pinnacle/sportsbook line snapshot
  sportsbot sharp-report          # CLV of every decision vs the sharp close
  sportsbot doctor                # go-live preflight (config/DB/keys/network)
  sportsbot reset-kill-switch
"""

from __future__ import annotations

import logging
import os
import sys

import typer
from dotenv import load_dotenv
from rich.console import Console
from rich.table import Table

app = typer.Typer(help="Sports prediction engine + exchange trading bot")
console = Console()

CONFIG_OPT = typer.Option("config/default.yaml", "--config", "-c")


def _setup(config_path: str) -> dict:
    load_dotenv()
    from sportsbot.bot.runner import load_config

    cfg = load_config(config_path)
    log_cfg = cfg.get("logging", {})
    log_file = log_cfg.get("file")
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]
    if log_file:
        os.makedirs(os.path.dirname(log_file) or ".", exist_ok=True)
        handlers.append(logging.FileHandler(log_file))
    logging.basicConfig(
        level=getattr(logging, str(log_cfg.get("level", "INFO")).upper(), logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=handlers,
    )
    return cfg


@app.command()
def fit(sport: str, config: str = CONFIG_OPT,
        start_year: int = typer.Option(2018, help="tennis: first year of history"),
        seasons: int = typer.Option(3, help="baseball: seasons of history"),
        tt_csv: str = typer.Option("", help="table_tennis: results CSV path"),
        tt_days: int = typer.Option(90, help="table_tennis: days of Polymarket history"),
        source: str = typer.Option(
            "auto", help="tennis: sackmann | kalshi | auto (Sackmann, "
                         "falling back to a Kalshi bootstrap if unreachable)"),
        seed_out: str = typer.Option(
            "", help="baseball: also write the fitted ratings (with provenance) to this "
                     "path, e.g. config/seeds/baseball.json, for hosts the Stats API refuses")):
    """Train ratings for one sport and save them to the ratings dir."""
    cfg = _setup(config)
    ratings_dir = cfg.get("storage", {}).get("ratings_dir", "data/ratings")
    os.makedirs(ratings_dir, exist_ok=True)

    if sport == "tennis":
        from datetime import datetime, timezone

        from sportsbot.data.tennis_data import fetch_history, results_from_kalshi
        from sportsbot.engine.tennis import TennisModel

        if source not in ("auto", "sackmann", "kalshi"):
            raise typer.BadParameter("source must be auto | sackmann | kalshi")
        matches, used = [], source
        if source in ("auto", "sackmann"):
            console.print(f"downloading ATP+WTA history {start_year}-present…")
            matches = fetch_history(start_year=start_year)
            used = "sackmann"
        if not matches and source in ("auto", "kalshi"):
            if source == "auto":
                console.print(
                    "[yellow]Sackmann history unreachable (0 matches) — falling back "
                    "to a Kalshi bootstrap. These ratings have NO surface splits and "
                    "only a few months of history; prefer a host that can reach "
                    "raw.githubusercontent.com.[/yellow]")
            console.print("bootstrapping from settled Kalshi ATP/WTA markets…")
            matches = results_from_kalshi()
            used = "kalshi-bootstrap"
        if not matches:
            raise typer.Exit("no tennis history available from any source")

        console.print(f"training on {len(matches)} matches (source: {used})")
        model = TennisModel(
            surface_weight=float(cfg["sports"]["tennis"].get("surface_weight", 0.5)))
        model.fit(matches)
        path = os.path.join(ratings_dir, "tennis.json")
        model.save(path, meta={
            "source": used, "n_matches": len(matches),
            "fitted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "surfaces": used == "sackmann",
        })
        console.print(f"[green]saved {len(model.overall.ratings)} player ratings -> {path}")
    elif sport == "baseball":
        import json
        import shutil
        from datetime import datetime, timezone

        import httpx

        from sportsbot.data.mlb_data import MLBStatsClient
        from sportsbot.engine.baseball import BaseballModel

        path = os.path.join(ratings_dir, "baseball.json")
        seed = os.path.join(cfg.get("storage", {}).get("seeds_dir", "config/seeds"), "baseball.json")
        console.print(f"downloading {seasons} MLB seasons from statsapi.mlb.com…")
        try:
            games = MLBStatsClient().history(seasons=seasons)
        except httpx.HTTPError as exc:
            # The Stats API refuses /schedule from some hosts (406 from a
            # Linode address, 2026-10-13, while /teams answers 200 and the
            # same request succeeds elsewhere). A committed seed, refitted
            # by the daily check-in where the API is reachable, keeps those
            # hosts pricing MLB instead of dropping it as "model unfit".
            if not os.path.exists(seed):
                raise
            try:
                with open(seed) as fh:
                    meta = (json.load(fh) or {}).get("seed_meta", {}) or {}
            except Exception:
                meta = {}
            console.print(
                f"[yellow]MLB Stats API refused this host ({type(exc).__name__}: "
                f"{str(exc)[:120]}). Installing the committed seed ratings from {seed} "
                f"(fitted {meta.get('fitted_at', 'unknown date')} on "
                f"{meta.get('n_games', '?')} games) instead; the daily check-in "
                "refreshes that seed where the API answers.[/yellow]")
            shutil.copyfile(seed, path)
            console.print(f"[green]installed seed ratings -> {path}")
            return
        console.print(f"training on {len(games)} games")
        model = BaseballModel(
            home_advantage=float(cfg["sports"]["baseball"].get("home_advantage_elo", 24.0)))
        model.fit(games)
        model.save(path)
        console.print(f"[green]saved {len(model.elo.ratings)} team ratings -> {path}")
        if seed_out:
            model.save(seed_out)
            with open(seed_out) as fh:
                payload = json.load(fh)
            payload["seed_meta"] = {
                "fitted_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "n_games": len(games), "seasons": seasons,
                "source": "statsapi.mlb.com via sportsbot fit baseball --seed-out"}
            with open(seed_out, "w") as fh:
                json.dump(payload, fh)
            console.print(f"[green]seed written -> {seed_out}")
    elif sport == "table_tennis":
        from sportsbot.data.tabletennis_data import load_csv, results_from_polymarket
        from sportsbot.engine.tabletennis import TableTennisModel

        if tt_csv:
            results = load_csv(tt_csv)
            console.print(f"loaded {len(results)} results from {tt_csv}")
        else:
            console.print(f"bootstrapping from resolved Polymarket markets ({tt_days}d)…")
            results = results_from_polymarket(days_back=tt_days)
            console.print(f"collected {len(results)} resolved matches")
        model = TableTennisModel()
        model.fit(results)
        path = os.path.join(ratings_dir, "tabletennis.json")
        model.save(path)
        console.print(f"[green]saved {len(model.elo.ratings)} player ratings -> {path}")
    else:
        raise typer.BadParameter("sport must be tennis | baseball | table_tennis")


@app.command()
def backtest(sport: str, config: str = CONFIG_OPT,
             start_year: int = typer.Option(2015),
             seasons: int = typer.Option(4),
             tt_csv: str = typer.Option("")):
    """Walk-forward evaluation with realistic benchmarks."""
    _setup(config)
    if sport == "tennis":
        from sportsbot.backtest import walk_forward_tennis
        from sportsbot.data.tennis_data import fetch_history

        matches = fetch_history(start_year=start_year)
        rpt = walk_forward_tennis(matches)
        console.print(f"[bold]tennis[/bold] {rpt.summary()}")
        console.print("benchmarks: Elo ~0.60-0.63 log loss / 64-66% acc; "
                      "Pinnacle close ~0.58-0.60")
    elif sport == "baseball":
        from sportsbot.backtest import walk_forward_mlb
        from sportsbot.data.mlb_data import MLBStatsClient

        games = MLBStatsClient().history(seasons=seasons)
        rpt = walk_forward_mlb(games)
        console.print(f"[bold]mlb[/bold] {rpt.summary()}")
        console.print("benchmarks: always-home 0.689; good models 0.66-0.68; "
                      "closing lines 0.65-0.67")
    elif sport == "table_tennis":
        from sportsbot.backtest import walk_forward_tt
        from sportsbot.data.tabletennis_data import load_csv, results_from_polymarket

        results = load_csv(tt_csv) if tt_csv else results_from_polymarket(days_back=120)
        rpt = walk_forward_tt(results, warmup=min(500, len(results) // 3))
        console.print(f"[bold]table tennis[/bold] {rpt.summary()}")
    else:
        raise typer.BadParameter("sport must be tennis | baseball | table_tennis")
    for b in rpt.bins:
        console.print(f"  bin {b['lo']:.1f}-{b['hi']:.1f}: n={b['n']:>5} "
                      f"pred={b['mean_pred']:.3f} obs={b['observed']:.3f}")


@app.command()
def scan(config: str = CONFIG_OPT):
    """One discovery+prediction pass; prints opportunities, places no orders."""
    cfg = _setup(config)
    from sportsbot.bot.runner import Runner
    from sportsbot.bot.strategy import evaluate_market

    runner = Runner(cfg)
    sports = cfg.get("scan", {}).get("sports", [])
    table = Table(title="scan results")
    for col in ("market", "sport", "model p", "mid", "edge", "side", "stake"):
        table.add_column(col)
    markets = []
    for s in sports:
        try:
            markets.extend(runner.data_client.list_sports_markets(s))
        except Exception as exc:
            console.print(f"[red]{s} discovery failed: {exc}")
    scanned = runner.scanner.scan(markets)
    console.print(f"{len(markets)} markets, {len(scanned)} matched to models")
    exposure = runner.store.exposure_by(mode=runner.mode)
    for sm in scanned:
        try:
            quote = runner.exchange.get_quote(sm.market)
        except Exception:
            continue
        intent = evaluate_market(sm.market, quote, sm.prediction, runner.staking,
                                 runner.strategy, runner.fee_fn, exposure)
        mid = quote.mid
        table.add_row(
            (sm.market.slug or sm.market.market_id)[:48],
            sm.market.sport.value if sm.market.sport else "?",
            f"{sm.prediction.prob_yes:.3f}",
            f"{mid:.3f}" if mid is not None else "-",
            f"{intent.edge:.3f}" if intent else "-",
            intent.side.value if intent else "-",
            f"${intent.price * intent.size:.2f}" if intent else "-",
        )
    console.print(table)


@app.command()
def run(config: str = CONFIG_OPT):
    """The main loop (systemd entry point)."""
    cfg = _setup(config)
    from sportsbot.bot.runner import Runner

    Runner(cfg).run_forever()


def _category_report(cfg: dict, store, mode: str | None = None) -> dict:
    """Per-category performance + adaptive-layer state from config + store,
    for one book when `mode` is given."""
    from sportsbot.bot.positions import category_report

    bank = cfg.get("bankroll", {})
    sports_cfg = cfg.get("sports", {})
    return category_report(
        store.settled_bets(limit=1_000_000, mode=mode),
        cfg.get("adaptive", {}),
        float(bank.get("min_edge", 0.03)),
        float(bank.get("max_stake_per_market", 50.0)),
        {k: float(v["min_edge_override"]) for k, v in sports_cfg.items()
         if isinstance(v, dict) and "min_edge_override" in v},
        {k: float(v["max_stake_override"]) for k, v in sports_cfg.items()
         if isinstance(v, dict) and "max_stake_override" in v},
        float(bank.get("kelly_multiplier", 0.25)),
        float(cfg.get("risk", {}).get("max_drawdown", 250.0)),
    )


def _count_from(cfg: dict):
    from sportsbot.bot.fresh import count_from
    return count_from(cfg.get("risk", {}).get("count_from"))


def _effective_mode(cfg: dict) -> str:
    """The book a config actually writes: live only with BOTH switches."""
    # The book to READ (status, allocation, board). Reporting places no orders,
    # so it takes the two switches only; the commit pin gates trading, in
    # runner.build_exchange and Runner (sportsbot/bot/livegate.py).
    import os
    live = cfg.get("mode", "paper") == "live" and os.environ.get("SPORTSBOT_LIVE") == "1"
    return "live" if live else "paper"


@app.command()
def allocation(config: str = CONFIG_OPT,
               account: str = typer.Option("", help="sim | real (default: the book this config trades)")):
    """Which strategy arms may risk money right now, how much, and why
    (bot/portfolio.py). The operator's levers live in the file named by
    `allocation.path` (config/allocation.yaml by default). Offline."""
    cfg = _setup(config)
    from sportsbot.bot.ledger import account_equity
    from sportsbot.bot.portfolio import (
        allocate_arms,
        effective_bankroll,
        load_allocation,
        running_arms_for,
        summarise_for_dashboard,
    )
    from sportsbot.dashboard import starting_balance
    from sportsbot.data.store import Store

    acct = account or ("real" if _effective_mode(cfg) == "live" else "sim")
    mode = {"sim": "paper", "real": "live"}[acct]
    store = Store(cfg.get("storage", {}).get("sqlite_path", "data/sportsbot.sqlite"))
    path = str(cfg.get("allocation", {}).get("path", "config/allocation.yaml"))
    alloc_cfg = load_allocation(path)
    eq = account_equity(store, acct, starting_balance(cfg, acct))
    bankroll = effective_bankroll(alloc_cfg, float(cfg.get("bankroll", {}).get("amount", 100.0)),
                                  eq["equity"])
    try:
        running = running_arms_for(cfg)
    except ValueError:
        running = set()
    fees = store.get_kv("fees_verified")
    port = allocate_arms(bankroll, cfg, alloc_cfg,
                         store.settled_bets(limit=1_000_000, mode=mode),
                         running,
                         fees_verified=isinstance(fees, dict) and bool(fees.get("verified")),
                         mode=mode, count_from=_count_from(cfg))
    console.print(f"[{acct}] {path}: bankroll ${bankroll:.2f} ({alloc_cfg.bankroll_mode}); "
                  f"allocated ${port['allocated']:.2f} of a ${port['total_cap']:.2f} cap")
    table = Table(title="arms (funded first)")
    for col in ("arm", "budget", "source", "running", "learn", "CLV n", "mean CLV"):
        table.add_column(col)
    for r in summarise_for_dashboard(port):
        if not (r["budget"] > 0 or r["running"]):
            continue
        table.add_row(r["arm"], f"${r['budget']:.2f}", str(r["source"]),
                      "yes" if r["running"] else "no", "yes" if r["learn"] else "no",
                      str(r["n_clv"]),
                      "—" if r["mean_clv"] is None else f"{r['mean_clv']:+.4f}")
    console.print(table)


@app.command()
def status(config: str = CONFIG_OPT):
    """Exposure, PnL, calibration, per-category performance, kill switch."""
    cfg = _setup(config)
    from sportsbot.core.calibration import BetRecord, PerformanceTracker
    from sportsbot.data.store import Store

    store = Store(cfg.get("storage", {}).get("sqlite_path", "data/sportsbot.sqlite"))
    # The book this config trades, not everything in the file: a live
    # config's status must not mix in the paper book's rows.
    mode = _effective_mode(cfg)
    exp = store.exposure_by(mode=mode)
    console.print(f"[{mode}] open exposure: ${exp['total']:.2f} across "
                  f"{exp['open_positions']} positions {exp['by_sport']}")
    tracker = PerformanceTracker()
    # settled_bets() is newest first; drawdown is a path statistic and must
    # be walked oldest first or peak-to-trough comes out of a reversed path.
    for r in reversed(store.settled_bets(limit=1_000_000, mode=mode)):
        tracker.add(BetRecord(
            market_id=r["market_id"], side=r["side"], model_prob=r["model_prob"],
            entry_price=r["entry_price"], stake=r["stake"],
            closing_price=r.get("closing_price"), outcome=r.get("outcome"),
            pnl=r.get("pnl"),
        ))
    console.print(tracker.summary())
    console.print(f"max drawdown: ${tracker.drawdown():.2f}")

    rep = _category_report(cfg, store, mode=mode)
    if rep["by_sport"]:
        table = Table(title="per category (adaptive layer state)")
        for col in ("sport", "bets", "PnL", "mean CLV", "hit", "state",
                    "min edge", "stake cap"):
            table.add_column(col)
        for sport, d in rep["by_sport"].items():
            table.add_row(
                sport, str(d["n"]), f"${d['pnl']:.2f}",
                "—" if d["mean_clv"] is None else f"{d['mean_clv']:+.4f}",
                "—" if d["hit_rate"] is None else f"{d['hit_rate']:.1%}",
                "[yellow]tightened[/yellow]" if d["tightened"] else "normal",
                f"{d['min_edge']:.3f}", f"${d['max_stake']:.0f}",
            )
        console.print(table)
    console.print(f"effective Kelly multiplier: {rep['effective_kelly']:.4f} "
                  f"(drawdown ${rep['current_drawdown']:.2f} below peak)")
    from sportsbot.bot.markout import markout_report

    mk = markout_report(store, mode=mode)
    if mk["by_sport"]:
        t3 = Table(title=f"fill markouts (cents/share after our fills; {mk['n_fills']} fills)")
        hs = sorted({h for v in mk["by_sport"].values() for h in v})
        t3.add_column("sport")
        for h in hs:
            t3.add_column(f"+{h}s" if h < 60 else f"+{h // 60}m")
        for sport, cells in sorted(mk["by_sport"].items()):
            t3.add_row(sport, *["—" if not cells.get(h) or cells[h]["mean_cents"] is None
                                else f"{cells[h]['mean_cents']:+.2f} (n {cells[h]['n']})" for h in hs])
        console.print(t3)
    from sportsbot.bot.fresh import before, counted

    since = _count_from(cfg)
    if since is not None:
        rows = counted(store.settled_bets(limit=1_000_000, mode=mode), since)
        console.print(f"since the fresh start ({since:%Y-%m-%d %H:%M} UTC), what the loss limits count: "
                      f"{len(rows)} bets, ${sum(float(r.get('pnl') or 0) for r in rows):+.2f}")
    ks = store.get_kv("kill_switch_tripped", False)
    if isinstance(ks, dict) and before(ks.get("at"), since):
        ks = False
    console.print(f"kill switch: {ks or 'clear'}")


@app.command("sharp-snapshot")
def sharp_snapshot(config: str = CONFIG_OPT,
                   sports: str = typer.Option("baseball,tennis",
                                              help="comma-separated sports"),
                   force: bool = typer.Option(False, help="ignore the interval")):
    """Take one budgeted sportsbook snapshot (The Odds API) and store it.

    Needs ODDS_API_KEY in the environment. Credits, not requests, are
    metered: one call per sport key per snapshot."""
    cfg = _setup(config)
    from sportsbot.core.types import Sport
    from sportsbot.data.store import Store
    from sportsbot.signals.sharp import (
        ODDS_API_KEY_ENV,
        OddsApiClient,
        SharpCollector,
        SharpConfig,
    )

    key = os.environ.get(ODDS_API_KEY_ENV, "").strip()
    if not key:
        console.print(f"[red]{ODDS_API_KEY_ENV} not set[/red] — nothing fetched")
        raise typer.Exit(code=1)
    store = Store(cfg.get("storage", {}).get("sqlite_path", "data/sportsbot.sqlite"))
    coll = SharpCollector(store, SharpConfig.from_cfg(cfg), OddsApiClient(key))
    wanted = [Sport(x.strip()) for x in sports.split(",") if x.strip()]
    console.print(coll.snapshot(wanted, force=force))


@app.command("digest")
def digest(config: str = CONFIG_OPT,
           post: bool = typer.Option(False, help="also post to SPORTSBOT_DISCORD_WEBHOOK")):
    """The daily three lines per book (equity, touch arm, distance to the
    bar); `--post` sends them to the webhook when one is configured."""
    cfg = _setup(config)
    from sportsbot.bot import alerts
    from sportsbot.bot.ledger import ACCOUNTS
    from sportsbot.dashboard import edge_bar_rows, starting_balance
    from sportsbot.data.store import Store

    store = Store(cfg.get("storage", {}).get("sqlite_path", "data/sportsbot.sqlite"))
    today_rows = [r for r in edge_bar_rows(store, "sim", days=1)]
    touch = alerts.touch_today(store)
    import os

    from sportsbot.substrate_bridge.fresh_watch import status_line
    data_dir = os.path.dirname(cfg.get("storage", {}).get("sqlite_path", "data/sportsbot.sqlite")) or "."
    from sportsbot.signals.book_lines import status_line as book_status
    forward = [x for x in (book_status(os.path.join(data_dir, "book_lines.sqlite")),
                           status_line(os.path.join(data_dir, "fresh_watch.sqlite"))) if x]
    texts = []
    for acct, mode in ACCOUNTS.items():
        texts.append(alerts.digest_text(store, acct, mode, starting_balance(cfg, acct),
                                        touch=touch if acct == "sim" else None,
                                        edge_rows=today_rows if acct == "sim" else None,
                                        extra=forward if acct == "sim" else None))
    text = "\n".join(texts)
    console.print(text)
    if post:
        sent = alerts.notify("digest", text, dedupe_seconds=0.0)
        console.print("posted" if sent else "not posted (no webhook configured, or it failed)")


@app.command("board-serve")
def board_serve(directory: str = typer.Option("data", help="where board.html is rendered"),
                port: int = typer.Option(8001, help="localhost port for Tailscale Serve to proxy"),
                host: str = typer.Option("127.0.0.1", help="bind address; keep it local")):
    """Serve board.html / dashboard.html (nothing else) on localhost, for
    `tailscale serve --set-path /sportsbot http://127.0.0.1:PORT`."""
    from sportsbot.boardserve import serve

    serve(directory=directory, port=port, host=host)


@app.command("recover-fills")
def recover_fills_cmd(config: str = CONFIG_OPT,
                      since: str = typer.Option(..., help="ISO time: orders placed from here on"),
                      apply: bool = typer.Option(False, "--apply",
                                                 help="book what it finds (default: list only)")):
    """Fills the venue shows on orders this live book closed without one
    (2026-12-21: the Polymarket US client had no single-order read, so
    filled orders were recorded as expired). Reads the venue only: places
    and cancels nothing. Run it with the live unit stopped."""
    cfg = _setup(config)
    from sportsbot.bot.executor import Executor
    from sportsbot.data.store import Store

    if cfg.get("mode") != "live":
        console.print("[red]recover-fills is for a live config's book (mode: live)")
        raise typer.Exit(code=1)
    venue = cfg.get("exchange")
    if venue == "polymarket_us":
        from sportsbot.exchanges.polymarket_us import PolymarketUSClient
        client = PolymarketUSClient()
    elif venue == "kalshi":
        from sportsbot.exchanges.kalshi import KalshiClient
        client = KalshiClient()
    else:
        console.print(f"[red]no live order read-back for exchange {venue!r}")
        raise typer.Exit(code=1)
    if not getattr(client, "has_credentials", True):
        console.print("[red]venue keys not set: the order read-back needs them")
        raise typer.Exit(code=1)
    store = Store(cfg.get("storage", {}).get("sqlite_path", "data/sportsbot.sqlite"))
    found = Executor(client, store, mode="live").recover_fills(since, apply=apply)
    for f in found:
        console.print(f"{f['placed']}  {f['order_id']}  {f['market_id']}  {f['side']} @ "
                      f"{f['price']:.3f}  booked {f['booked']:.2f} -> venue {f['venue_filled']:.2f}")
    by_market: dict[str, float] = {}
    for f in found:
        key = f"{f['market_id']} {f['side']}"
        by_market[key] = by_market.get(key, 0.0) + f["increment"]
    for key, size in sorted(by_market.items()):
        console.print(f"  {key}: +{size:.2f} contracts")
    console.print(f"{len(found)} order(s) with unbooked fills, "
                  f"${sum(f['increment'] * f['price'] for f in found):.2f} at cost; "
                  + ("booked." if apply else "nothing written (add --apply to book them)."))


@app.command("maker-report")
def maker_report_cmd(config: str = CONFIG_OPT,
                     mode: str = typer.Option("paper", help="bets book to grade (paper | live)"),
                     signal: str = typer.Option("touch", help="arm signal to read out")):
    """Read out the maker fill-share test (docs/MAKER_TEST.md): fill share
    against the tape rule, CLV per fill with a clustered interval, and
    adverse selection by wait. Offline; reads the orders and bets tables."""
    cfg = _setup(config)
    from sportsbot.bot.maker_report import format_maker_report, maker_report
    from sportsbot.data.store import Store

    store = Store(cfg.get("storage", {}).get("sqlite_path", "data/sportsbot.sqlite"))
    console.print(format_maker_report(maker_report(store, signal=signal, mode=mode)))


@app.command("sharp-report")
def sharp_report(config: str = CONFIG_OPT,
                 account: str = typer.Option("sim", help="decision feed to grade"),
                 mode: str = typer.Option("paper", help="bets book to grade"),
                 since: str = typer.Option(None, help="ISO timestamp lower bound"),
                 no_write: bool = typer.Option(False, help="don't persist sharp closes")):
    """Grade every decision and bet against the sharp (Pinnacle) close.

    The pass criterion is pre-registered: >= 1,000 graded decisions and a
    mean net CLV on taken bets whose event-clustered 95% CI excludes zero.
    """
    cfg = _setup(config)
    from sportsbot.data.store import Store
    from sportsbot.signals.sharp import SharpConfig, format_report, run_report

    store = Store(cfg.get("storage", {}).get("sqlite_path", "data/sportsbot.sqlite"))
    scfg = SharpConfig.from_cfg(cfg)
    rep = run_report(store, scfg, account=account, mode=mode, since_ts=since,
                     write=not no_write)
    console.print(format_report(rep, scfg))
    credits = store.get_kv("sharp:credits_remaining")
    last = store.get_kv("sharp:last_snapshot_ts")
    console.print(f"last snapshot: {last or 'never'}; credits remaining: "
                  f"{credits if credits is not None else 'unknown'}")


@app.command("wallet-follow")
def wallet_follow(sport: str = typer.Argument("baseball", help="baseball | tennis | hockey | basketball | football"),
                  days: int = typer.Option(60, help="resolved-market lookback"),
                  max_games: int = typer.Option(2000, help="highest-volume games kept"),
                  top: int = typer.Option(20, help="wallets followed"),
                  min_trades: int = typer.Option(20, help="train trades a wallet needs"),
                  delay: float = typer.Option(30.0, help="seconds before the copy print"),
                  train_frac: float = typer.Option(0.7),
                  fee_rate: float = typer.Option(0.05, help="Polymarket taker rate (Gamma feeSchedule: 0.05 on MLB/ATP moneylines)"),
                  maker: bool = typer.Option(False, help="also test a resting-bid (maker) follow, strict fills"),
                  maker_ticks: int = typer.Option(1, help="maker copy rests this many ticks under the wallet's price")):
    """Is Polymarket taker flow informed, and can the best wallets be copied
    after fees? Public trade tape, pre-game only, time-split ranking. Data only."""
    _setup("config/default.yaml")
    from sportsbot.backtest import wallet_follow as wf
    from sportsbot.backtest.polymarket_market import fetch_resolved

    games = [g for g in fetch_resolved(sport, days=days) if g.condition_id]
    games.sort(key=lambda g: -g.volume)
    games = sorted(games[:max_games], key=lambda g: g.start_ts)
    console.print(f"{len(games)} resolved {sport} games; fetching taker tapes…")
    tapes = {g.condition_id: wf.orient(wf.fetch_trades(g.condition_id), g)
             for g in games}
    res = wf.run(games, tapes, train_frac=train_frac, top=top,
                 min_trades=min_trades, delay=delay, fee_rate=fee_rate, maker=maker,
                 maker_ticks=maker_ticks)
    console.print(wf.format_report(res, sport))


@app.command("maker-flow")
def maker_flow(sport: str = typer.Argument("baseball", help="baseball | tennis"),
               days: int = typer.Option(60, help="resolved-market lookback"),
               max_games: int = typer.Option(2000, help="highest-volume games kept")):
    """Is the maker side of Polymarket's pre-game taker flow paid, and where?
    CLV to close and settlement P&L by trailing VPIN, fill size, price. Data only."""
    _setup("config/default.yaml")
    from sportsbot.backtest import maker_flow as mf
    from sportsbot.backtest import wallet_follow as wf
    from sportsbot.backtest.polymarket_market import fetch_resolved

    games = [g for g in fetch_resolved(sport, days=days) if g.condition_id]
    games.sort(key=lambda g: -g.volume)
    games = sorted(games[:max_games], key=lambda g: g.start_ts)
    tapes = {g.condition_id: wf.orient(wf.fetch_trades(g.condition_id), g) for g in games}
    console.print(mf.format_report(mf.run(games, tapes), sport))


@app.command("score-latency")
def score_latency(days: int = typer.Option(45, help="resolved-market lookback"),
                  max_games: int = typer.Option(200, help="highest-volume games kept"),
                  min_jump: float = typer.Option(0.04, help="smallest price move that counts"),
                  out: str = typer.Option("", help="write the per-play rows to this CSV")):
    """Does Polymarket's in-play MLB price move before the official feed
    records a run, and what is left for a taker reading the feed? Data only."""
    _setup("config/default.yaml")
    import csv
    from datetime import timedelta

    import httpx

    from sportsbot.backtest import score_latency as sl
    from sportsbot.backtest import wallet_follow as wf
    from sportsbot.backtest.polymarket_market import fetch_resolved

    games = [g for g in fetch_resolved("baseball", days=days) if g.condition_id]
    games = sorted(sorted(games, key=lambda g: -g.volume)[:max_games], key=lambda g: g.start_ts)
    if not games:
        console.print("no resolved games")
        return
    http = httpx.Client(timeout=60, headers=sl.UA)
    sched = sl.schedule(games[0].date - timedelta(days=1), games[-1].date + timedelta(days=1), http)
    feeds, tapes = {}, {}
    for g in games:
        pk = sl.match(g, sched)
        feed = sl.fetch_feed(pk, http) if pk is not None else None
        if feed:
            feeds[g.condition_id] = feed
            tapes[g.condition_id] = wf.orient(wf.fetch_trades(g.condition_id), g)
    rows = sl.run(games, tapes, feeds, min_jump=min_jump)
    console.print(sl.format_report(rows, len(feeds)))
    if out:
        fields = ["game", "event", "inning", "pre", "post", "jump", "feed_vs_pitch",
                  "half_vs_pitch", "half_vs_feed"] + [f"resid_{int(x)}s" for x in sl.LAGS]
        with open(out, "w", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=fields)
            w.writeheader()
            for r in rows:
                w.writerow({**{k: (round(r[k], 4) if isinstance(r[k], float) else r[k])
                               for k in fields[:9]},
                            **{f"resid_{int(x)}s": round(r["resid"][x], 4)
                               for x in sl.LAGS if x in r["resid"]}})


@app.command("nfl-latency")
def nfl_latency(days: int = typer.Option(45, help="resolved-market lookback"),
                max_games: int = typer.Option(200, help="highest-volume games kept")):
    """How fast Polymarket prices an NFL score against ESPN's play-by-play
    snap stamps, and what a taker reading the feed could still earn. Data only."""
    _setup("config/default.yaml")
    from sportsbot.backtest import nfl_latency as nl

    games, tapes, plays = nl.collect(days=days, max_games=max_games)
    console.print(nl.format_report(nl.run(games, tapes, plays), len(plays)))


@app.command("nba-latency")
def nba_latency(days: int = typer.Option(14, help="resolved-market lookback"),
                max_games: int = typer.Option(200, help="highest-volume games kept")):
    """NBA in-play taker vs ESPN's play-by-play stamps: buy the scorer's
    side L s after each basket, marked 1-3 min later and to settlement. Data only."""
    _setup("config/default.yaml")
    from sportsbot.backtest import nba_latency as nb

    games, tapes, plays = nb.collect(days=days, max_games=max_games)
    console.print(nb.format_report(nb.taker_rows(games, tapes, plays), len(plays)))


@app.command("kalshi-touch")
def kalshi_touch(games: int = typer.Option(400, help="most recent settled games"),
                 sample: int = typer.Option(80_000, help="pre-start prints sampled"),
                 series: str = typer.Option("KXMLBGAME", help="KXMLBGAME or KXNBAGAME"),
                 since: str = typer.Option("", help="KXNBAGAME: first tip date kept, YYYY-MM-DD")):
    """Result 15's touch-maker baseline on Kalshi's public tape (MLB, or
    NBA per docs/NBA_TOUCH_PREREG_2026-12-22.md): fill rate and CLV per
    fill, front-of-queue and strict-through. Data only."""
    _setup("config/default.yaml")
    from datetime import timedelta

    import httpx

    from sportsbot.backtest import kalshi_touch as kt
    from sportsbot.backtest import score_latency as sl
    from sportsbot.backtest.kalshi_market import fetch_settled_games
    from sportsbot.exchanges.kalshi import KalshiClient, kalshi_maker_fee_per_share

    client = KalshiClient(env="prod")
    if series == "KXNBAGAME":
        _kalshi_touch_nba(client, games, sample, since)
        return
    if series != "KXMLBGAME":
        console.print(f"unsupported series {series}")
        raise typer.Exit(1)
    gs = [g for g in fetch_settled_games(client, "KXMLBGAME") if g.start_ts][-games:]
    if not gs:
        console.print("no settled games")
        return
    sched = sl.schedule(gs[0].date - timedelta(days=2), gs[-1].date + timedelta(days=2),
                        httpx.Client(timeout=60, headers=sl.UA))
    anchored = kt.anchor_starts(gs, sched)
    tapes = {g.home_ticker: kt.fetch_tape(client, g.home_ticker) for g in anchored}
    anchored = [g for g in anchored if tapes.get(g.home_ticker)]
    res = kt.run(anchored, tapes, lambda p, t: kalshi_maker_fee_per_share(t), sample=sample)
    console.print(kt.format_report(res, "net of kalshi_maker_fee_per_share"))


def _kalshi_touch_nba(client, games: int, sample: int, since: str) -> None:
    """The pre-registered NBA run: ESPN-anchored tips, a 9 h pre-tip tape,
    rests in the live arm's 8 h .. 10 min window (primary) and anywhere in
    the tape (secondary), and the earlier/later halves of the bar."""
    from datetime import datetime, timedelta, timezone

    import httpx

    from sportsbot.backtest import kalshi_touch as kt
    from sportsbot.backtest.kalshi_market import fetch_settled_games
    from sportsbot.exchanges.kalshi import kalshi_maker_fee_per_share

    cut = datetime.fromisoformat(since or "2026-10-20").replace(tzinfo=timezone.utc)
    gs = [g for g in fetch_settled_games(client, "KXNBAGAME", max_pages=80)
          if g.start_ts and g.date >= cut][-games:]
    if not gs:
        console.print("no settled games")
        return
    sched = kt.nba_schedule(gs[0].date - timedelta(days=1), gs[-1].date + timedelta(days=1),
                            httpx.Client(timeout=60))
    anchored = kt.anchor_on_schedule(gs, sched)
    tapes = {g.home_ticker: kt.fetch_tape(client, g.home_ticker, min_ts=g.start_ts - 9 * 3600,
                                          max_ts=g.start_ts) for g in anchored}
    anchored = sorted((g for g in anchored if tapes.get(g.home_ticker)), key=lambda g: g.start_ts)
    fee = lambda p, t: kalshi_maker_fee_per_share(t)  # noqa: E731
    note = "net of kalshi_maker_fee_per_share"
    console.print(f"{len(gs)} settled games since {cut.date()}, {len(anchored)} matched to "
                  f"ESPN with a tape")
    primary = kt.run(anchored, tapes, fee, sample=sample, window=(8 * 3600, 600))
    console.print(kt.format_report(primary, note, "PRIMARY Kalshi NBA (rests 8 h..10 min)"))
    console.print(kt.format_report(kt.run(anchored, tapes, fee, sample=sample, window=None),
                                   note, "SECONDARY Kalshi NBA (rests anywhere in 9 h)"))
    half = len(anchored) // 2
    for name, part in (("earlier half", anchored[:half]), ("later half", anchored[half:])):
        r = kt.run(part, tapes, fee, sample=sample, window=(8 * 3600, 600))
        d = r[("cancel 120 s", "front")]
        console.print(f"{name}: {len(part)} games, front 120 s net {kt._ci(d['net'])}, "
                      f"{d['markets']} markets")


@app.command("updown-maker")
def updown_maker(days: float = typer.Option(7.0, help="resolved BTC 5-minute windows to replay"),
                 workers: int = typer.Option(8, help="parallel fetches")):
    """Maker version of the Up/Down paired-position strategies: resting bids
    on both sides, strict fills from the public taker tape. Data only."""
    _setup("config/default.yaml")
    from sportsbot.backtest import updown_maker as um

    windows = um.fetch_recent(days, workers=workers)
    console.print(um.format_grid(um.grid(windows), windows))


@app.command("substrate-export")
def substrate_export(config: str = CONFIG_OPT,
                     out: str = typer.Option("data/substrate_events.csv"),
                     resolve: bool = typer.Option(True, help="fetch outcomes for unbet markets")):
    """Export bot predictions/outcomes to the substrate ingest.py schema
    (substrate/ milestone 1)."""
    cfg = _setup(config)
    from sportsbot.bot.runner import build_exchange
    from sportsbot.data.store import Store
    from sportsbot.substrate_bridge import export_events_csv

    store = Store(cfg.get("storage", {}).get("sqlite_path", "data/sportsbot.sqlite"))
    data_client = build_exchange(cfg)[1] if resolve else None
    summary = export_events_csv(store, out, data_client=data_client)
    console.print(summary)


@app.command("weather-snapshot")
def weather_snapshot(config: str = CONFIG_OPT,
                     loop: int = typer.Option(0, help="seconds between passes; 0 = once"),
                     export: str = typer.Option("", help="also export ingest CSV to this path")):
    """Kalshi weather-dailies decision-time snapshots (substrate milestone 2).
    Read-only public data; shadow mode by protocol."""
    _setup(config)
    from sportsbot.substrate_bridge import WeatherSnapshotService

    svc = WeatherSnapshotService()
    if loop > 0:
        svc.run_loop(interval_seconds=loop)
    else:
        console.print(svc.snapshot_once())
    if export:
        console.print(svc.export_ingest_csv(export))


@app.command("weather-score")
def weather_score(config: str = CONFIG_OPT,
                  db: str = typer.Option("data/weather_snapshots.sqlite")):
    """Decision-time Brier per arm on settled weather markets: coin vs
    climatology vs NWS forecast vs market. Offline (cached climatology)."""
    _setup(config)
    from rich.table import Table

    from sportsbot.substrate_bridge.kalshi_weather import score_arms

    res = score_arms(db)
    for label, row in [("all settled", res["all"]),
                       *[(f"cohort {d}", r) for d, r in res["by_day"].items()],
                       ("NWS-covered (like-for-like)", res["nws_covered"])]:
        if not row["n"]:
            console.print(f"[dim]{label}: no settled rows[/dim]")
            continue
        t = Table(title=f"{label} — n={row['n']}, base rate {row['base_rate']:.3f}")
        t.add_column("arm")
        t.add_column("Brier", justify="right")
        t.add_column("n", justify="right")
        t.add_row("coin", f"{row['coin']:.4f}", str(row["n"]))
        for arm in ("climatology", "nws", "market"):
            t.add_row(arm,
                      "—" if row[arm] is None else f"{row[arm]:.4f}",
                      str(row[f"{arm}_n"]))
        console.print(t)


@app.command("board")
def board(config: str = CONFIG_OPT,
          out: str = typer.Option("data/board.html", help="output HTML file"),
          refresh: int = typer.Option(60, help="page auto-refresh seconds; 0 = off"),
          loop: int = typer.Option(0, help="rebuild every N seconds; 0 = once"),
          artifact_out: str = typer.Option("", help="also write the publishable fragment (title/style/body only) here")):
    """Trading dashboard: sim vs real book, equity, decisions, allocation, gate.

    A view, not a control — it cannot start live trading (that still needs
    `mode: live` plus SPORTSBOT_LIVE=1 on the host). Offline; no orders."""
    import time as _time

    from sportsbot.dashboard import build
    from sportsbot.data.store import Store

    cfg = _setup(config)
    store = Store(cfg.get("storage", {}).get("sqlite_path", "data/sportsbot.sqlite"))
    while True:
        console.print(build(cfg, store, out, refresh=refresh,
                            fragment_path=artifact_out or None))
        if loop <= 0:
            break
        _time.sleep(max(5, loop))


@app.command("twobook-log")
def twobook_log(config: str = CONFIG_OPT,
                minutes: float = typer.Option(30.0, help="how long to sample"),
                interval: float = typer.Option(20.0, help="seconds between passes"),
                sports: str = typer.Option("tennis,baseball"),
                max_pairs: int = typer.Option(40, help="pairs per sport, highest Polymarket volume first"),
                db: str = typer.Option("data/twobook.sqlite")):
    """Log both order books for matches listed on Kalshi AND Polymarket.
    Data only (substrate_bridge): public reads, no orders, nothing wired to
    the strategy. Answers whether Polymarket's book lags Kalshi's."""
    _setup(config)
    from sportsbot.substrate_bridge.twobook import TwoBookLogger

    res = TwoBookLogger(db).run(interval=interval, minutes=minutes,
                                sports=tuple(s.strip() for s in sports.split(",") if s.strip()),
                                max_pairs=max_pairs)
    console.print(res)


@app.command("twobook-report")
def twobook_report(db: str = typer.Option("data/twobook.sqlite"),
                   step: float = typer.Option(20.0, help="grid step in seconds (= the log interval)")):
    """Lead-lag and executable mark-out from the two-book log."""
    from sportsbot.substrate_bridge.twobook import format_report, report

    console.print(format_report(report(db, step=step)))


@app.command("wallet-review")
def wallet_review(address: str = typer.Argument(..., help="the Polymarket (polymarket.com) wallet address, 0x..."),
                  mirror_cost: float = typer.Option(0.01, help="what the opposite trade pays to cross, per share"),
                  history: bool = typer.Option(True, help="fetch price histories for 1h/24h mark-outs"),
                  max_rows: int = typer.Option(20000, help="most recent activity rows to grade"),
                  out: str = typer.Option("data/wallet_review.json", help="graded trades (data/ is gitignored)")):
    """Grade one wallet's Polymarket history against settlement and mark-out,
    and price the exact opposite of every trade after spread and fee.
    Public reads only; the address and results stay in data/, never committed."""
    import json

    from sportsbot.backtest import wallet_review as wr

    import logging
    logging.getLogger("sportsbot.backtest.wallet_review").setLevel(logging.INFO)
    graded = wr.WalletReview(address).run(mirror_cost=mirror_cost, with_history=history, max_rows=max_rows)
    with open(out, "w") as fh:
        json.dump(wr.to_json(graded), fh)
    console.print(wr.format_summary(wr.summarize(graded)), soft_wrap=True)
    console.print(f"{len(graded)} trades graded -> {out}")


@app.command("wallet-scan")
def wallet_scan(per_category: int = typer.Option(5, help="all-time top wallets by P&L per leaderboard category"),
                month: int = typer.Option(3, help="this month's top wallets by P&L per category"),
                max_rows: int = typer.Option(3000, help="most recent activity rows per wallet"),
                max_tokens: int = typer.Option(120, help="price histories sampled per wallet"),
                copy_delay: float = typer.Option(600.0, help="seconds before the copier enters"),
                out: str = typer.Option("data/wallet_scan.json")):
    """Are the leaderboard's wallets, in any category, worth copying? Older
    half of each wallet's trades ranks, newer half tests; copy priced after
    a delay, half-spread and fee. Public reads only."""
    import json
    import logging

    import httpx

    from sportsbot.backtest import wallet_scan as ws

    logging.getLogger("sportsbot.backtest").setLevel(logging.WARNING)
    info = ws.pool(httpx.Client(timeout=30), per_category=per_category, month=month)
    console.print(f"{len(info)} wallets in the pool")
    scanner = ws.Scanner(max_rows=max_rows, max_tokens=max_tokens, copy_delay=copy_delay)
    results = []
    for i, addr in enumerate(info, 1):
        try:
            results.append(scanner.wallet(addr))
        except Exception as exc:  # noqa: BLE001 — one wallet's failure is one missing row
            results.append({"address": addr, "trades": 0, "skipped": f"error: {exc}"[:80]})
        console.print(f"  {i}/{len(info)} {info[addr]['name'][:24]}: {results[-1].get('trades')} trades")
    v = ws.verdict(results)
    with open(out, "w") as fh:
        json.dump({"pool": {a: {**w, "categories": sorted(w["categories"])} for a, w in info.items()},
                   "results": results, "verdict": v}, fh, default=str)
    console.print(ws.format_scan(info, results, v), soft_wrap=True)


@app.command("fresh-wallets")
def fresh_wallets(days: int = typer.Option(120, help="resolved markets whose scheduled end fell in this window"),
                  skip_days: int = typer.Option(0, help="leave out the most recent N days (a holdout window)"),
                  control_sample: int = typer.Option(1500, help="control trades priced for the copy test"),
                  out: str = typer.Option("", help="also write every graded trade to this JSON (data/ is gitignored)")):
    """Do brand-new wallets buying long shots in size (non-sports, non-crypto)
    know something, and can a follower still earn it after a delay, spread and
    fee? Pre-registered in the module docstring. Public reads only."""
    import logging

    from sportsbot.backtest import fresh_wallet as fw

    logging.getLogger("sportsbot.backtest.fresh_wallet").setLevel(logging.INFO)
    res = fw.Study().run(days=days, control_sample=control_sample, skip_days=skip_days)
    summary = fw.summarize(res)
    if out:
        import json
        with open(out, "w") as fh:
            json.dump({"summary": summary, "signal": res["signal"], "control_sampled": res["control_sampled"]},
                      fh, default=str)
    console.print(fw.format_summary(summary), soft_wrap=True)


@app.command("fresh-watch")
def fresh_watch(hours: float = typer.Option(0.0, help="how long to watch; 0 = until stopped"),
                poll: float = typer.Option(60.0, help="seconds between polls of the public trade feed"),
                db: str = typer.Option("data/fresh_watch.sqlite"),
                report: bool = typer.Option(False, "--report", help="score the record instead of watching")):
    """Forward test (pre-registered, Result 21b): fade fresh-wallet long-shot
    buys in non-sports markets 10 minutes later at the other side's ask,
    scored at settlement. Public reads and a paper record only."""
    import logging

    from sportsbot.substrate_bridge import fresh_watch as fwt

    if report:
        console.print(fwt.format_report(fwt.report(db)))
        return
    logging.getLogger("sportsbot.substrate_bridge.fresh_watch").setLevel(logging.INFO)
    fwt.Watch(db).run(hours=hours, poll=poll)


@app.command("book-lines")
def book_lines(hours: float = typer.Option(0.0, help="how long to record; 0 = until stopped"),
               poll: float = typer.Option(60.0, help="seconds between passes"),
               db: str = typer.Option("data/book_lines.sqlite"),
               report: bool = typer.Option(False, "--report", help="score the record instead of recording")):
    """Forward record (pre-registered, Result 26's follow-up): the live
    DraftKings line via ESPN against Polymarket US and main at T-60/30/15,
    scored at settlement. Public reads only, no orders."""
    import logging

    from sportsbot.signals import book_lines as bkl

    if report:
        console.print(bkl.format_report(bkl.report(db)), soft_wrap=True)
        return
    logging.getLogger("sportsbot.signals.book_lines").setLevel(logging.INFO)
    bkl.Recorder(db).run(hours=hours, poll=poll)


@app.command("bonus-hedge")
def bonus_hedge(bonus: float = typer.Option(100.0, help="the promotion's face value / stake, $"),
                odds: str = typer.Option("", help="your book's American odds for the team you bet "
                                                  "(with --price: price one hedge exactly)"),
                price: float = typer.Option(0.0, help="the exchange ask for the OTHER side, 0-1"),
                venue: str = typer.Option("kalshi", help="kalshi | us (fee schedule for --price)"),
                cash: bool = typer.Option(False, "--cash", help="a cash qualifying bet (stake returned)"),
                hours: float = typer.Option(24.0, help="scan games starting within this many hours"),
                sports: str = typer.Option("nba,nhl,nfl,mlb", help="comma-separated: nba,nhl,nfl,mlb"),
                top: int = typer.Option(15, help="rows to show")):
    """Lock a sportsbook promotion with a Kalshi / Polymarket US hedge.
    Without --odds/--price: rank upcoming games by how much of a bonus bet
    the hedge locks (DraftKings via ESPN stands in for your book). With
    them: the exact order for one bet. Public reads only, no orders."""
    from sportsbot.core.hedge import american_to_decimal, hedge

    kind = "cash" if cash else "bonus"
    if odds and price:
        from sportsbot.bot.bonus_hedge import venue_fee
        h = hedge(bonus, american_to_decimal(float(odds)), price, venue_fee(venue), kind=kind)
        console.print(
            f"{kind} bet ${bonus:.2f} at {odds}: buy {h.contracts:.2f} contracts of the OTHER side on "
            f"{venue} at {h.price:.3f} (cost ${h.cost:.2f}, fee ${h.fee:.2f})\n"
            f"locked: ${h.locked:.2f} whichever side wins ({h.conversion:.1%} of the stake); "
            f"check: X wins ${h.outcome(True):.2f}, X loses ${h.outcome(False):.2f}")
        return
    from rich.table import Table

    from sportsbot.bot.bonus_hedge import Scanner, venue_fee
    rows = Scanner().candidates(bonus, hours=hours, sports=tuple(s.strip() for s in sports.split(",") if s.strip()))
    if kind == "cash":
        rows = [{**r, "hedge": hedge(bonus, r["hedge"].decimal, r["hedge"].price,
                                     venue_fee(r["venue"], r["market"]), kind="cash")} for r in rows]
        rows.sort(key=lambda r: -r["hedge"].locked)
    t = Table(title=f"${bonus:.0f} {kind} bet, hedged (DraftKings odds via ESPN; re-price with your book's odds)")
    for c in ("sport", "start (UTC)", "bet on", "odds", "hedge: buy", "venue", "at", "contracts", "locked", "of stake"):
        t.add_column(c)
    from datetime import datetime, timezone
    for r in rows[:top]:
        h = r["hedge"]
        t.add_row(r["sport"], datetime.fromtimestamp(r["start"], timezone.utc).strftime("%m-%d %H:%M"),
                  r["bet_on"], r["odds"], r["against"], r["venue"], f"{h.price:.3f}", f"{h.contracts:.2f}",
                  f"${h.locked:.2f}", f"{h.conversion:.1%}")
    console.print(t)


@app.command("prematch")
def prematch(db: str = typer.Option("data/prematch.sqlite", help="the recorder's database"),
             report: bool = typer.Option(True, "--report/--no-report",
                                         help="print the pre-registered T-30 forward test")):
    """Pre-registered forward test on the pre-match recorder's quotes
    (docs/PREMATCH_FORWARD_PREREG_2026-10-12.md: NO on Polymarket US tennis
    longshots at T-30). Read-only; the recorder itself runs as
    `sportsbot-prematch.service` (`python -m sportsbot.signals.prematch`)."""
    import json
    import os
    import sqlite3

    from sportsbot.signals.prematch import forward_test

    if not report:
        console.print("nothing to do: the recorder runs as sportsbot-prematch.service")
        return
    if not os.path.exists(db):
        # never create an empty file at a mistyped path
        console.print(f"no record at {db}")
        return
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    console.print(json.dumps(forward_test(conn), indent=1), soft_wrap=True)


@app.command("espn-lines")
def espn_lines(days: int = typer.Option(400, help="resolved games whose start fell in the last N days"),
               sports: str = typer.Option("nfl,nba,nhl,mlb"),
               max_games: int = typer.Option(0, help="newest N games per sport (0 = all)"),
               report: bool = typer.Option(False, "--report", help="analyse the cache instead of fetching")):
    """Pre-registered study: does the US sportsbook close (DraftKings via
    ESPN, keyless) lead Polymarket on NFL/NBA/NHL/MLB? Public reads only."""
    import logging

    from sportsbot.backtest import espn_line_study as els

    keys = tuple(s.strip() for s in sports.split(",") if s.strip())
    if report:
        console.print(els.format_report(els.report(keys)), soft_wrap=True)
        return
    logging.getLogger("sportsbot.backtest.espn_line_study").setLevel(logging.INFO)
    for k in keys:
        console.print(els.collect(k, days=days, max_games=max_games))


@app.command("us-tape")
def us_tape(sports: str = typer.Option("baseball,hockey,football,basketball,college_football,tennis",
                                       help="sport keys whose moneylines to subscribe"),
            window_h: float = typer.Option(24.0, help="subscribe games starting within this many hours"),
            hours: float = typer.Option(0.0, help="how long to record; 0 = until stopped"),
            db: str = typer.Option("", help="tape database (default $SPORTSBOT_US_TAPE_DB or data/us_tape.sqlite)"),
            status: bool = typer.Option(False, "--status", help="print the recorded tape's state and exit"),
            verify: bool = typer.Option(False, "--verify", help="check field names and the YES price frame "
                                        "against the venue's public last trade, then exit (no keys needed)")):
    """Record the Polymarket US trade tape from the authenticated markets
    websocket. DATA ONLY: never places orders. The paper venue and the live
    maker test's tape shadow read it; without keys it exits cleanly."""
    import asyncio
    import logging
    import os

    from sportsbot.exchanges import polymarket_us_tape as ust
    from sportsbot.exchanges.polymarket_us import PolymarketUSClient

    path = db or os.environ.get(ust.ENV_DB) or ust.DEFAULT_DB
    if status or verify:
        if not os.path.exists(path):
            console.print(f"no tape at {path}")
            return
        store = ust.TapeStore(path)
        if status:
            console.print(store.status())
        if verify:
            res = ust.verify(store, PolymarketUSClient().get_bbo)
            console.print(res)
            console.print("us-tape verify: " + ("OK" if res["ok"] else "CHECK — " + "; ".join(res["problems"])))
        return
    client = PolymarketUSClient()
    if not client.has_credentials:
        # no file is created: an empty tape would make every read a TapeGap
        console.print("us-tape: POLYMARKET_US_KEY_ID / POLYMARKET_US_SECRET_KEY not set; nothing to record")
        return
    store = ust.TapeStore(path)
    logging.getLogger("sportsbot.exchanges.polymarket_us_tape").setLevel(logging.INFO)
    keys = tuple(s.strip() for s in sports.split(",") if s.strip())
    coll = ust.TapeCollector(store, client.key_id, client.secret_key, ust.slugs_for(client, keys, window_h))
    console.print(asyncio.run(coll.run(hours=hours)))


@app.command("updown-paper")
def updown_paper(db: str = typer.Option("data/updown_paper.sqlite", help="its own database"),
                 status: bool = typer.Option(False, "--status", help="print counts and the verdict state, then exit"),
                 combo_read: bool = typer.Option(False, "--combo-read", help="the one read of the combined streak test, once it is due"),
                 seconds: float = typer.Option(0.0, help="how long to run; 0 = until stopped")):
    """Mandel's Polymarket US 5- and 15-minute crypto Up/Down test (T-1068,
    T-1069), ON PAPER ONLY: there is no order route in it
    (docs/UPDOWN_PAPER_2026-12-25.md). Needs the Polymarket US key for the
    live stream; without it, it exits cleanly."""
    import logging
    import os

    from sportsbot.signals import updown_paper as up

    load_dotenv()
    if status or combo_read:
        if not os.path.exists(db):
            console.print(f"updown-paper: nothing recorded yet at {db}")
            return
        if combo_read:
            from sportsbot.signals import updown_combo
            orders = up.Store(db).orders()
            counts = up.combo_counts(orders)
            console.print(updown_combo.read(orders, counts) or {"not due yet": counts}, markup=False)
            return
        console.print(up.status(up.Store(db)), markup=False)
        return
    key, secret = os.environ.get("POLYMARKET_US_KEY_ID", ""), os.environ.get("POLYMARKET_US_SECRET_KEY", "")
    if not (key and secret):
        console.print("updown-paper: POLYMARKET_US_KEY_ID / POLYMARKET_US_SECRET_KEY not set; nothing to run")
        return
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    up.Host(up.Store(db), up.Stream(key, secret), up.Gateway()).run(seconds)


@app.command("queue-log")
def queue_log(config: str = CONFIG_OPT,
              minutes: float = typer.Option(120.0, help="how long to sample"),
              interval: float = typer.Option(30.0, help="seconds between passes"),
              sports: str = typer.Option("hockey,baseball,basketball,football,college_football,tennis"),
              window_h: float = typer.Option(12.0, help="games starting within this many hours"),
              db: str = typer.Option("data/queue.sqlite")):
    """Sample Polymarket US (bbo + book) and Polymarket main (book + taker
    tape) for every US moneyline about to start. Data only (substrate_bridge):
    public reads, no keys, no orders. Answers whether a $1 order resting at
    the touch is ever traded through before the start on each venue."""
    _setup(config)
    from sportsbot.substrate_bridge.queue_study import QueueSampler

    res = QueueSampler(db).run(minutes=minutes, interval=interval, window_h=window_h,
                               sports=tuple(s.strip() for s in sports.split(",") if s.strip()))
    console.print(res)


@app.command("queue-report")
def queue_report(db: str = typer.Option("data/queue.sqlite"),
                 interval: float = typer.Option(30.0, help="the log interval in seconds")):
    """Touch queue, volume, strict fills per market-hour and CLV per fill,
    Polymarket US against Polymarket main on the same games."""
    from sportsbot.substrate_bridge.queue_study import format_report, report

    console.print(format_report(report(db, interval=interval)), soft_wrap=True)


@app.command("venue-survey")
def venue_survey(sports: str = typer.Option("nfl,nba,nhl,ufc,tennis,mlb"),
                 out: str = typer.Option("", help="also dump the paired books to this JSON path")):
    """One snapshot of both venues' books for every game listed on BOTH Kalshi
    and Polymarket: spreads, taker fee at mid, round-trip cost, gap, depth,
    and whether any box (YES one venue + NO the other) locks a profit after
    fees. Data only (substrate_bridge); public reads, no orders."""
    import dataclasses
    import json

    from sportsbot.substrate_bridge import venue_survey as vs

    pairs, summ = vs.run(sports=tuple(x.strip() for x in sports.split(",") if x.strip()))
    console.print(vs.format_summary(summ))
    if out:
        with open(out, "w") as fh:
            json.dump([dataclasses.asdict(p) for p in pairs], fh)
        console.print(f"wrote {len(pairs)} pairs to {out}")


@app.command("updown-log")
def updown_log(minutes: float = typer.Option(60.0), interval: float = typer.Option(3.0),
               asset: str = typer.Option("BTC"), db: str = typer.Option("data/updown.sqlite")):
    """Log the live 5-minute Up/Down book with a spot feed every few seconds.
    Data only (substrate_bridge); public reads, no orders."""
    from sportsbot.substrate_bridge.updown import UpDownLogger

    console.print(UpDownLogger(db, asset=asset).run(minutes=minutes, interval=interval))


@app.command("updown-report")
def updown_report(db: str = typer.Option("data/updown.sqlite")):
    """Does the Up/Down book lag the spot-implied outcome by more than the fee?"""
    from sportsbot.substrate_bridge.updown import format_report, report

    console.print(format_report(report(db)))


@app.command("verify-fees")
def verify_fees(config: str = CONFIG_OPT,
                note: str = typer.Option(..., help="what you traded and the fee you saw")):
    """Record that you verified venue fees with one tiny manual trade — the
    go-live criterion that cannot be measured from the database."""
    import time as _time

    from datetime import datetime, timezone

    from sportsbot.bot.gate import FEES_VERIFIED_KEY
    from sportsbot.data.store import Store

    cfg = _setup(config)
    store = Store(cfg.get("storage", {}).get("sqlite_path", "data/sportsbot.sqlite"))

    store.set_kv(FEES_VERIFIED_KEY, {
        "verified": True, "note": note,
        "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "epoch": _time.time()})
    console.print(f"[green]fees verified[/green]: {note}")


@app.command("market-backtest")
def market_backtest(sport: str = typer.Argument("baseball", help="baseball | tennis"),
                    config: str = CONFIG_OPT,
                    exchange: str = typer.Option("kalshi", help="kalshi | polymarket"),
                    lead_hours: float = typer.Option(6.0, help="decision point, hours before the pre-match anchor"),
                    min_edge: float = typer.Option(0.03),
                    maker: bool = typer.Option(False, help="polymarket: enter at the bid, no fee"),
                    fill_model: str = typer.Option("", help="polymarket (default optimistic): optimistic (every resting order fills) | strict (a later pre-start taker print must trade through the bid). kalshi (default pessimistic): pessimistic (taker at ask) | optimistic (maker fills assumed)"),
                    policy: str = typer.Option("", help="polymarket (default backtest): backtest (this harness's own rules) | live (the bot's evaluate_market_verbose). kalshi (default live): live = the bot's own strategy | legacy = pre-2026-10-08 taker rule"),
                    days: int = typer.Option(32, help="polymarket: resolved-market lookback (CLOB keeps ~30 days of prices)"),
                    max_pages: int = typer.Option(40, help="settled-market pages to pull")):
    """Walk-forward backtest against REAL exchange prices and outcomes.

    Answers the profitability question `backtest` cannot: not "is the model
    calibrated" but "does it beat the price it would have paid". Price
    histories are cached, so repeat runs are offline."""
    if exchange == "polymarket":
        fill_model = fill_model or "optimistic"
        policy = policy or "backtest"
        _polymarket_market_backtest(sport, _setup(config), lead_hours, min_edge, maker, days,
                                    fill_model=fill_model, policy=policy)
        return
    if exchange != "kalshi":
        raise typer.BadParameter("exchange must be kalshi | polymarket")
    from sportsbot.backtest.kalshi_market import (
        fetch_settled_games,
        fetch_settled_tennis,
        run_backtest,
        run_tennis_backtest,
    )
    from sportsbot.exchanges.kalshi import KalshiClient

    fill_model = fill_model or "pessimistic"
    policy = policy or "live"
    cfg = _setup(config)
    bank = cfg.get("bankroll", {})
    client = KalshiClient(env="prod")
    if sport == "tennis":
        from sportsbot.data.tennis_data import results_from_kalshi

        console.print("fetching settled Kalshi tennis markets…")
        games = fetch_settled_tennis(client, max_pages=min(max_pages, 25))
        history = results_from_kalshi(max_pages=min(max_pages, 25))
        console.print(f"{len(history)} matches, {len(games)} settled markets")
        res = run_tennis_backtest(
            history, games, client, lead_hours=lead_hours, min_edge=min_edge,
            model_weight=float(cfg.get("blend", {}).get("model_weight", 0.30)),
            slippage=float(cfg.get("execution", {}).get("slippage_buffer", 0.005)),
            kelly=float(bank.get("kelly_multiplier", 0.25)),
            bankroll=float(bank.get("amount", 100.0)),
            max_stake=float(bank.get("max_stake_per_market", 8.0)),
            surface_weight=float(cfg["sports"]["tennis"].get("surface_weight", 0.5)),
            min_matches=int(cfg["sports"]["tennis"].get("min_matches", 10)),
            policy=policy, fill_model=fill_model,
        )
        console.print(res.summary())
        return
    if sport != "baseball":
        raise typer.BadParameter("sport must be baseball | tennis")
    from sportsbot.data.mlb_data import MLBStatsClient

    console.print("fetching MLB history + settled Kalshi markets…")
    history = MLBStatsClient().history(seasons=2)
    games = fetch_settled_games(client, max_pages=max_pages)
    console.print(f"{len(history)} games, {len(games)} settled markets")
    res = run_backtest(
        history, games, client, lead_hours=lead_hours, min_edge=min_edge,
        model_weight=float(cfg.get("blend", {}).get("model_weight", 0.30)),
        slippage=float(cfg.get("execution", {}).get("slippage_buffer", 0.005)),
        kelly=float(bank.get("kelly_multiplier", 0.25)),
        bankroll=float(bank.get("amount", 100.0)),
        max_stake=float(bank.get("max_stake_per_market", 8.0)),
        home_advantage=float(cfg["sports"]["baseball"].get("home_advantage_elo", 24.0)),
        prob_shrink=float(cfg["sports"]["baseball"].get("prob_shrink", 0.8)),
        policy=policy, fill_model=fill_model,
    )
    console.print(res.summary())


def _polymarket_market_backtest(sport: str, cfg: dict, lead_hours: float,
                                min_edge: float, maker: bool, days: int,
                                fill_model: str = "optimistic",
                                policy: str = "backtest") -> None:
    from sportsbot.backtest import polymarket_market as pm
    from sportsbot.bot.runner import staking_from_cfg, strategy_from_cfg

    tape_fn = None
    if fill_model == "strict" and (maker or policy == "live"):
        from sportsbot.backtest import wallet_follow as wf

        def tape_fn(game):
            if not game.condition_id:
                return []
            return [(t.ts, t.p_home)
                    for t in wf.orient(wf.fetch_trades(game.condition_id), game)]

    bank = cfg.get("bankroll", {})
    common = dict(
        lead_hours=lead_hours, min_edge=min_edge, maker=maker,
        fill_model=fill_model, tape_fn=tape_fn, policy=policy, sport=sport,
        staking_cfg=staking_from_cfg(cfg), strategy_cfg=strategy_from_cfg(cfg),
        model_weight=float(cfg.get("blend", {}).get("model_weight", 0.30)),
        slippage=float(cfg.get("execution", {}).get("slippage_buffer", 0.005)),
        kelly=float(bank.get("kelly_multiplier", 0.25)),
        bankroll=float(bank.get("amount", 100.0)),
        max_stake=float(bank.get("max_stake_per_market", 8.0)),
    )
    if policy == "live":
        console.print("policy=live: the bot's own strategy under this config "
                      "decides; --min-edge/--maker are ignored")
    console.print(f"fetching resolved Polymarket {sport} markets ({days} days)…")
    games = pm.fetch_resolved(sport, days=days)
    if sport == "tennis":
        from sportsbot.data.tennis_data import results_from_kalshi

        history = pm.tennis_history_with(games, results_from_kalshi())
        console.print(f"{len(history)} matches, {len(games)} resolved markets")
        res = pm.run_tennis_backtest(
            history, games,
            surface_weight=float(cfg["sports"]["tennis"].get("surface_weight", 0.5)),
            min_matches=int(cfg["sports"]["tennis"].get("min_matches", 10)),
            **common)
    elif sport == "baseball":
        from sportsbot.data.mlb_data import MLBStatsClient

        history = MLBStatsClient().history(seasons=2)
        console.print(f"{len(history)} games, {len(games)} resolved markets")
        res = pm.run_mlb_backtest(
            history, games,
            home_advantage=float(cfg["sports"]["baseball"].get("home_advantage_elo", 24.0)),
            prob_shrink=float(cfg["sports"]["baseball"].get("prob_shrink", 0.8)),
            **common)
    else:
        raise typer.BadParameter("sport must be baseball | tennis")
    console.print(res.summary())


def _write_ops_json(cfg: dict, store, path: str) -> None:
    """Bot-operations summary (mirrors `sportsbot status`) for the dashboard's
    ops panel."""
    import json
    import time as _time

    from sportsbot.core.calibration import BetRecord, PerformanceTracker

    tracker = PerformanceTracker()
    cum, cum_pnl = 0.0, []
    mode = _effective_mode(cfg)
    for r in reversed(store.settled_bets(limit=1_000_000, mode=mode)):   # oldest first
        tracker.add(BetRecord(
            market_id=r["market_id"], side=r["side"], model_prob=r["model_prob"],
            entry_price=r["entry_price"], stake=r["stake"],
            closing_price=r.get("closing_price"), outcome=r.get("outcome"),
            pnl=r.get("pnl"),
        ))
        cum += r.get("pnl") or 0.0
        cum_pnl.append(round(cum, 2))
    ops = {
        "generated": _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime()),
        "mode": f"{cfg.get('mode', 'paper')}/{cfg.get('exchange', 'polymarket')}",
        "bankroll": cfg.get("bankroll", {}).get("amount"),
        "exposure": store.exposure_by(mode=mode),
        "summary": tracker.summary(),
        "max_drawdown": tracker.drawdown(),
        "kill_switch": bool(store.get_kv("kill_switch_tripped", False)),
        "cum_pnl": cum_pnl,
        "categories": _category_report(cfg, store, mode=mode),
    }
    with open(path, "w") as fh:
        json.dump(ops, fh, indent=1)


@app.command("dashboard")
def dashboard(config: str = CONFIG_OPT,
              out: str = typer.Option("data/dashboard.html"),
              arv_db: str = typer.Option("arv_sessions.sqlite",
                                         help="arv_cli session DB (skipped if missing)"),
              resolve: bool = typer.Option(False,
                                           help="fetch outcomes for unbet markets (network)"),
              weather_db: str = typer.Option("data/weather_snapshots.sqlite",
                                             help="weather snapshot DB (skipped if missing)")):
    """One-shot substrate dashboard (milestone 4): export bot events (plus the
    Kalshi weather ingest when snapshots exist) and build the self-contained
    HTML via substrate/dashboard.py."""
    import subprocess
    from pathlib import Path

    cfg = _setup(config)
    from sportsbot.bot.runner import build_exchange
    from sportsbot.data.store import Store
    from sportsbot.substrate_bridge import export_events_csv

    dash = Path(__file__).resolve().parents[1] / "substrate" / "dashboard.py"
    if not dash.exists():
        console.print("[red]substrate/dashboard.py not found — run from a full "
                      "repo checkout (pip install -e .)")
        raise typer.Exit(1)

    out_dir = os.path.dirname(out) or "."
    os.makedirs(out_dir, exist_ok=True)
    store = Store(cfg.get("storage", {}).get("sqlite_path", "data/sportsbot.sqlite"))
    data_client = build_exchange(cfg)[1] if resolve else None
    events_csv = os.path.join(out_dir, "substrate_events.csv")
    console.print(export_events_csv(store, events_csv, data_client=data_client))
    csvs = [events_csv]
    ops_json = os.path.join(out_dir, "ops.json")
    _write_ops_json(cfg, store, ops_json)

    if os.path.exists(weather_db):
        from sportsbot.substrate_bridge import WeatherSnapshotService

        weather_csv = os.path.join(out_dir, "weather_ingest.csv")
        console.print(WeatherSnapshotService(db_path=weather_db)
                      .export_ingest_csv(weather_csv))
        csvs.append(weather_csv)

    cmd = [sys.executable, str(dash), "--out", os.path.abspath(out),
           "--arv-db", os.path.abspath(arv_db),
           "--ops", os.path.abspath(ops_json)]
    for path in csvs:
        cmd += ["--events", os.path.abspath(path)]
    proc = subprocess.run(cmd, cwd=dash.parent, capture_output=True, text=True)
    console.print((proc.stdout + proc.stderr).strip())
    if proc.returncode != 0:
        raise typer.Exit(proc.returncode)


@app.command("reddit-watch")
def reddit_watch(db: str = typer.Option("data/reddit.sqlite"),
                 subreddits: str = typer.Option(",".join(("baseball", "hockey", "nfl", "fantasybaseball",
                                                          "fantasyhockey", "fantasyfootball"))),
                 interval: float = typer.Option(120.0, help="seconds between polls"),
                 once: bool = typer.Option(False, help="one poll, then exit")):
    """Record team-news post titles from Reddit's official API (DATA ONLY;
    needs REDDIT_CLIENT_ID / REDDIT_CLIENT_SECRET in .env). Feeds the
    pre-registered news-veto test; never touches trading."""
    from dotenv import load_dotenv

    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    from sportsbot.signals.reddit import NewsRecorder, RedditClient

    rec = NewsRecorder(db, RedditClient(), [s.strip() for s in subreddits.split(",") if s.strip()],
                       interval=interval)
    if once:
        console.print(f"{rec.poll_once()} new posts recorded in {db}")
        return
    rec.run_forever()


@app.command("news-veto-report")
def news_veto_report(config: str = CONFIG_OPT,
                     reddit_db: str = typer.Option("data/reddit.sqlite"),
                     mode: str = typer.Option("live", help="live | paper: which book's touch fills")):
    """Pre-registered news-veto test (docs/NEWS_VETO_PREREG_2026-10-13.md):
    do touch-maker fills shortly after team news lose more at the close?
    Offline; read-only."""
    cfg = _setup(config)
    from sportsbot.data.store import Store
    from sportsbot.signals.reddit import format_news_veto, news_veto_test

    store = Store(cfg.get("storage", {}).get("sqlite_path", "data/sportsbot.sqlite"))
    console.print(format_news_veto(news_veto_test(store, reddit_db, mode=mode)))


@app.command("signals-scan")
def signals_scan(
    config: str = CONFIG_OPT,
    entities: str = typer.Option("", help="comma-separated team/player names to search"),
    from_events: str = typer.Option("", help="derive entities from an ingest CSV's event ids"),
    window_hours: float = typer.Option(24.0, help="lookback window for chatter"),
    db: str = typer.Option("data/chatter.sqlite"),
):
    """Collect public social chatter (Bluesky) for entities; store timestamped
    counts. Data only — nothing is wired into trading."""
    _setup(config)
    from sportsbot.signals.chatter import BlueskyChatter, entities_from_events_csv

    names = [e for e in entities.split(",") if e.strip()]
    if from_events:
        names += entities_from_events_csv(from_events)
    if not names:
        raise typer.BadParameter("pass --entities and/or --from-events")
    rows = BlueskyChatter(db).scan(names, window_hours=window_hours)
    table = Table("entity", "posts", "flagged", "top terms")
    for r in rows:
        top = ", ".join(f"{k}×{v}" for k, v in sorted(
            r["flagged_terms"].items(), key=lambda kv: -kv[1])[:3])
        table.add_row(r["entity"], str(r["posts"]), str(r["flagged"]), top)
    console.print(table)


@app.command("signals-report")
def signals_report(
    config: str = CONFIG_OPT,
    events: str = typer.Option(..., help="ingest-schema CSV with resolved events"),
    db: str = typer.Option("data/chatter.sqlite"),
):
    """Correlate pre-decision chatter with market residuals (evidence harness)."""
    _setup(config)
    from sportsbot.signals.chatter import correlation_report

    console.print(correlation_report(db, events))


@app.command("signals-retro")
def signals_retro(
    config: str = CONFIG_OPT,
    events: str = typer.Option(..., help="ingest-schema CSV with resolved events"),
    max_events: int = typer.Option(80),
    db: str = typer.Option("data/chatter.sqlite"),
    export: str = typer.Option("", help="also persist collected rows to this CSV"),
):
    """Retrospective pilot: pre-decision chatter windows for resolved events
    (post timestamps bounded at decision time — hypothesis-generating only)."""
    _setup(config)
    from sportsbot.signals.chatter import export_retro_csv, retro_study

    console.print(retro_study(events, db_path=db, max_events=max_events))
    if export:
        console.print(f"exported {export_retro_csv(db, export)} rows -> {export}")


@app.command()
def doctor(config: str = CONFIG_OPT,
           offline: bool = typer.Option(False, help="skip venue reachability "
                                                    "and clock-skew checks")):
    """Go-live preflight: config/gate/schema/ratings/secrets/network/clock.
    Exits non-zero on any FAIL. Never prints secret values."""
    cfg = _setup(config)
    from sportsbot.bot.doctor import FAIL, run_checks, worst_level

    checks = run_checks(cfg, offline=offline)
    table = Table(title="sportsbot doctor")
    for col in ("check", "status", "detail"):
        table.add_column(col)
    style = {"PASS": "green", "WARN": "yellow", "FAIL": "red"}
    for c in checks:
        table.add_row(c.name, f"[{style[c.level]}]{c.level}[/{style[c.level]}]",
                      c.detail)
    console.print(table)
    worst = worst_level(checks)
    console.print(f"overall: [{style[worst]}]{worst}[/{style[worst]}]")
    if worst == FAIL:
        raise typer.Exit(1)


def _sleeve_setup() -> None:
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s",
                        handlers=[logging.StreamHandler(sys.stdout)])


SLEEVE_CONFIG_OPT = typer.Option(None, "--config", "-c", help="default: config/sleeve_<name>.yaml (paper)")


@app.command("sleeve-run")
def sleeve_run(name: str, config: str = SLEEVE_CONFIG_OPT,
               once: bool = typer.Option(False, help="one step, then exit (crypto15: one second; tennis: one tick)")):
    """Run a small guarded live test (docs/SLEEVES_2026-12-22.md): `crypto15`
    (Kalshi 15-minute crypto streak maker) or `tennis` (Polymarket US in-play
    micro book). Paper unless the config says live AND deploy/golive_sleeve.sh
    armed this process; its own sqlite file; honours data/KILL_SWITCH."""
    _sleeve_setup()
    from sportsbot.sleeves.run import build

    sleeve = build(name, config)
    if once:
        (sleeve.step if hasattr(sleeve, "step") else sleeve.tick)()
        console.print(f"{name}: one step done in mode {sleeve.mode} ({sleeve.guard.armed_reason})")
        return
    sleeve.run()


@app.command("sleeve-status")
def sleeve_status(name: str, config: str = SLEEVE_CONFIG_OPT,
                  mode: str = typer.Option(None, help="paper | live (default: live once armed or with orders)"),
                  detail: int = typer.Option(0, help="also print the newest N orders with the venue's answer, "
                                                     "open positions and guard log rows")):
    """A sleeve's book: orders, fills, its registered measure, realised PnL
    and whether its permanent stop has latched. Offline."""
    load_dotenv()
    from sportsbot.sleeves.run import detail as rows
    from sportsbot.sleeves.run import report

    for k, v in report(name, config, mode).items():
        console.print(f"  {k}: {v}")
    if detail > 0:
        for line in rows(name, config, mode, detail):
            print(line)


@app.command("live-report")
def live_report(notify: bool = typer.Option(False, "--notify", help="send the warnings to Discord when they changed")):
    """Everything that holds real money on one page: both coin bots and the
    sports maker, with warnings. Read-only; with --notify it first reads the
    public prices that sort the finished coin bets into groups."""
    load_dotenv()
    from sportsbot.sleeves import live_report as lr

    if notify:
        lr.label_bets()
    r = lr.collect()
    print(lr.text(r))
    if notify:
        print("\n" + lr.notify(r, "data/live_report_sent.json"))


@app.command("t967-read")
def t967_read(db: str = typer.Option("data/sleeve_crypto15.sqlite", help="the live coin test's database (opened read-only)"),
              out: str = typer.Option("data/t967_read.json", help="where the one verdict is kept")):
    """The one registered read of the Bitcoin/Ethereum/Solana streak test
    (T-967) at 150 filled orders, by Mandel's own scorer. Reads only; prints
    totals, never order ids. `docs/T967_READ_2026-12-25.md`."""
    import json
    import os

    from sportsbot.sleeves import t967_read as t9

    load_dotenv()
    if not os.path.exists(db):
        console.print(f"t967-read: no database at {db}")
        return
    signed = None
    if os.environ.get("KALSHI_API_KEY_ID") and os.environ.get("KALSHI_PRIVATE_KEY_PATH") and \
            (os.environ.get("KALSHI_ENV") or "").lower() == "prod":
        from sportsbot.sleeves.crypto15 import KalshiCryptoVenue
        signed = KalshiCryptoVenue()._signed
    try:
        print(json.dumps(t9.take(db, signed, out), indent=1))
    except Exception as exc:                                # noqa: BLE001 — no verdict is better than a wrong one
        print(f"t967-read: no verdict, {type(exc).__name__}: {str(exc)[:200]}")


@app.command("sleeve-sell")
def sleeve_sell(name: str = typer.Argument("tennis"),
                match: str = typer.Argument(None, help="any part of the match's name; leave out to list the open bets"),
                config: str = SLEEVE_CONFIG_OPT):
    """Sell ONE open tennis bet now, against the hold-to-the-end rule. The
    running bot sells it at the live price within about 15 seconds, and never
    bets on that match again. Without a match: the open bets."""
    from sportsbot.sleeves.run import ask_to_sell

    try:
        held, asked = ask_to_sell(name, match, config)
    except ValueError as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1)
    for p in held if asked is None else []:
        console.print(f"  {p['market']}  {p['side']}  {p['size']:g} share(s) at {100 * p['price']:.0f}c")
    console.print(f"Asked the bot to sell {asked}." if asked else f"{len(held)} open bet(s). To sell one: "
                  "sleeve-sell tennis <part of its name>")


@app.command("sleeve-doctor")
def sleeve_doctor(name: str, config: str = SLEEVE_CONFIG_OPT,
                  offline: bool = typer.Option(False, help="skip venue reads")):
    """Preflight for a sleeve: config, own database, live gate, keys, venue
    reads, balance, kill switch, permanent stop. Exits non-zero on any FAIL."""
    load_dotenv()
    from sportsbot.sleeves.run import FAIL, preflight, worst

    rows = preflight(name, config, offline=offline)
    table = Table(title=f"sportsbot sleeve-doctor {name}")
    for col in ("check", "status", "detail"):
        table.add_column(col)
    style = {"PASS": "green", "WARN": "yellow", "FAIL": "red"}
    for level, check, detail in rows:
        table.add_row(check, f"[{style[level]}]{level}[/{style[level]}]", detail)
    console.print(table)
    w = worst(rows)
    console.print(f"overall: [{style[w]}]{w}[/{style[w]}]")
    if w == FAIL:
        raise typer.Exit(1)


@app.command("reset-kill-switch")
def reset_kill_switch(config: str = CONFIG_OPT):
    cfg = _setup(config)
    from sportsbot.data.store import Store

    Store(cfg.get("storage", {}).get("sqlite_path", "data/sportsbot.sqlite")).set_kv(
        "kill_switch_tripped", False)
    console.print("[green]kill switch reset")


if __name__ == "__main__":
    app()
