#!/bin/bash
# Test slots on the NAS for nas-deploy.sh (sourced, not run on its own):
# docs/adr/adr-043-nas-test-slots.md, docs/deployment/nas/test-slots.md.
#
# A slot takes the backend and frontend of one branch. It has its own lock, its
# own registry (${NAS_COMPOSE_DIR}/.nas-slots/slot<N>.env, apart from the
# production registry so a slot never blocks a production deploy) and its own
# image tag. It belongs to a branch until --release; there is no expiry.
# Needs from the host: nas_ssh, log/ok/warn/error, wait_log, agent_* and the
# GHCR / Cloud Build functions of nas-deploy.sh.

SLOT_IDS="1 2 3 4"
SLOT_DB_MODE="shared"
SLOT_DB_CONTAINER="lenie-ai-db"
# Same list as WORKER_JOB_TYPES in backend/library/deploy_slot.py (test_deploy_slot.py compares them).
SLOT_WORKER_JOB_TYPES="channel_auto_analysis content_group_suggest entity_enrichment finish_chapter_analysis link_embedding model_catalog_check retention_sweep tool_candidate_detect"
# Slots above this number are extra: they start only when the NAS has room.
SLOT_STANDARD=2
SLOT_MIN_FREE_MB="${LENIE_SLOT_MIN_FREE_MB:-2000}"
SLOT_MAX_LOAD="${LENIE_SLOT_MAX_LOAD:-3}"
SLOTS_DIR="${NAS_COMPOSE_DIR}/.nas-slots"
SLOT_COMPOSE_FILE="${NAS_COMPOSE_DIR}/compose.slot.yaml"
SLOT_ENV_FILE="${NAS_DATA_ROOT:-/share/Container}/lenie-env/slot.env"

slot_field() { # entry body, key
    printf '%s\n' "$1" | sed -n "s/^$2=//p" | head -1
}

slot_read() { nas_ssh "cat '${SLOTS_DIR}/slot$1.env' 2>/dev/null" || true; }

slot_write() { # slot, state
    {
        printf 'branch=%s\n' "$(agent_clean "$AGENT_BRANCH")"
        printf 'commit=%s\n' "$(agent_clean "$AGENT_COMMIT")"
        printf 'reason=%s\n' "$(agent_clean "${AGENT_REASON:-brak powodu}")"
        printf 'state=%s\n' "$2"
        printf 'db=%s\n' "${SLOT_DB_MODE:-shared}"
        printf 'worker=%s\n' "${SLOT_WORKER:-}"
        printf 'updated=%s\n' "$(date +%s)"
        printf 'host=%s\n' "$(agent_clean "$(hostname)")"
        printf 'user=%s\n' "$(agent_clean "${USER:-${USERNAME:-unknown}}")"
    } | nas_ssh "mkdir -p '${SLOTS_DIR}' && cat > '${SLOTS_DIR}/slot$1.env'" \
        || warn "Nie udalo sie zapisac wpisu slotu $1 (${SLOTS_DIR})"
}

slot_db_name() { echo "lenie-slot$1"; }

slot_db_label() { # slot, entry body
    if [ "$(slot_field "$2" db)" = "own" ]; then echo "wlasna $(slot_db_name "$1")"; else echo "produkcyjna"; fi
}

slot_list() {
    local n body
    echo "Sloty testowe (${SLOTS_DIR}):"
    for n in $SLOT_IDS; do
        body=$(slot_read "$n")
        if [ -z "$body" ]; then echo "  slot $n: wolny"; continue; fi
        echo "  slot $n: $(slot_field "$body" branch) @ $(slot_field "$body" commit) [$(slot_field "$body" state)," \
            "$(( ($(date +%s) - $(slot_field "$body" updated)) / 60 )) min temu," \
            "baza $(slot_db_label "$n" "$body")$(w=$(slot_field "$body" worker); [ -z "$w" ] || echo ", worker $w")] http://${NAS_HOST}:310$n"
        echo "      powod: $(slot_field "$body" reason)"
    done
}

