#!/bin/bash
# Local test of the slot registry and guards (nas-deploy-slot.sh), without a NAS.
#   bash infra/docker/test-nas-deploy-slot.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TMP_ROOT="$(mktemp -d)"
trap 'rm -rf "$TMP_ROOT"' EXIT

PROJECT_ROOT="$TMP_ROOT/repo"
NAS_COMPOSE_DIR="$TMP_ROOT/lenie-compose"
NAS_HOST="test-nas"
NAS_DOCKER="docker"
ACK_OVERWRITE="false"
mkdir -p "$NAS_COMPOSE_DIR"
nas_ssh() { bash -c "$1"; }
log() { :; }
ok() { echo "ok: $*"; }
warn() { echo "warn: $*"; }
error() { echo "error: $*"; exit 1; }
wait_log() { :; }

# shellcheck source=nas-deploy-agents.sh
source "$SCRIPT_DIR/nas-deploy-agents.sh"
# shellcheck source=nas-deploy-slot.sh
source "$SCRIPT_DIR/nas-deploy-slot.sh"

fails=0
check() { if [ "$2" -eq 0 ]; then echo "PASS $1"; else echo "FAIL $1"; fails=$((fails + 1)); fi; }
passes() { if ( "$@" ) >/dev/null 2>&1; then echo 0; else echo 1; fi; }

AGENT_BRANCH="agent-a"; AGENT_COMMIT="abc"; AGENT_REASON="test"; AGENT_ENTRY_NAME="agent-a"
check "wolny slot mozna zajac" "$(passes slot_check_owner 1)"
slot_write 1 deployed
check "wlasny slot mozna wdrozyc ponownie" "$(passes slot_check_owner 1)"
[[ "$(slot_list)" == *"slot 1: agent-a @ abc [deployed"*"slot 4: wolny"* ]]; check "lista pokazuje zajety i wolny slot" $?

AGENT_BRANCH="agent-b"
check "cudzy slot jest chroniony" $((1 - $(passes slot_check_owner 1)))
ACK_OVERWRITE="true"
check "za zgoda mozna przejac" "$(passes slot_check_owner 1)"
ACK_OVERWRITE="false"

AGENT_BRANCH="agent-a"
[ "$(slot_pick)" = "1" ]; check "auto wraca do wlasnego slotu" $?
AGENT_BRANCH="agent-b"
[ "$(slot_pick)" = "2" ]; check "auto bierze pierwszy wolny" $?
mkdir "$NAS_COMPOSE_DIR/.nas-slot2.lock"
[ "$(slot_pick)" = "3" ]; check "auto omija slot z blokada" $?
rmdir "$NAS_COMPOSE_DIR/.nas-slot2.lock"
for i in 2 3 4; do slot_write "$i" deployed; done
AGENT_BRANCH="agent-c"
check "brak wolnego slotu = blad" $((1 - $(passes slot_pick)))
rm -f "$SLOTS_DIR"/slot[234].env

# Zapas NAS dla dodatkowych slotow (nas_ssh podmienione na staly odczyt).
SKIP_PREFLIGHT="false"
nas_state() { nas_ssh() { case "$1" in *MemAvailable*) echo "$STATE" ;; *) bash -c "$1" ;; esac; }; }
nas_state
STATE="8000 0.9"; check "slot 3 przy zapasie" "$(passes slot_check_capacity 3)"
STATE="500 0.9"; check "slot 3 bez pamieci odrzucony" $((1 - $(passes slot_check_capacity 3)))
STATE="8000 5.1"; check "slot 3 przy duzym load odrzucony" $((1 - $(passes slot_check_capacity 3)))
STATE=""; check "slot 3 bez odczytu odrzucony" $((1 - $(passes slot_check_capacity 3)))
STATE="500 5.1"; check "slot 2 bez warunku" "$(passes slot_check_capacity 2)"

# Wpis slotu nie jest konfliktem dla wdrozenia produkcyjnego.
AGENT_SERVICES="backend"; agent_scan conflict
[ "$AGENT_HITS" -eq 0 ]; check "slot nie blokuje produkcji" $?

# Straznik brancha: repozytorium testowe z origin/main.
git init -q -b main "$PROJECT_ROOT"
commit() { git -C "$PROJECT_ROOT" add -A && git -C "$PROJECT_ROOT" -c user.name=t -c user.email=t@example.invalid commit -qm "$1"; }
mkdir -p "$PROJECT_ROOT/backend/library" "$PROJECT_ROOT/backend/alembic/versions"
echo x >"$PROJECT_ROOT/backend/alembic/versions/old.py"
commit base
git -C "$PROJECT_ROOT" update-ref refs/remotes/origin/main HEAD
check "branch bez izolacji jest odrzucany" $((1 - $(passes slot_check_branch)))
echo x >"$PROJECT_ROOT/backend/library/deploy_slot.py"; commit isolation
check "branch bez migracji przechodzi" "$(passes slot_check_branch)"
echo x >"$PROJECT_ROOT/backend/alembic/versions/new.py"; commit migration
check "branch z migracja jest odrzucany" $((1 - $(passes slot_check_branch)))

if [ "$fails" -ne 0 ]; then echo "$fails testow nie przeszlo"; exit 1; fi
echo "Wszystkie testy slotow przeszly"
