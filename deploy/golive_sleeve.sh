#!/bin/bash
# Switch one small guarded live test ("sleeve") on or off. docs/SLEEVES_2026-12-22.md
#   bash /opt/sportsbot/deploy/golive_sleeve.sh crypto15          go live (preflight, typed LIVE, pinned commit)
#   bash /opt/sportsbot/deploy/golive_sleeve.sh crypto15 paper    run it in paper (no orders): the rehearsal
#   bash /opt/sportsbot/deploy/golive_sleeve.sh crypto15 stop     stop it (resting orders are cancelled)
# Sleeves: crypto15 (Kalshi 15-minute crypto streak maker), tennis (Polymarket US in-play micro book),
# tabletennis (Polymarket US, $0.50 a bet on its own $10).
# Halt everything at once: touch /opt/sportsbot/data/KILL_SWITCH   (rm it to resume)
set -e
B=${SLEEVE_DIR:-/opt/sportsbot}; N=$1; ACT=${2:-live}
case "$N" in crypto15|tennis|tabletennis|perps) ;; *) echo "usage: golive_sleeve.sh crypto15|tennis|tabletennis|perps [paper|stop]"; exit 1;; esac
U=sportsbot-sleeve-$N; D=/etc/systemd/system/$U.service.d; C=config/sleeve_$N.local.yaml
if [ ! -f /etc/systemd/system/$U.service ]; then cp $B/deploy/$U.service /etc/systemd/system/; systemctl daemon-reload; fi
if [ "$ACT" = "stop" ]; then
  systemctl disable -q $U || true; systemctl stop $U; rm -f $D/live.conf; systemctl daemon-reload
  echo "Sleeve $N stopped. Open positions stay on the venue until they settle."; exit 0
fi
cd $B
if [ "$ACT" = "paper" ]; then
  rm -f $D/live.conf; systemctl daemon-reload; systemctl enable -q $U; systemctl restart $U; sleep 5
  journalctl -u $U --no-pager --since "-20s" | grep -E "sleeve starting" | tail -1
  echo "Paper run started (no orders). See it: sudo -u sportsbot .venv/bin/sportsbot sleeve-status $N --mode paper"; exit 0
fi
[ "$N" = "perps" ] && { echo "perps is PAPER ONLY: it has no order path yet. Start it with: bash $B/deploy/golive_sleeve.sh perps paper"; exit 1; }
[ "$ACT" = "live" ] || { echo "unknown action '$ACT' (paper | stop, or nothing to go live)"; exit 1; }
# The operator's copy: git-ignored, so the daily pull never stalls on it. Its mode: live is one gate of
# three; without SPORTSBOT_LIVE=1 and the commit pin (the drop-in below) the sleeve still trades paper.
# The copy is rewritten from the tracked file on EVERY run, so a change to the tracked rule (a new
# registration, the list of markets) always reaches the box: a copy made earlier kept the old size and
# stop for tennis, and would have kept three coins for crypto15. The one value the operator chooses,
# crypto15's dollars per order, is carried over as the default answer.
CUR=""
if [ "$N" = "crypto15" ] && [ -f $C ]; then CUR=$(sed -n 's/^stake_usd: *\([0-9.]*\).*/\1/p' $C); fi
cp config/sleeve_$N.yaml $C
sed -i 's/^mode: paper /mode: live  /' $C
WHERE=""
if [ "$N" = "crypto15" ]; then
  CUR=${CUR:-$(sed -n 's/^stake_usd: *\([0-9.]*\).*/\1/p' $C)}
  NS=$(grep -cE '^  - KX' $C)
  echo "$NS 15-minute markets are listed; each can take ONE order a window, so several dollars can be at risk at once."
  read -rp "Dollars per order, 1 to 3 (one fixed size) [$CUR]: " ST; ST=${ST:-$CUR}
  echo "$ST" | grep -qE '^[123](\.[0-9]+)?$' || { echo "Not between 1 and 3; nothing changed."; exit 1; }
  sed -i "s/^stake_usd: *[0-9.]*/stake_usd: $ST/" $C
  WHERE=", $NS 15-minute markets"
fi
chown sportsbot:sportsbot $C
SHA=$(sudo -u sportsbot .venv/bin/python -c "from sportsbot.bot.livegate import checkout_head; print(checkout_head() or '')")
[ -n "$SHA" ] || { echo "Cannot read the checkout's commit -- not going live."; exit 1; }
set +e
sudo -u sportsbot SPORTSBOT_LIVE=1 SPORTSBOT_LIVE_COMMIT=$SHA .venv/bin/sportsbot sleeve-doctor $N -c $C
RC=$?
set -e
[ $RC -eq 0 ] || { echo "Preflight FAILS -- not going live. (Kalshi key: bash $B/deploy/keys_kalshi.sh)"; exit 1; }
VEN=$(sed -n 's/^venue: *\([a-z_]*\).*/\1/p' $C); STK=$(sed -n 's/^stake_usd: *\([0-9.]*\).*/\1/p' $C); STP=$(sed -n 's/^stop_usd: *\([0-9.]*\).*/\1/p' $C)
echo "Code to run live: $(sudo -u sportsbot git log -1 --format='%h %s' 2>/dev/null || echo ${SHA:0:10})"
read -rp "Type LIVE to place real \$$STK orders on $VEN$WHERE (sleeve $N, stops for good at \$$STP lost): " OK
[ "$OK" = "LIVE" ] || { echo "Not confirmed; nothing changed."; exit 1; }
. $B/deploy/maker_local.sh
OVR=$(env_live_override $B/.env)
if [ -n "$OVR" ]; then
  clear_env_live_override $B/.env
  echo "Removed SPORTSBOT_LIVE=$OVR from .env (backup kept): it overrode this script's switch."
fi
mkdir -p $D
cat > $D/live.conf <<EOC
[Service]
Environment=SPORTSBOT_LIVE=1
Environment=SPORTSBOT_LIVE_COMMIT=$SHA
ExecStart=
ExecStart=$B/.venv/bin/sportsbot sleeve-run $N -c $B/$C
EOC
systemctl daemon-reload && systemctl enable -q $U && systemctl restart $U   # enabled: a reboot brings it back
sleep 8
START=$(journalctl -u $U --no-pager --since "-40s" 2>/dev/null | grep -E "sleeve starting" | tail -1)
case "$START" in
  *"mode=live"*) echo "Live. Follow it: journalctl -u $U -f   Status: sudo -u sportsbot $B/.venv/bin/sportsbot sleeve-status $N -c $B/$C   Stop: bash $B/deploy/golive_sleeve.sh $N stop" ;;
  *"mode=paper"*) echo "NOT LIVE -- the sleeve started in PAPER mode:"; echo "  ${START##*: }"; exit 1 ;;
  *) echo "NOT CONFIRMED -- no start line yet. Check: journalctl -u $U -n 30"; exit 1 ;;
esac