# Refuses a slot held by another branch, unless the user agreed (--ack-overwrite).
slot_check_owner() {
    local body owner
    body=$(slot_read "$1")
    owner=$(slot_field "$body" branch)
    if [ -z "$owner" ] || [ "$owner" = "$(agent_clean "$AGENT_BRANCH")" ]; then return 0; fi
    if [ "$ACK_OVERWRITE" = "true" ]; then
        warn "Przejmuje slot $1 od brancha ${owner} - uzyto --ack-overwrite"
        return 0
    fi
    wait_log blocked --reason=overwrite_conflict --detail="slot $1"
    error "Slot $1 zajmuje branch ${owner} ($(slot_field "$body" reason)). Uzyj drugiego slotu albo, za zgoda uzytkownika, --ack-overwrite."
}

# Slots held by this branch, lowest first.
slot_own() {
    local n body
    for n in $SLOT_IDS; do
        body=$(slot_read "$n")
        if [ "$(slot_field "$body" branch)" = "$(agent_clean "$AGENT_BRANCH")" ]; then echo "$n"; fi
    done
}

# --slot auto: this branch's slot, else the first free one.
slot_pick() {
    local n
    n=$(slot_own | head -1)
    if [ -n "$n" ]; then echo "$n"; return 0; fi
    for n in $SLOT_IDS; do
        if [ -z "$(slot_read "$n")" ] && ! nas_ssh "test -d '${NAS_COMPOSE_DIR}/.nas-slot$n.lock'"; then
            echo "$n"; return 0
        fi
    done
    return 1
}

# An extra slot takes CPU and memory from production, so it needs headroom.
# A slot that is already occupied only gets a new version and is not checked.
slot_check_capacity() {
    local n="$1" free load
    if [ "$n" -le "$SLOT_STANDARD" ] || [ -n "$(slot_read "$n")" ]; then return 0; fi
    read -r free load <<<"$(nas_ssh "echo \$(awk '/^MemAvailable:/{print int(\$2/1024)}' /proc/meminfo) \$(cut -d' ' -f1 /proc/loadavg)")"
    if [ -n "${free:-}" ] && [ -n "${load:-}" ] && [ "$free" -ge "$SLOT_MIN_FREE_MB" ] \
        && awk -v l="$load" -v m="$SLOT_MAX_LOAD" 'BEGIN { exit !(l < m) }'; then
        return 0
    fi
    if [ "$SKIP_PREFLIGHT" = "true" ]; then
        warn "NAS ma malo zapasu (wolne ${free:-?} MB, load ${load:-?}), ale --skip-preflight"
        return 0
    fi
    error "Dodatkowy slot $n: za malo zapasu na NAS (wolne ${free:-?} MB, minimum ${SLOT_MIN_FREE_MB}; load ${load:-?}, maksimum ${SLOT_MAX_LOAD}). Zwolnij slot albo sprobuj pozniej."
}

slot_compose() { # slot, compose arguments
    local n="$1"; shift
    nas_ssh "cd '${NAS_COMPOSE_DIR}' && LENIE_SLOT=$n LENIE_SLOT_DB_MODE=${SLOT_DB_MODE:-shared} LENIE_SLOT_DB_NAME='$([ "${SLOT_DB_MODE:-shared}" = "own" ] && slot_db_name "$n")' LENIE_BRANCH='${AGENT_BRANCH//[^A-Za-z0-9._\/-]/_}' LENIE_SLOT_WORKER_TYPES='${SLOT_WORKER:-}' ${NAS_DOCKER} compose --profile worker -p lenie-slot$n -f '${SLOT_COMPOSE_FILE}' $*"
}

