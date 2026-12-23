#!/bin/bash
# The operator's fresh start of 2026-12-23, in one go (docs/FRESH_START_2026-12-23.md):
#   bash /opt/sportsbot/deploy/fresh_start.sh
# 1. table tennis: on paper      2. tennis: the new model, on paper
# 3. Kalshi 15-minute: coins live, the rest on paper      4. maker test, seven sports: live
# Steps 3 and 4 each ask for the typed LIVE; answer anything else and that one stays as it was.
B=${FRESH_DIR:-/opt/sportsbot}
echo "== 1 of 4: table tennis on paper";  bash $B/deploy/golive_sleeve.sh tabletennis paper
echo; echo "== 2 of 4: tennis on paper";  bash $B/deploy/golive_sleeve.sh tennis paper
echo; echo "== 3 of 4: Kalshi 15-minute, coins with real money"; bash $B/deploy/golive_sleeve.sh crypto15; K=$?
echo; echo "== 4 of 4: maker test, real money";       bash $B/deploy/golive.sh fresh; M=$?
echo
echo "Kalshi 15-minute: $([ $K -eq 0 ] && echo live || echo 'NOT started, see above')"
echo "Maker test:       $([ $M -eq 0 ] && echo live || echo 'NOT started, see above')"
echo "Stop everything at once: touch $B/data/KILL_SWITCH"
