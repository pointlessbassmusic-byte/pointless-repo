#!/bin/bash
# Switch one small guarded live test ("sleeve") on or off. docs/SLEEVES_2026-12-22.md
#   bash /opt/sportsbot/deploy/golive_sleeve.sh crypto15          go live (preflight, typed LIVE, pinned commit)
#   bash /opt/sportsbot/deploy/golive_sleeve.sh crypto15 paper    run it in paper (no orders): the rehearsal
#   bash /opt/sportsbot/deploy/golive_sleeve.sh crypto15 stop     stop it (resting orders are cancelled)
# Sleeves: crypto15 (Kalshi 15-minute crypto streak maker), tennis (Polymarket US in-play micro book),
# tabletennis (Polymarket US, $0.50 a bet on its own $10).
# pmus15 (Polymarket US 15-minute coin markets, half the Kalshi bot's bets; run crypto15 first, its size is read from there)
# other15 (Kalshi 15-minute markets that are not coins, and XRP and Dogecoin) is paper only; going live with crypto15 starts it too.
# Halt everything at once: touch /opt/sportsbot/data/KILL_SWITCH   (rm it to resume)
set -e
B=${SLEEVE_DIR:-/opt/sportsbot}; N=$1; ACT=${2:-live}
case "$N" in crypto15|other15|pmus15|tennis|tabletennis) ;; *) echo "usage: golive_sleeve.sh crypto15|other15|pmus15|tennis|tabletennis [paper|stop]"; exit 1;; esac
U=sportsbot-sleeve-$N; D=/etc/systemd/system/$U.service.d; C=config/sleeve_$N.local.yaml
if [ ! -f /etc/systemd/system/$U.service ]; then cp $B/deploy/$U.service /etc/systemd/system/; systemctl daemon-reload; fi
if [ "$ACT" = "stop" ]; then
  systemctl disable -q $U || true; systemctl stop $U; rm -f $D/live.conf; systemctl daemon-reload
  echo "Sleeve $N stopped. Open positions stay on the venue until they settle."; exit 0
fi
cd $B
if [ "$ACT" = "paper" ]; then
  rm -f $D/live.conf; systemctl daemon-reload; systemctl enable -q $U || true; systemctl restart $U; sleep 5   # a reboot brings it back
  journalctl -u $U --no-pager --since "-20s" | grep -E "sleeve starting" | tail -1
  echo "Paper run started (no orders). See it: sudo -u sportsbot .venv/bin/sportsbot sleeve-status $N --mode paper"; exit 0
fi
[ "$N" != "other15" ] || { echo "other15 is paper only: golive_sleeve.sh other15 paper"; exit 1; }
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
  echo "$NS coin markets are listed; each can take ONE order a window, so several dollars can be at risk at once."
  echo "The size below is for BTC, ETH and SOL after a run of three."
  echo "With no streak: \$0.75. The other coins after a run of three: \$0.25. Both before the win-rate sizes below."
  echo "A coin that has won over 55% of one kind of bet gets 1.875 times that size, 75% or more gets 3.75 times (\$3 becomes \$5.62 or \$11.25)."
  echo "Bitcoin, Solana, Zcash and BNB then bet TWICE that, on both kinds of bet (\$3 becomes \$6, \$11.25 or \$22.50 on Bitcoin and Solana streaks)."
  echo "A coin that has won over 60% of one kind of bet bets at least \$2.81 on that kind, over 65% at least \$11.14."
  echo "All bets in one 15-minute window together can lose at most \$100 here."
  echo "XRP, Dogecoin and every market that is not a coin run on paper only."
  read -rp "Dollars per order on BTC, ETH and SOL, 1 to 3 (one fixed size) [$CUR]: " ST; ST=${ST:-$CUR}
  echo "$ST" | grep -qE '^[123](\.[0-9]+)?$' || { echo "Not between 1 and 3; nothing changed."; exit 1; }
  sed -i "s/^stake_usd: *[0-9.]*/stake_usd: $ST/" $C
  WHERE=", $NS coin markets"
fi
if [ "$N" = "pmus15" ]; then
  echo "Each bet is HALF of what the Kalshi bot bets on the same coin at that moment (the check below lists them in dollars),"
  echo "and at least \$2.81 on a kind of bet that coin has won over 60% of on Kalshi, \$5.57 over 65%."
  echo "Both bots bet on the same windows, so the two bets win and lose together."
  echo "All bets in one 15-minute window together can lose at most \$50 here (and \$100 on Kalshi)."
  echo "Stops for good at \$150 lost, and at \$51 lost outside the Bitcoin, Ethereum and Solana streak bets."
  WHERE=" (6 coin markets, half of the Kalshi bot's bets)"
fi
chown sportsbot:sportsbot $C
SHA=$(sudo -u sportsbot .venv/bin/python -c "from sportsbot.bot.livegate import checkout_head; print(checkout_head() or '')")
[ -n "$SHA" ] || { echo "Cannot read the checkout's commit -- not going live."; exit 1; }
set +e
sudo -u sportsbot SPORTSBOT_LIVE=1 SPORTSBOT_LIVE_COMMIT=$SHA .venv/bin/sportsbot sleeve-doctor $N -c $C
RC=$?
set -e
[ $RC -eq 0 ] || { echo "Preflight FAILS -- not going live. (Kalshi key: bash $B/deploy/keys_kalshi.sh; Polymarket US key: bash $B/deploy/keys.sh)"; exit 1; }
VEN=$(sed -n 's/^venue: *\([a-z_]*\).*/\1/p' $C); STK=$(sed -n 's/^stake_usd: *\([0-9.]*\).*/\1/p' $C); STP=$(sed -n 's/^stop_usd: *\([0-9.]*\).*/\1/p' $C)
echo "Code to run live: $(sudo -u sportsbot git log -1 --format='%h %s' 2>/dev/null || echo ${SHA:0:10})"
SIZ=" (normal size \$$STK)"; [ "$N" != "pmus15" ] || SIZ=""
read -rp "Type LIVE to place real orders$SIZ on $VEN$WHERE (sleeve $N, stops for good at \$$STP lost): " OK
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
  *"mode=live"*) [ "$N" != "crypto15" ] || bash "$0" other15 paper || echo "The paper run of the other markets did not start."
    echo "Live. Follow it: journalctl -u $U -f   Status: sudo -u sportsbot $B/.venv/bin/sportsbot sleeve-status $N -c $B/$C   Stop: bash $B/deploy/golive_sleeve.sh $N stop" ;;
  *"mode=paper"*) echo "NOT LIVE -- the sleeve started in PAPER mode:"; echo "  ${START##*: }"; exit 1 ;;
  *) echo "NOT CONFIRMED -- no start line yet. Check: journalctl -u $U -n 30"; exit 1 ;;
esac