# A shared slot runs on the production database: a branch with its own Alembic
# revision gets a database copy instead, and one without the isolation module is refused.
slot_check_branch() {
    git -C "$PROJECT_ROOT" cat-file -e HEAD:backend/library/deploy_slot.py 2>/dev/null \
        || error "Ten branch nie ma backend/library/deploy_slot.py. Scal origin/main."
    git -C "$PROJECT_ROOT" fetch -q origin main 2>/dev/null || warn "Nie udalo sie pobrac origin/main - porownuje ze stanem lokalnym"
    local migrations workers imports
    migrations=$(git -C "$PROJECT_ROOT" diff --name-only --diff-filter=A origin/main...HEAD -- backend/alembic/versions) \
        || error "Nie mozna porownac brancha z origin/main"
    if [ -n "$migrations" ]; then
        OWN_DB="true"
        warn "Branch dodaje migracje Alembica - slot dostanie wlasna kopie bazy: ${migrations}"
    fi
    workers=$(git -C "$PROJECT_ROOT" diff --name-only origin/main...HEAD -- backend/worker.py)
    if [ -n "$workers" ]; then
        OWN_DB="true"
        warn "Branch zmienia backend/worker.py - slot dostanie wlasna kopie bazy"
        [ -n "$WORKER" ] || warn "Zeby uruchomic zmiane workera w slocie, dodaj --worker TYPY"
    fi
    imports=$(git -C "$PROJECT_ROOT" diff --name-only origin/main...HEAD -- backend/imports)
    [ -z "$imports" ] || warn "Zmiany backend/imports nie beda testowane: nie ma ich w obrazie"
}

