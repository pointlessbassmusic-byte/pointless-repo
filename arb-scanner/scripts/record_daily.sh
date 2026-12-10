#!/usr/bin/env bash
# One daily run of the Fed + G10 decision recorders (records only, never
# trades). Used by .github/workflows/recorders.yml so the record no longer
# depends on a chat session staying awake (it slept 2026-11-13 .. 12-10 and
# missed the December FOMC). Run from arb-scanner/.
#
# Kalshi rate-limits back-to-back series reads: fed_watch exits non-zero on a
# 429 and cb_watch skips the bank, so each is retried after a pause. A run
# that would shrink a committed CSV is refused (exit 3) and the CSVs restored:
# rows are only ever added or settled.
set -uo pipefail
TRIES=${RECORD_TRIES:-4}; PAUSE=${RECORD_PAUSE:-75}
rows() { [ -f "$1" ] && tail -n +2 "$1" | grep -c . || echo 0; }
F=docs/fed_signals.csv; C=docs/cb_signals.csv
f0=$(rows $F); c0=$(rows $C)
cp -p $F $F.before 2>/dev/null || true; cp -p $C $C.before 2>/dev/null || true

ok=1
for i in $(seq "$TRIES"); do
  if python -m src.fed_watch > "${TMPDIR:-/tmp}/fed.out" 2>&1; then ok=0; break; fi
  echo "fed_watch attempt $i failed: $(tail -1 "${TMPDIR:-/tmp}/fed.out")"; sleep "$PAUSE"
done
grep -E "^restored|^recorded|^record" "${TMPDIR:-/tmp}/fed.out" || true
[ $ok -eq 0 ] || echo "::warning::fed_watch did not complete in $TRIES attempts"

skipped=1
for i in $(seq "$TRIES"); do
  python -m src.cb_watch > "${TMPDIR:-/tmp}/cb.out" 2>&1 || { echo "cb_watch attempt $i failed: $(tail -1 "${TMPDIR:-/tmp}/cb.out")"; sleep "$PAUSE"; continue; }
  if grep -q "skipped$" "${TMPDIR:-/tmp}/cb.out"; then
    echo "cb_watch attempt $i: $(grep -c 'skipped$' "${TMPDIR:-/tmp}/cb.out") bank(s) rate-limited"; sleep "$PAUSE"
  else skipped=0; break; fi
done
grep -E "^restored|^recorded|^record|^[a-z]+ 20[0-9-]+ +\(" "${TMPDIR:-/tmp}/cb.out" || true
[ $skipped -eq 0 ] || echo "::warning::cb_watch still had skipped banks after $TRIES attempts"

f1=$(rows $F); c1=$(rows $C)
if [ "$f1" -lt "$f0" ] || [ "$c1" -lt "$c0" ]; then
  echo "::error::a recorder CSV shrank (fed $f0 -> $f1, cb $c0 -> $c1); restoring and refusing"
  [ -f $F.before ] && mv $F.before $F; [ -f $C.before ] && mv $C.before $C
  exit 3
fi
rm -f $F.before $C.before
echo "rows: fed $f0 -> $f1, cb $c0 -> $c1"
# a fed_watch that never ran is a failed day even if cb_watch did
[ $ok -eq 0 ]
