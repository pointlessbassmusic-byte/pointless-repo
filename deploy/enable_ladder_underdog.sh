#!/usr/bin/env bash
# Turn on the stake ladder and the $10 underdog bucket in the box's LIVE maker
# test copies (git-ignored operator files). Idempotent: a second run adds
# nothing. The live unit reads its config at start, so it takes effect at the
# next `bash deploy/golive.sh` (which shows the commit to approve).
set -euo pipefail
B=${SPORTSBOT_APP_DIR:-/opt/sportsbot}
C=$B/config/maker_test.local.yaml
A=$B/config/allocation.local.yaml
for f in "$C" "$A"; do [ -f "$f" ] || { echo "missing $f: run deploy/maker_local.sh first"; exit 1; }; done
for f in "$C" "$A"; do [ -z "$(tail -c1 "$f")" ] || echo >> "$f"; done
if ! grep -q '^underdog:' "$C"; then
  cat >> "$C" <<'YAML'

underdog:
  enabled: true
  sports: [baseball, hockey, football]
  improve: false
  min_spread_ticks: 1
  max_spread: 0.10
  sides: both
  stake_usd: 0.5
  max_stake_per_market: 1.0
  max_side_price: 0.35
  min_minutes_to_start: 10
  max_hours_to_start: 8
YAML
fi
if ! grep -q '^ladder:' "$C"; then
  printf '\nladder:\n  enabled: true\n  max_stake: 8.0\n' >> "$C"
fi
if ! grep -q 'underdog/maker' "$A"; then
  printf '  hockey/underdog/maker: {budget_usd: 5.0}\n  football/underdog/maker: {budget_usd: 5.0}\n' >> "$A"
fi
chown sportsbot:sportsbot "$C" "$A" 2>/dev/null || true
grep -n -A2 '^underdog:\|^ladder:' "$C"
grep -n 'underdog/maker' "$A"
echo "ready: run bash deploy/golive.sh to arm it"