# --worker: a comma-separated list of allowed job types, or "none".
slot_check_worker_types() {
    local type
    if [ -z "$WORKER" ] || [ "$WORKER" = "none" ]; then return 0; fi
    [[ "$WORKER" =~ ^[a-z_]+(,[a-z_]+)*$ ]] || error "--worker przyjmuje typy zadan po przecinku albo none"
    for type in ${WORKER//,/ }; do
        [[ " $SLOT_WORKER_JOB_TYPES " == *" $type "* ]] \
            || error "Typ ${type} nie dziala w slocie. Dozwolone: ${SLOT_WORKER_JOB_TYPES// /, }"
    done
}

# The worker of this deploy: --worker, else what this branch already had in the slot.
slot_set_worker() { # previous registry entry
    SLOT_WORKER="$WORKER"
    if [ -z "$SLOT_WORKER" ] && [ "$(slot_field "$1" branch)" = "$(agent_clean "$AGENT_BRANCH")" ]; then
        SLOT_WORKER=$(slot_field "$1" worker)
    fi
    if [ "$SLOT_WORKER" = "none" ]; then SLOT_WORKER=""; fi
    if [ -n "$SLOT_WORKER" ]; then OWN_DB="true"; fi
}

# The old worker must not run while the database is migrated or replaced, nor stay after --worker none.
slot_worker_stop() { slot_compose "$1" "rm -sf worker"; }

slot_worker_up() {
    [ -z "${SLOT_WORKER:-}" ] && return 0
    slot_compose "$1" "up -d worker" || return 1
    sleep "${LENIE_SLOT_WORKER_DELAY:-10}"
    [ "$(nas_ssh "${NAS_DOCKER} inspect -f '{{.State.Running}} {{.RestartCount}}' lenie-slot$1-worker")" = "true 0" ]
}

slot_check_worker_support() {
    git -C "$PROJECT_ROOT" grep -q "^def check_worker" HEAD -- backend/library/deploy_slot.py \
        || error "Ten branch nie ma workera slotu. Scal origin/main."
}

slot_check_migrator() {
    git -C "$PROJECT_ROOT" grep -q "^def migrate" HEAD -- backend/library/deploy_slot.py \
        || error "Ten branch nie umie migrowac bazy slotu. Scal origin/main."
}

slot_psql() { # SQL without single quotes
    nas_ssh "${NAS_DOCKER} exec ${SLOT_DB_CONTAINER} psql -U postgres -d postgres -v ON_ERROR_STOP=1 -qAtc '$1'"
}

slot_db_exists() { [ -n "$(slot_psql "SELECT 1 FROM pg_database WHERE datname = \$\$$1\$\$" 2>/dev/null)" ]; }

slot_db_drop() { # slot
    slot_psql "DROP DATABASE IF EXISTS \"$(slot_db_name "$1")\" WITH (FORCE)" \
        || error "Nie udalo sie usunac bazy $(slot_db_name "$1")"
}

# The slot's database for this deploy: kept while the slot stays with the same
# branch, otherwise cloned from lenie-template.
slot_db_prepare() { # slot, previous registry entry
    local n="$1" prev="$2" db same="false"
    db=$(slot_db_name "$n")
    if [ "$(slot_field "$prev" branch)" = "$(agent_clean "$AGENT_BRANCH")" ] \
        && [ "$(slot_field "$prev" db)" = "own" ]; then same="true"; fi
    if [ "$SLOT_DB_MODE" != "own" ]; then
        # The slot changed hands: the previous branch's copy is not needed.
        if [ "$(slot_field "$prev" db)" = "own" ]; then slot_compose "$n" down && slot_db_drop "$n"; fi
        return 0
    fi
    if [ "$same" = "true" ] && [ "$REFRESH_DB" != "true" ] && slot_db_exists "$db"; then
        log "Slot $n zachowuje swoja baze ${db}"
        return 0
    fi
    slot_db_exists "lenie-template" \
        || error "Brak bazy lenie-template na NAS (docs/deployment/nas/test-slots.md, Own database)"
    slot_compose "$n" down || error "Nie udalo sie zatrzymac slotu $n"
    slot_db_drop "$n"
    log "Kopiuje lenie-template do ${db}..."
    slot_psql "CREATE DATABASE \"${db}\" TEMPLATE \"lenie-template\"" || error "Nie udalo sie utworzyc bazy ${db}"
}

# The command checks itself which database it migrates (library/deploy_slot.py).
slot_migrate() { # slot
    log "Migracje na bazie $(slot_db_name "$1")..."
    slot_compose "$1" "run --rm -T --no-deps server /app/.venv/bin/python -m library.deploy_slot migrate"
}

slot_release() {
    local n="$1"
    check_nas_connection
    agent_init
    slot_check_owner "$n"
    DEPLOY_LOCK_DIR="${NAS_COMPOSE_DIR}/.nas-slot$n.lock"
    trap 'release_lock' EXIT
    acquire_lock
    local body
    body=$(slot_read "$n")
    slot_compose "$n" down || error "Nie udalo sie zatrzymac slotu $n"
    if [ "$(slot_field "$body" db)" = "own" ]; then slot_db_drop "$n"; fi
    nas_ssh "rm -f '${SLOTS_DIR}/slot$n.env'"
    wait_log resumed --reason=user_test
    ok "Slot $n zwolniony"
}

slot_health() { # slot
    local i
    for i in $(seq 1 30); do
        if curl -sf -m 5 -o /dev/null "http://${NAS_HOST}:510$1/healthz"; then return 0; fi
        sleep "${LENIE_SLOT_HEALTH_DELAY:-3}"
    done
    return 1
}

slot_main() {
    local n="$SLOT" svc
    [[ "$n" == "auto" || " $SLOT_IDS " == *" $n "* ]] || error "--slot przyjmuje ${SLOT_IDS// /, } albo auto"
    slot_check_worker_types
    if [ "$RELEASE" = "true" ]; then
        if [ "$n" != "auto" ]; then slot_release "$n"; return 0; fi
        check_nas_connection
        agent_init
        local own
        own=$(slot_own)
        [ -n "$own" ] || { ok "Ten branch nie zajmuje zadnego slotu"; return 0; }
        for n in $own; do slot_release "$n"; release_lock; done
        return 0
    fi

    for svc in $SERVICES; do
        [[ "$svc" == "backend" || "$svc" == "frontend" ]] || error "Slot obsluguje tylko backend i frontend, nie ${svc}"
    done
    # A slot always holds both halves of one branch.
    SERVICES="backend frontend"
    if [ "$n" = "auto" ]; then
        check_nas_connection
        agent_init
        n=$(slot_pick) || error "Wszystkie sloty sa zajete (--list-deploys). Poczekaj albo popros uzytkownika o zwolnienie."
        ok "Wybrany slot $n"
    fi
    if [ "$SKIP_BUILD" = "true" ] || [ "$COMPOSE_ONLY" = "true" ] || { [ "$FROM_GHCR" != "true" ] && [ "$CLOUD_BUILD" != "true" ]; }; then
        error "Slot bierze obrazy tylko z GHCR albo Cloud Build (--cloud-build)"
    fi
    if [ "$PREFLIGHT_ONLY" != "true" ]; then
        local slot_log="${LENIE_DEPLOY_LOG:-${TMPDIR:-/tmp}/lenie-nas-slot$n-$(date +%Y%m%d-%H%M%S).log}"
        exec > >(tee -a "$slot_log") 2>&1
        echo "Log wdrozenia: ${slot_log}"
    fi
    SVC_REGISTRY_IMAGE[backend]="${REGISTRY}/lenie-ai-server:slot$n"
    SVC_REGISTRY_IMAGE[frontend]="${REGISTRY}/lenie-ai-frontend:slot$n"

    slot_check_branch
    if [ "$CLOUD_BUILD" != "true" ] && ghcr_is_down; then
        warn "GHCR nie odpowiada - obrazy zbuduje Google Cloud Build"
        CLOUD_BUILD="true"
    fi
    [ "$CLOUD_BUILD" = "true" ] || resolve_ghcr_tag
    TIMING_TARGET="slot$n"
    step connect "" check_nas_connection
    step preflight "" preflight_nas
    slot_check_capacity "$n"
    if [ "$PREFLIGHT_ONLY" = "true" ]; then return 0; fi
    nas_ssh "test -f '${SLOT_ENV_FILE}'" || error "Brak ${SLOT_ENV_FILE} na NAS. Uruchom: bash infra/docker/nas-slot-minio-user.sh"

    trap 'rc=$?; timing_finish "$rc"; release_lock; notify_result "$rc"' EXIT
    trap 'exit 130' INT TERM
    if [ "$CLOUD_BUILD" = "true" ]; then step cloud_build "" cloud_build_images; fi

    agent_init
    DEPLOY_LOCK_DIR="${NAS_COMPOSE_DIR}/.nas-slot$n.lock"
    acquire_lock
    slot_check_owner "$n"
    local prev
    prev=$(slot_read "$n")
    slot_set_worker "$prev"
    [ -z "$SLOT_WORKER" ] || slot_check_worker_support
    # A branch that already has its own copy in this slot keeps using it.
    if [ "$OWN_DB" = "true" ] || { [ "$(slot_field "$prev" branch)" = "$(agent_clean "$AGENT_BRANCH")" ] \
        && [ "$(slot_field "$prev" db)" = "own" ]; }; then
        SLOT_DB_MODE="own"
        slot_check_migrator
        slot_db_exists "$(slot_db_name "$n")" || slot_db_exists "lenie-template" \
            || error "Brak bazy lenie-template na NAS (docs/deployment/nas/test-slots.md, Own database)"
    fi
    slot_write "$n" deploying
    wait_log deploy_start --detail="slot $n"

    local done_ok="false"
    if scp -q "${SCRIPT_DIR}/compose.slot.yaml" "${NAS_USER}@${NAS_HOST}:${SLOT_COMPOSE_FILE}"; then
        if [ "$CLOUD_BUILD" = "true" ]; then
            step pull_cloud backend pull_from_cloud backend && step pull_cloud frontend pull_from_cloud frontend
        else
            pull_from_ghcr backend && pull_from_ghcr frontend
        fi && slot_worker_stop "$n" \
            && step db_prepare "" slot_db_prepare "$n" "$prev" \
            && { [ "$SLOT_DB_MODE" != "own" ] || step migrate "" slot_migrate "$n"; } \
            && step compose_up "" slot_compose "$n" "up -d server frontend" && step health "" slot_health "$n" \
            && { [ -z "$SLOT_WORKER" ] || step worker_up "" slot_worker_up "$n"; } && done_ok="true"
    fi
    if [ "$done_ok" != "true" ]; then
        slot_write "$n" failed
        error "Slot $n nie wystartowal. Logi: ssh ${NAS_USER}@${NAS_HOST} ${NAS_DOCKER} logs lenie-slot$n-server${SLOT_WORKER:+ (albo lenie-slot$n-worker)}"
    fi

    slot_write "$n" deployed
    wait_log deploy_end --reason=udane
    wait_log blocked --reason=user_test --detail="slot $n: ${AGENT_REASON:-}"
    ok "Slot $n gotowy: http://${NAS_HOST}:310$n  (adres API: http://${NAS_HOST}:510$n)"
    [ -z "$SLOT_WORKER" ] || ok "Worker slotu obsluguje: ${SLOT_WORKER} (bez schedulera - zadanie zakolejkuj w slocie)"
    ok "Po tescie: bash infra/docker/nas-deploy.sh --slot $n --release"
}
