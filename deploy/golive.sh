#!/bin/bash
# Turn the $1 maker test on: points sportsbot.service at config/maker_test.local.yaml with
# SPORTSBOT_LIVE=1 (the second of the two live gates), after a passing preflight
# and a typed confirmation, pinned to the checkout's current commit. Halt with:
# touch /opt/sportsbot/data/KILL_SWITCH (blocks every cycle and cancels resting orders;
# rm it to resume)
# or: bash /opt/sportsbot/deploy/golive.sh stop
# Fresh start (new settings from the tracked files, then the same go-live): golive.sh fresh
set -e
B=/opt/sportsbot; D=/etc/systemd/system/sportsbot.service.d
if [ "$1" = "stop" ]; then
  systemctl stop sportsbot; rm -f $D/maker_test.conf; systemctl daemon-reload
  echo "Live test stopped; sportsbot.service back to its default (paper) command."; exit 0
fi
cd $B
if [ "$1" = "fresh" ]; then
  # A fresh start: rebuild both operator copies from the tracked files (new sports, per-sport budgets and
  # loss limits, the date losses count from), keeping the venue and the deposit. Old copies are kept beside them.
  . $B/deploy/maker_local.sh
  A=$B/config/allocation.local.yaml
  [ -f "$MAKER_LOCAL" ] || { echo "No maker test set up yet -- run keys.sh first"; exit 1; }
  X=$(maker_default_venue); DEP=$(sed -n "/^  real:/{n;s/.*starting_balance: *\([0-9.]*\).*/\1/p}" "$MAKER_LOCAL")
  read -rp "Dollars put into $X in all, bonus included [$DEP]: " PAID; PAID=${PAID:-$DEP}   # never D: that is the drop-in folder
  echo "$PAID" | grep -qE '^[0-9]+(\.[0-9]+)?$' || { echo "Not a number; nothing changed."; exit 1; }
  STAMP=$(date +%Y%m%d-%H%M%S)
  mv "$MAKER_LOCAL" "$MAKER_LOCAL.$STAMP"; [ ! -f "$A" ] || mv "$A" "$A.$STAMP"
  maker_local_config "$PAID" "$X"
  echo "Fresh settings written (old ones: *.$STAMP). Budgets and loss limits per sport:"
  sed -n 's/^  \([a-z_]*\)\/\([a-z]*\)\/maker: *{budget_usd: \([0-9.]*\), loss_limit_usd: \([0-9.]*\)}.*/  \1 (\2): up to $\3 at once, stops for good at $\4 lost/p' "$A"
fi
grep -qs '^mode: live' config/maker_test.local.yaml || { echo "config/maker_test.local.yaml is not mode: live -- run keys.sh first"; exit 1; }
# Pin the code: the live unit runs from the self-updating checkout, so a crash or
# reboot would otherwise restart it on whatever the daily pull brought in. With the
# pin, any other commit trades paper until this script is re-run (sportsbot/bot/livegate.py).
SHA=$(sudo -u sportsbot .venv/bin/python -c "from sportsbot.bot.livegate import checkout_head; print(checkout_head() or '')")
[ -n "$SHA" ] || { echo "Cannot read the checkout's commit -- not going live."; exit 1; }
if sudo -u sportsbot SPORTSBOT_LIVE=1 SPORTSBOT_LIVE_COMMIT=$SHA .venv/bin/sportsbot doctor -c config/maker_test.local.yaml | grep -q "overall: FAIL"; then
  echo "Preflight FAILS -- not going live. Run: bash $B/deploy/keys.sh"; exit 1
fi
VENUE=$(sed -n 's/^exchange: *\([a-z_]*\).*/\1/p' config/maker_test.local.yaml)
echo "Code to run live: $(sudo -u sportsbot git log -1 --format='%h %s' 2>/dev/null || echo ${SHA:0:10})"
read -rp "Type LIVE to place real \$1 orders on ${VENUE:-kalshi} with this code: " OK
[ "$OK" = "LIVE" ] || { echo "Not confirmed; nothing changed."; exit 1; }
# .env is read after the drop-in below, so a SPORTSBOT_LIVE line in it wins. The typed
# LIVE above is the operator's decision; the template's SPORTSBOT_LIVE=0 must not undo it.
. $B/deploy/maker_local.sh
OVR=$(env_live_override $B/.env)
if [ -n "$OVR" ]; then
  clear_env_live_override $B/.env
  echo "Removed SPORTSBOT_LIVE=$OVR from .env (backup kept): it overrode this script's switch."
fi
mkdir -p $D
cat > $D/maker_test.conf <<EOF
[Service]
Environment=SPORTSBOT_LIVE=1
Environment=SPORTSBOT_LIVE_COMMIT=$SHA
ExecStart=
ExecStart=$B/.venv/bin/sportsbot run -c $B/config/maker_test.local.yaml
EOF
systemctl daemon-reload && systemctl restart sportsbot
sleep 8; systemctl --no-pager status sportsbot | head -5
# Say "Live" only when the bot itself says so: the runner logs "LIVE: armed at approved
# commit ..." when all three gates hold, and "forcing paper mode" with the reason otherwise.
START=$(journalctl -u sportsbot --no-pager --since "-40s" 2>/dev/null | grep -E "LIVE: armed|forcing paper mode" | tail -1)
case "$START" in
  *"LIVE: armed"*) echo "Live. Follow it: journalctl -u sportsbot -f   Stop: bash $B/deploy/golive.sh stop" ;;
  *"forcing paper mode"*) echo "NOT LIVE -- the bot started in PAPER mode:"; echo "  ${START##*runner: }"; exit 1 ;;
  *) echo "NOT CONFIRMED -- no start line from the bot yet. Check: journalctl -u sportsbot -n 30 | grep -E 'LIVE|paper'"; exit 1 ;;
esac
