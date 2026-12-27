#!/usr/bin/env bash
# Export the server's live results as small files the telemetry workflow
# pulls into the repo. Read-only: nothing here trades or changes config.
#   bash /opt/sportsbot/deploy/export_reports.sh
set -uo pipefail
APP="${SPORTSBOT_APP_DIR:-/opt/sportsbot}"
BIN="$APP/.venv/bin"
OUT="$APP/data/export"
# The configs' paths (logs/, data/...) are relative to the app directory;
# over ssh this script starts in /root, where status/allocation died on
# PermissionError 'logs' (telemetry 2026-11-03) and a relative sqlite path
# would open the wrong book.
cd "$APP" || exit 1
mkdir -p "$OUT"
run() { sudo -u sportsbot env "$@"; }

# Which code the server runs, and whether the daily pull is stuck: a stale
# checkout means none of the merged fixes have reached the box.
{
  # read-only and as the repo's owner: root git refuses another user's repo
  # ("dubious ownership"), and a root fetch leaves objects the daily pull
  # cannot write next to
  echo "server HEAD:  $(run git log -1 --format='%H %cI %s' 2>&1)"
  echo "origin/main:  $(run git ls-remote origin refs/heads/main 2>&1 | cut -f1)"
  echo "local changes (block the ff-only pull if a merged commit touches them):"
  run git status --short --untracked-files=no 2>&1
} > "$OUT/server_git.txt" 2>&1

# Boards (static HTML) and the ops JSON for the sim and both pilot books.
run "$BIN/sportsbot" board -c "$APP/config/sim.yaml" --out "$OUT/board_sim.html" --refresh 0 >/dev/null 2>&1 || true
for cfg in pilot pilot_pmus; do
  [ -f "$APP/data/$cfg.sqlite" ] || continue
  run SPORTSBOT_LIVE=1 "$BIN/sportsbot" board -c "$APP/config/$cfg.yaml" --out "$OUT/board_$cfg.html" --refresh 0 >/dev/null 2>&1 || true
  run SPORTSBOT_LIVE=1 "$BIN/sportsbot" status -c "$APP/config/$cfg.yaml" > "$OUT/status_$cfg.txt" 2>&1 || true
  run SPORTSBOT_LIVE=1 "$BIN/sportsbot" allocation -c "$APP/config/$cfg.yaml" > "$OUT/allocation_$cfg.txt" 2>&1 || true
done
# The live $1 maker fill-share test (docs/MAKER_TEST.md): golive.sh runs the
# git-ignored operator copy on its own database.
MT="$APP/config/maker_test.local.yaml"
if [ -f "$MT" ] && [ -f "$APP/data/maker_test.sqlite" ]; then
  run SPORTSBOT_LIVE=1 "$BIN/sportsbot" status -c "$MT" > "$OUT/status_maker_test.txt" 2>&1 || true
  run SPORTSBOT_LIVE=1 "$BIN/sportsbot" allocation -c "$MT" > "$OUT/allocation_maker_test.txt" 2>&1 || true
  run SPORTSBOT_LIVE=1 "$BIN/sportsbot" maker-report -c "$MT" --mode live > "$OUT/maker_report.txt" 2>&1 || true
fi
# The small guarded live tests (docs/SLEEVES_2026-12-22.md), each on its own database.
for SL in crypto15 other15 pmus15 tennis tabletennis; do
  SC="$APP/config/sleeve_$SL.local.yaml"; [ -f "$SC" ] || SC="$APP/config/sleeve_$SL.yaml"
  if [ -f "$APP/data/sleeve_$SL.sqlite" ]; then
    run "$BIN/sportsbot" sleeve-status "$SL" -c "$SC" --detail 25 > "$OUT/sleeve_$SL.txt" 2>&1 || true
  fi
