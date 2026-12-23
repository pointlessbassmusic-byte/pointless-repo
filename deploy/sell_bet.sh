#!/bin/bash
# Sell one open tennis bet now, against the hold-to-the-end rule. The running bot does the selling.
#   bash /opt/sportsbot/deploy/sell_bet.sh              list the open bets
#   bash /opt/sportsbot/deploy/sell_bet.sh <part of the match's name>
cd "${SLEEVE_DIR:-/opt/sportsbot}" || exit 1
exec sudo -u sportsbot .venv/bin/sportsbot sleeve-sell tennis "$@"
