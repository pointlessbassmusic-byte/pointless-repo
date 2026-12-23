#!/bin/bash
# Add (or replace) the Kalshi API key only. Run as root on the server:
#   bash /opt/sportsbot/deploy/keys_kalshi.sh
# For the crypto15 sleeve (docs/SLEEVES_2026-12-22.md). Unlike keys.sh it asks nothing about the
# maker test and never touches config/maker_test.local.yaml, so a running test's venue and
# deposit stay as they are. Writes /opt/sportsbot/.env (mode 600, backed up first) and
# secrets/kalshi.pem; never prints a secret.
umask 077
B=${SLEEVE_DIR:-/opt/sportsbot}; ENV=$B/.env; PEM=$B/secrets/kalshi.pem
mkdir -p $B/secrets; touch "$ENV"; cp -p "$ENV" "$ENV.bak.$(date +%s)"
setkey() { grep -v "^$1=" "$ENV" > "$ENV.tmp"; printf '%s=%s\n' "$1" "$2" >> "$ENV.tmp"; mv "$ENV.tmp" "$ENV"; }

echo "=== KALSHI: kalshi.com/account/profile > API Keys > Create New API Key (RSA or Ed25519) ==="
read -rp "Kalshi Key ID (Enter to cancel): " KID
[ -n "$KID" ] || { echo "Nothing changed."; exit 0; }
echo "Paste the Kalshi PRIVATE key (all lines, BEGIN to END), then press Enter:"
: > "$PEM.new"
while IFS= read -r line; do printf '%s\n' "$line" >> "$PEM.new"; [[ $line == *"-----END"* ]] && break; done
if ! openssl pkey -in "$PEM.new" -noout 2>/dev/null; then
  echo "!! Not a valid private key. Kalshi NOT updated."; rm -f "$PEM.new"; exit 1
elif ! openssl pkey -in "$PEM.new" -noout -text 2>/dev/null | grep -qiE "^ED25519|modulus:"; then
  echo "!! Not an RSA or Ed25519 key: Kalshi cannot verify it. Kalshi NOT updated."; rm -f "$PEM.new"; exit 1
fi
mv "$PEM.new" "$PEM"; setkey KALSHI_API_KEY_ID "$KID"; setkey KALSHI_PRIVATE_KEY_PATH "$PEM"; setkey KALSHI_ENV prod
chown -R sportsbot:sportsbot "$ENV" $B/secrets 2>/dev/null || true
chmod 600 "$ENV"
echo "Kalshi saved (key type OK). Nothing else was changed."
echo; echo "=== CHECK (live_gate WARNs until golive_sleeve.sh; nothing should FAIL) ==="
cd $B && sudo -u sportsbot .venv/bin/sportsbot sleeve-doctor crypto15