done
# Both coin bots and the sports maker on one page, and new warnings to the phone when a webhook is set.
run "$BIN/sportsbot" live-report --notify > "$OUT/live_report.txt" 2>&1 || true
# The one registered read of the BTC/ETH/SOL streak test, at 150 filled orders: totals only, taken once and kept.
[ -f "$APP/data/sleeve_crypto15.sqlite" ] && run "$BIN/sportsbot" t967-read > "$OUT/t967_read.txt" 2>&1 || true
run "$BIN/sportsbot" status -c "$APP/config/sim.yaml" > "$OUT/status_sim.txt" 2>&1 || true
run "$BIN/sportsbot" allocation -c "$APP/config/sim.yaml" > "$OUT/allocation_sim.txt" 2>&1 || true

# Forward test (pre-match recorder) and recorder health.
[ -f "$APP/data/prematch.sqlite" ] && run "$BIN/sportsbot" prematch --db "$APP/data/prematch.sqlite" > "$OUT/prematch_forward_test.json" 2>/dev/null || true

# The other forward records and the Polymarket US tape (all read-only reads
# of local databases; us-tape --verify also reads the public /bbo).
[ -f "$APP/data/book_lines.sqlite" ] && run "$BIN/sportsbot" book-lines --report --db "$APP/data/book_lines.sqlite" > "$OUT/book_lines_report.txt" 2>&1 || true
[ -f "$APP/data/fresh_watch.sqlite" ] && run "$BIN/sportsbot" fresh-watch --report --db "$APP/data/fresh_watch.sqlite" > "$OUT/fresh_watch_report.txt" 2>&1 || true
run "$BIN/sportsbot" us-tape --status --verify --db "$APP/data/us_tape.sqlite" > "$OUT/us_tape.txt" 2>&1 || true

# Mandel's Polymarket US 5/15-minute coin test, paper only: counts and the verdict state, never an interim result.
[ -f "$APP/data/updown_paper.sqlite" ] && run "$BIN/sportsbot" updown-paper --status --db "$APP/data/updown_paper.sqlite" > "$OUT/updown_paper.txt" 2>&1 || true

# The queue recorder behind docs/QUEUE_FILL_MODEL_PREREG_2026-10-20.md: health
# only. Its verdict is read once at day 30, never nightly. Every query is
# O(1) (rowid ends, no table scans): a COUNT(*) over millions of samples held
# the shared lock past the recorder's busy timeout and crashed it on Nov 4
# and Nov 7. Rows are never deleted, so MAX(rowid) is the row count.
[ -f "$APP/data/queue_forward.sqlite" ] && run "$BIN/python" - "$APP/data/queue_forward.sqlite" > "$OUT/queue_forward_health.txt" 2>&1 <<'PY' || true
import sqlite3, sys
from datetime import datetime, timezone
c = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True, timeout=1)
fmt = lambda t: "-" if t is None else datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%MZ")
one = lambda q: (c.execute(q).fetchone() or (None,))[0]
print("games:", one("SELECT MAX(rowid) FROM games"))
for t in ("samples", "prints"):
    print(f"{t:8s} {one(f'SELECT MAX(rowid) FROM {t}') or 0:10d}  "
          f"{fmt(one(f'SELECT ts FROM {t} ORDER BY rowid LIMIT 1'))} .. "
          f"{fmt(one(f'SELECT ts FROM {t} ORDER BY rowid DESC LIMIT 1'))}")


def at(r):  # (rowid, ts) of the first sample row at or after rowid r: a primary-key seek
    return c.execute("SELECT rowid, ts FROM samples WHERE rowid >= ? ORDER BY rowid LIMIT 1", (r,)).fetchone()


