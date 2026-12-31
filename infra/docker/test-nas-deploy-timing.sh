#!/bin/bash
# Local test of the deploy step timing (nas-deploy-timing.sh), without a NAS.
#   bash infra/docker/test-nas-deploy-timing.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
export LENIE_AGENT_TASKS_DIR="$TMP"
PROJECT_ROOT="$SCRIPT_DIR/../.."
SERVICES=" backend frontend"
LOG="$TMP/logs/deploy-steps.jsonl"

# shellcheck source=nas-deploy-timing.sh
source "$SCRIPT_DIR/nas-deploy-timing.sh"

fails=0
check() { if [ "$2" -eq 0 ]; then echo "PASS $1"; else echo "FAIL $1"; fails=$((fails + 1)); fi; }
has() { grep -q "$1" "$LOG"; }

step pull_image backend true
has '"target":"prod".*"step":"pull_image","service":"backend","ms":[0-9]*,"ok":true'; check "udany krok zapisany" $?

rc=0; step health "" false || rc=$?
[ "$rc" -eq 1 ] && has '"step":"health".*"ok":false'; check "nieudany krok oddaje kod i jest zapisany" $?

# set -e konczy skrypt w srodku kroku: zapisuje go trap przez timing_finish.
( trap 'timing_finish $?' EXIT; set -e; step migrate "" bash -c 'exit 3' ) || true
has '"step":"migrate".*"ok":false'; check "przerwany krok zapisany" $?
has '"step":"total","service":"backend frontend".*"ok":false'; check "calosc zapisana jako nieudana" $?

[ "$(grep -c '"step":"migrate"' "$LOG")" -eq 1 ]; check "przerwany krok tylko raz" $?

LENIE_AGENT_TASKS_DIR="$TMP/brak"; TIMING_FILE=""
step connect "" true; check "brak katalogu nie przerywa" $?

if [ "$fails" -ne 0 ]; then echo "$fails testow nie przeszlo"; exit 1; fi
echo "Wszystkie testy czasow przeszly"