def narrow(a, b):  # zoom into the largest jump between rows a < b until they are adjacent
    while b[0] - a[0] > 1:
        step = max(1, (b[0] - a[0]) // 64)
        probes = [a] + [at(r) for r in range(a[0] + step, b[0], step)] + [b]
        a, b = max(zip(probes, probes[1:]), key=lambda p: p[1][1] - p[0][1])
    return a, b


hi = one("SELECT MAX(rowid) FROM samples") or 0
if hi > 1:   # recording gaps over 6 h: rows are written in time order, so a jump in ts is a gap
    probes = [p for p in (at(1 + i * (hi - 1) // 2000) for i in range(2001)) if p]
    for a, b in zip(probes, probes[1:]):
        if b[1] - a[1] > 6 * 3600:
            a, b = narrow(a, b)
            print(f"gap     last {fmt(a[1])}  resumed {fmt(b[1])}  ({(b[1] - a[1]) / 86400:.1f} days)")
PY

# The Kalshi LIP shadow recorder: health only, O(1) like the queue block (its
# tables are written while this reads).
[ -f "$APP/data/lip.sqlite" ] && run "$BIN/python" - "$APP/data/lip.sqlite" > "$OUT/lip_health.txt" 2>&1 <<'PY' || true
import sqlite3, sys
from datetime import datetime, timezone
c = sqlite3.connect(f"file:{sys.argv[1]}?mode=ro", uri=True, timeout=1)
fmt = lambda t: "-" if t is None else datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d %H:%MZ")
one = lambda q: (c.execute(q).fetchone() or (None,))[0]
for t in ("snapshots", "trades"):
    print(f"{t:9s} {one(f'SELECT MAX(rowid) FROM {t}') or 0:10d}  "
          f"{fmt(one(f'SELECT ts FROM {t} ORDER BY rowid LIMIT 1'))} .. "
          f"{fmt(one(f'SELECT ts FROM {t} ORDER BY rowid DESC LIMIT 1'))}")
print("settled markets:", one("SELECT MAX(rowid) FROM results") or 0)
PY

# Service health and the last lines of each recorder's log.
systemctl --no-pager --type=service --state=running | grep -E "sportsbot|weather|arb-scanner|kalshi-engine|polymarket-edge" > "$OUT/services.txt" 2>&1 || true
[ -f "$APP/data/update_status.json" ] && cp "$APP/data/update_status.json" "$OUT/update_status.json" || true
for u in sportsbot-update sportsbot-livecheck sportsbot sportsbot-sleeve-crypto15 sportsbot-sleeve-other15 sportsbot-sleeve-pmus15 sportsbot-sleeve-tennis sportsbot-sleeve-tabletennis sportsbot-maker sportsbot-prematch sportsbot-sim sportsbot-pilot sportsbot-pilot-pmus sportsbot-lip sportsbot-booklines sportsbot-freshwatch sportsbot-ustape sportsbot-updown sportsbot-queuelog sportsbot-reddit arb-scanner kalshi-engine polymarket-edge kalshi-weather-calibrate; do
  journalctl -u "$u" -n 40 --no-pager > "$OUT/log_$u.txt" 2>/dev/null || true
done

# HTTP status per host over the last 24 h, per recorder. Kalshi prices its
# public reads in tokens (2026-12-16: /markets/trades costs 50 of a 600 budget,
# headers x-ratelimit-*), so a recorder can be rate limited for hours while its
# last 40 log lines look fine. A 429 count here is a hole in that record.
for u in sportsbot-queuelog sportsbot-lip sportsbot-prematch sportsbot-booklines sportsbot-ustape sportsbot; do
  echo "== $u"
  journalctl -u "$u" --since "-24h" --no-pager -o cat 2>/dev/null \
    | sed -nE 's#.*HTTP Request: [A-Z]+ https?://([^/" ]+)[^"]*"HTTP/[0-9.]+ ([0-9]{3}).*#\1 \2#p' \
    | sort | uniq -c | sort -rn
done > "$OUT/http_status_24h.txt" 2>&1 || true

# v3 paper logs, if the fair-value bot still runs on this box.
for f in edge_log.csv fv_trades.csv; do
  [ -f "/root/sports-bot-v2/$f" ] && tail -n 20000 "/root/sports-bot-v2/$f" > "$OUT/v3_$f"
done

date -u +%FT%TZ > "$OUT/exported_at.txt"
chown -R sportsbot:sportsbot "$OUT"
echo "exported to $OUT"
