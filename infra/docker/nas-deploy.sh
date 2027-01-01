#!/bin/bash
set -euo pipefail

# Bash started from PowerShell may resolve System32 first: Windows ssh.exe gets NAS paths
# rewritten to C:/Program Files/Git/... and timeout.exe is a different program.
[ -x /usr/bin/ssh ] && PATH="/usr/bin:$PATH"

# ============================================================================
# NAS Deploy Script - Build, push to registry, and deploy via Docker Compose
# Usage:
#   ./nas-deploy.sh                          # Build, push & deploy all services
#   ./nas-deploy.sh frontend                 # Build, push & deploy frontend only
#   ./nas-deploy.sh backend app2             # Build, push & deploy backend + app2
#   ./nas-deploy.sh --skip-build frontend    # Push existing image & deploy
#   ./nas-deploy.sh --compose-only           # Only run compose up on NAS
#   ./nas-deploy.sh --sync-compose           # Copy compose.nas.yaml to NAS
# ============================================================================

# --- Configuration ---
NAS_HOST="192.168.200.7"
NAS_USER="admin"
NAS_DOCKER="/share/CACHEDEV2_DATA/.qpkg/container-station/bin/docker"
# /share/Container = udzial QTS (Container Station), odtwarzany przez system przy
# kazdym starcie. Nie uzywac recznych dowiazan (np. /share/ContainerNew): po
# restarcie 2026-09-24 zniknelo, a Docker zalozyl pusty katalog - patrz
# docs/deployment/nas/nas-incident-runbook.md.
NAS_DATA_ROOT="/share/Container"
NAS_COMPOSE_DIR="${NAS_DATA_ROOT}/lenie-compose"
NAS_COMPOSE_FILE="${NAS_COMPOSE_DIR}/compose.nas.yaml"
NAS_CONFIG_DIR="${NAS_DATA_ROOT}/lenie-config"
# Blokada rownoleglych deployow: katalog na NAS (mkdir jest atomowy, a QNAP nie
# ma flock). Chroni tez przed dwoma agentami/maszynami deployujacymi naraz.
DEPLOY_LOCK_DIR="${NAS_COMPOSE_DIR}/.nas-deploy.lock"
LOCK_MAX_AGE_S="${LENIE_DEPLOY_LOCK_MAX_AGE:-7200}"
REGISTRY="${NAS_HOST}:5005"

# Project root (two levels up from this script)
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
LOCAL_COMPOSE_FILE="${SCRIPT_DIR}/compose.nas.yaml"
LOCAL_SITE_RULES_FILE="${PROJECT_ROOT}/backend/data/site_rules.json"

# Rejestr wdrozen agentow (kto, z jakiego brancha, po co, czy czeka na test).
# shellcheck source=nas-deploy-agents.sh
source "${SCRIPT_DIR}/nas-deploy-agents.sh"
# Czasy krokow wdrozenia (docs/CICD/deploy-metrics.md).
# shellcheck source=nas-deploy-timing.sh
source "${SCRIPT_DIR}/nas-deploy-timing.sh"
# Sloty testowe (--slot): jeden branch obok produkcji.
# shellcheck source=nas-deploy-slot.sh
source "${SCRIPT_DIR}/nas-deploy-slot.sh"

# Service definitions: name | local image | registry image | dockerfile
# worker / cloud-bridge share the backend image (lenie-ai-server:latest) and
# have no own Dockerfile entry — a backend code change must be deployed as
# `backend worker cloud-bridge` so `backend` does the single build and the
# others just get pulled + recreated.
declare -A SVC_IMAGE=(
    [frontend]="lenie-ai-frontend:latest"
    [app2]="lenie-ai-app2:latest"
    [backend]="lenie-ai-server:latest"
    [worker]="lenie-ai-server:latest"
    [cloud-bridge]="lenie-ai-server:latest"
    [document-worker]="lenie-ai-document-worker:latest"
    [db]="lenie-ai-db:latest"
    [ner-service]="lenie-ner-service:latest"
    [whatsapp-bridge]="lenie-whatsapp-bridge:latest"
    [lenie-mcp]="lenie-mcp:latest"
)
declare -A SVC_REGISTRY_IMAGE=(
    [frontend]="${REGISTRY}/lenie-ai-frontend:latest"
    [app2]="${REGISTRY}/lenie-ai-app2:latest"
    [backend]="${REGISTRY}/lenie-ai-server:latest"
    [worker]="${REGISTRY}/lenie-ai-server:latest"
    [cloud-bridge]="${REGISTRY}/lenie-ai-server:latest"
    [document-worker]="${REGISTRY}/lenie-ai-document-worker:latest"
    [db]="${REGISTRY}/lenie-ai-db:latest"
    [ner-service]="${REGISTRY}/lenie-ner-service:latest"
    [whatsapp-bridge]="${REGISTRY}/lenie-whatsapp-bridge:latest"
    [lenie-mcp]="${REGISTRY}/lenie-mcp:latest"
)
declare -A SVC_DOCKERFILE=(
    [frontend]="web_interface_react/Dockerfile"
    [app2]="web_interface_app2/Dockerfile"
    [backend]="backend/Dockerfile"
    [document-worker]="backend/Dockerfile"
    [db]="infra/docker/Postgresql/Dockerfile"
    [ner-service]="ner_service/Dockerfile"
    [whatsapp-bridge]="whatsapp_bridge/Dockerfile"
    [lenie-mcp]="lenie_mcp/Dockerfile"
)
declare -A SVC_COMPOSE_NAME=(
    [frontend]="lenie-ai-frontend"
    [app2]="lenie-ai-app2"
    [backend]="lenie-ai-server"
    [worker]="lenie-worker"
    [cloud-bridge]="lenie-cloud-bridge"
    [document-worker]="lenie-document-worker"
    [db]="lenie-ai-db"
    [minio]="lenie-minio"
    [ner-service]="lenie-ner-service"
    [whatsapp-bridge]="lenie-whatsapp-bridge"
    [lenie-mcp]="lenie-mcp"
    [obsidian-headless-sync]="obsidian-headless-sync"
)

ALL_SERVICES="db backend worker document-worker frontend app2"

# --- Colors ---
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m'

log()   { echo -e "${BLUE}[INFO]${NC} $*"; }
ok()    { echo -e "${GREEN}[OK]${NC} $*"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $*"; }
error() { echo -e "${RED}[ERROR]${NC} $*"; exit 1; }

# Dziennik oczekiwan agentow (agent-log.sh). Blad zapisu nigdy nie przerywa wdrozenia.
wait_log() { bash "${SCRIPT_DIR}/agent-log.sh" "$@" >/dev/null 2>&1 || true; }

# --- Functions ---
nas_ssh() {
    # BatchMode disables any interactive prompt (host key confirmation, password/
    # passphrase fallback) so a stale known_hosts entry or agent hiccup fails fast
    # with an SSH error instead of hanging silently until an external timeout
    # kills the whole multi-service deploy mid-way (e.g. after the migration
    # runner but before later services in the list get pulled/recreated).
    ssh -o ConnectTimeout=5 -o BatchMode=yes "${NAS_USER}@${NAS_HOST}" "$@"
}

nas_docker() {
    nas_ssh "${NAS_DOCKER} $*"
}

# --- Sekrety z Vaulta wstrzykiwane przy `compose up` --------------------------
# Kontener Go (whatsapp-bridge) nie czyta Vaulta, a sekretu nie trzymamy w .env na
# NAS-ie. Token (WHATSAPP_BRIDGE_TOKEN) pobieramy z Vaulta lokalnie i przekazujemy
# przez stdin ssh (nie trafia do argv ani na dysk NAS-a).
# VAULT_ADDR / VAULT_TOKEN / VAULT_ENV: ze srodowiska albo z ${PROJECT_ROOT}/.env.
vault_env_value() {
    local key=$1 v="${!1:-}" f common
    if [ -z "$v" ]; then
        # W worktree .env lezy w glownym checkoucie (katalog nadrzedny git-common-dir).
        common=$(git -C "${PROJECT_ROOT}" rev-parse --path-format=absolute --git-common-dir 2>/dev/null || true)
        for f in "${PROJECT_ROOT}/.env" "${common:+${common}/../.env}"; do
            [ -n "$f" ] && [ -f "$f" ] || continue
            v=$(grep -E "^${key}=" "$f" | tail -1 | cut -d= -f2- | tr -d "\r\"'" || true)
            [ -z "$v" ] || break
        done
    fi
    printf '%s' "$v"
}

fetch_whatsapp_bridge_token() {
    local addr tok env_name body
    addr=$(vault_env_value VAULT_ADDR); addr="${addr:-http://${NAS_HOST}:8210}"
    tok=$(vault_env_value VAULT_TOKEN)
    [ -n "$tok" ] || return 1
    env_name=$(vault_env_value VAULT_ENV); env_name="${env_name:-dev}"
    body=$(curl -s -m 8 -H "X-Vault-Token: ${tok}" "${addr%/}/v1/secret/data/lenie/${env_name}") || return 1
    printf '%s' "$body" | sed -n 's/.*"WHATSAPP_BRIDGE_TOKEN"[[:space:]]*:[[:space:]]*"\([^"]*\)".*/\1/p' | head -1
}

# compose up na NAS z WA_BRIDGE_TOKEN w srodowisku. Zawsze przez te funkcje: `up` bez
# zmiennej odtworzylby most z pustym tokenem (zmienia sie hash konfiguracji kontenera).
nas_compose_up() {
    local token
    token=$(fetch_whatsapp_bridge_token || true)
    if [ -z "$token" ]; then
        # Pusty token odtworzylby most i nie wystartowalby - przerwij, gdy `up` go dotyczy.
        if [ -z "$*" ] || [[ " $* " == *" lenie-whatsapp-bridge "* ]]; then
            error "Brak WHATSAPP_BRIDGE_TOKEN w Vault (sprawdz VAULT_ADDR/VAULT_TOKEN w srodowisku lub .env) - przerywam"
        fi
        warn "Brak WHATSAPP_BRIDGE_TOKEN w Vault - pomijam (up nie dotyczy mostu WhatsApp)"
    fi
    printf '%s\n' "$token" | nas_ssh \
        "IFS= read -r WA_BRIDGE_TOKEN; export WA_BRIDGE_TOKEN; ${NAS_DOCKER} compose -f ${NAS_COMPOSE_FILE} up -d $*"
}

check_nas_connection() {
    log "Sprawdzanie połączenia z NAS ($NAS_HOST)..."
    if ! nas_ssh "echo ok" &>/dev/null; then
        error "Nie można połączyć się z NAS ($NAS_HOST). Sprawdź klucz SSH."
    fi
    ok "Połączenie z NAS OK"
}

# --- Preflight: nie zaczynaj deployu na niezdrowym hoscie ---------------------
# Blokuje (chyba ze --skip-preflight) gdy: kernel oops/panic w dmesg (dockerd na
# takim jadrze potrafi zawisnac w polowie pulla), Docker nie odpowiada, brakuje
# danych stacku w ${NAS_DATA_ROOT}, macierz RAID zdegradowana, dysk >=95%, Vault
# zapieczetowany lub w petli restartow. Ostrzega (nie blokuje) przy resyncu RAID,
# swiezym starcie NAS-a (<10 min) i zepsutej sciezce kolektora w crontabie.
preflight_nas() {
    log "Preflight NAS (kernel, Docker, RAID, dane stacku, Vault)..."
    local out
    # sh -s: skrypt z heredoc'a (bez ucieczek), argumenty pozycyjne zamiast interpolacji.
    # Lokalny `timeout` - na QNAP go nie ma, a zawieszony dockerd zablokowalby ssh w nieskonczonosc.
    if ! out=$(timeout 60 ssh -o ConnectTimeout=5 -o BatchMode=yes "${NAS_USER}@${NAS_HOST}" \
        "sh -s -- '${NAS_DOCKER}' '${NAS_DATA_ROOT}'" <<'REMOTE'
D=$1; R=$2
echo "UPTIME_S=$(cut -d. -f1 /proc/uptime)"
echo "OOPS=$(dmesg 2>/dev/null | grep -v ' traps: ' | grep -ciE '\bOops:|\bBUG: |unable to handle (kernel|page)|general protection fault|Call Trace|kernel panic|hung task|blocked for more than')"
for f in lenie-compose/compose.nas.yaml lenie-env/.env vault/config/vault.hcl; do
    [ -f "$R/$f" ] || echo "MISSING=$f"
done
"$D" info >/dev/null 2>&1 && echo "DOCKER=ok" || echo "DOCKER=fail"
echo "DISK_PCT=$(df -P "$R" 2>/dev/null | awk 'NR==2{gsub("%","",$5);print $5}')"
echo "MD_BAD=$(awk '/^md[0-9]+ :/{n=$1} match($0,/\[[0-9]+\/[0-9]+\]/){split(substr($0,RSTART+1,RLENGTH-2),a,"/"); if(n!="md9" && a[2]+0<a[1]+0) printf "%s ", n}' /proc/mdstat 2>/dev/null)"
echo "MD_SYNC=$(grep -ciE 'recovery|resync|reshape' /proc/mdstat 2>/dev/null)"
echo "VAULT_RESTARTING=$("$D" ps -q --filter name=lenie-vault --filter status=restarting 2>/dev/null | wc -l)"
p=$(grep -h collect-host-health /etc/config/crontab 2>/dev/null | grep -oE '/share/[^ ]*collect-host-health\.sh' | head -1)
[ -n "$p" ] && [ ! -f "$p" ] && echo "CRON_BROKEN=$p"
exit 0
REMOTE
    ); then
        wait_log blocked --reason=preflight --detail="ssh/Docker nie odpowiada"
        error "Preflight: nie udalo sie zebrac danych z NAS (ssh/Docker nie odpowiada w 60 s). Uruchom: infra/docker/nas-health.sh"
    fi

    local blockers=() warns=() k v
    declare -A P=()
    while IFS='=' read -r k v; do [ -n "$k" ] && P[$k]="$v"; done <<<"$out"
    local missing; missing=$( (grep '^MISSING=' <<<"$out" || true) | cut -d= -f2 | tr '\n' ' ')

    [ "${P[DOCKER]:-fail}" = "ok" ] || blockers+=("Docker na NAS nie odpowiada ('docker info' zawodzi)")
    [ "${P[OOPS]:-0}" -eq 0 ] 2>/dev/null || blockers+=("dmesg zawiera ${P[OOPS]} wpisow kernel oops/panic/hung task - Docker moze zawisnac w polowie pulla (dmesg | grep -iE 'Oops:|BUG:')")
    [ -z "$missing" ] || blockers+=("brak w ${NAS_DATA_ROOT}: ${missing}(udzial niezamontowany lub pusty katalog zalozony przez Docker)")
    local md_bad="${P[MD_BAD]:-}"
    [ -z "${md_bad// /}" ] || blockers+=("RAID zdegradowany: ${md_bad}")
    [ "${P[DISK_PCT]:-0}" -lt 95 ] 2>/dev/null || blockers+=("dysk ${NAS_DATA_ROOT} zajety w ${P[DISK_PCT]}%")
    [ "${P[VAULT_RESTARTING]:-0}" -eq 0 ] 2>/dev/null || blockers+=("lenie-vault w petli restartow (brak konfiguracji / zapieczetowany?)")
    if ! curl -s -m 8 "http://${NAS_HOST}:8210/v1/sys/health" 2>/dev/null | grep -q '"sealed":false'; then
        blockers+=("Vault (:8210) nie odpowiada albo jest zapieczetowany - backend nie wczyta sekretow")
    fi

    [ "${P[MD_SYNC]:-0}" -eq 0 ] 2>/dev/null || warns+=("RAID w trakcie resyncu/odbudowy - I/O dyskow obciazone, pulle beda wolniejsze (make nas-health pokazuje postep)")
    [ "${P[UPTIME_S]:-99999}" -ge 600 ] 2>/dev/null || warns+=("NAS wystartowal <10 min temu - uslugi jeszcze sie stabilizuja")
    [ -z "${P[CRON_BROKEN]:-}" ] || warns+=("crontab NAS wskazuje nieistniejacy plik kolektora: ${P[CRON_BROKEN]} (zmien na ${NAS_DATA_ROOT}/lenie-host-health/...)")

    local w b
    for w in "${warns[@]:-}"; do [ -n "$w" ] && warn "Preflight: $w"; done
    if [ "${#blockers[@]}" -gt 0 ]; then
        for b in "${blockers[@]}"; do echo -e "${RED}[PREFLIGHT]${NC} $b"; done
        if [ "$SKIP_PREFLIGHT" = "true" ]; then
            warn "Preflight zawiodl, ale --skip-preflight - kontynuuje na wlasne ryzyko"
        else
            wait_log blocked --reason=preflight --detail="${blockers[*]}"
            error "Preflight NAS zawiodl (${#blockers[@]}). Napraw (docs/deployment/nas/nas-incident-runbook.md) albo uzyj --skip-preflight."
        fi
    else
        ok "Preflight NAS OK"
    fi
}

# --- Blokada rownoleglych deployow -------------------------------------------
LOCK_HELD="false"

acquire_lock() {
    local info cur holder_host holder_pid holder_ts holder_user age reason=""
    info="$(hostname)|$$|$(date +%s)|${USER:-${USERNAME:-unknown}}"
    if nas_ssh "mkdir '${DEPLOY_LOCK_DIR}' 2>/dev/null && echo '${info}' > '${DEPLOY_LOCK_DIR}/owner'"; then
        LOCK_HELD="true"; wait_log acquired; ok "Blokada deployu przejeta"; return
    fi
    cur=$(nas_ssh "cat '${DEPLOY_LOCK_DIR}/owner' 2>/dev/null" || true)
    if [ -z "$cur" ]; then
        error "Nie mozna utworzyc blokady ${DEPLOY_LOCK_DIR} (brak katalogu lenie-compose na NAS?)"
    fi
    IFS='|' read -r holder_host holder_pid holder_ts holder_user <<<"$cur"
    age=$(( $(date +%s) - ${holder_ts:-0} ))
    if [ "$FORCE_UNLOCK" = "true" ]; then
        reason="--force-unlock"
    elif [ "$holder_host" = "$(hostname)" ] && ! kill -0 "$holder_pid" 2>/dev/null; then
        reason="proces ${holder_pid} na tej maszynie juz nie istnieje (przerwany deploy)"
    elif [ "$age" -gt "$LOCK_MAX_AGE_S" ]; then
        reason="blokada starsza niz ${LOCK_MAX_AGE_S}s"
    fi
    if [ -z "$reason" ]; then
        echo "Trwajace wdrozenia wedlug rejestru agentow:"
        agent_scan busy
        if [ "$AGENT_HITS" -eq 0 ]; then echo "  (brak wpisu w rejestrze - wdrozenie uruchomione starszym skryptem albo recznie)"; fi
        wait_log blocked --reason=deploy_lock --detail="trzyma ${holder_user:-?}@${holder_host:-?} od ${age}s"
        error "Inny deploy trwa: ${holder_user:-?}@${holder_host:-?} (pid ${holder_pid:-?}, od ${age}s). Poczekaj albo, jesli to pozostalosc, uzyj --force-unlock."
    fi
    warn "Przejmuje nieaktualna blokade (${holder_user:-?}@${holder_host:-?}): ${reason}"
    nas_ssh "rm -rf '${DEPLOY_LOCK_DIR}'"
    nas_ssh "mkdir '${DEPLOY_LOCK_DIR}' && echo '${info}' > '${DEPLOY_LOCK_DIR}/owner'" \
        || error "Blokada przejeta w miedzyczasie przez inny deploy - ponow probe"
    LOCK_HELD="true"; wait_log acquired; ok "Blokada deployu przejeta"
}

# Trwa zrzut szablonu slotow (infra/docker/nas/refresh-slot-template.sh)? Blokada starsza niz 60 min jest martwa.
wait_for_template() {
    local lock="${NAS_COMPOSE_DIR}/.nas-template.lock" i
    for i in $(seq 1 90); do
        nas_ssh "test -d '${lock}' && test -z \"\$(find '${lock}' -maxdepth 0 -mmin +60)\"" || return 0
        if [ "$i" -eq 1 ]; then log "Czekam na koniec zrzutu szablonu slotow..."; fi
        sleep "${LENIE_TEMPLATE_WAIT_DELAY:-10}"
    done
    error "Zrzut szablonu slotow trwa zbyt dlugo (${lock})"
}

release_lock() {
    if [ "$LOCK_HELD" = "true" ]; then
        LOCK_HELD="false"
        # Deploy przerwany bledem/Ctrl+C: wpis nie moze zostac "deploying".
        if [ "$AGENT_STATE" = "deploying" ]; then
            agent_write_entry failed >/dev/null 2>&1 || true
            wait_log deploy_end --reason=nieudane
        fi
        nas_ssh "rm -rf '${DEPLOY_LOCK_DIR}'" >/dev/null 2>&1 || warn "Nie udalo sie zdjac blokady ${DEPLOY_LOCK_DIR} (usun recznie albo --force-unlock)"
    fi
}

# --- Powiadomienie push (Google Workflows -> Pushover) ------------------------
# Wlaczane przez LENIE_NOTIFY_WORKFLOW=notify. Zasoby: infra/gcloud/notify/.
# Blad wysylki nigdy nie zmienia wyniku wdrozenia.
json_escape() {
    local s
    s=$(printf '%s' "$1" | tr '\n\r\t' '   ')
    s=${s//\\/\\\\}
    printf '%s' "${s//\"/\\\"}"
}

notify_result() {
    local rc="$1" title message priority=0
    [ -n "${LENIE_NOTIFY_WORKFLOW:-}" ] || return 0
    title="Lenie: wdrozenie gotowe"
    if [ "$rc" -ne 0 ]; then title="Lenie: wdrozenie NIEUDANE"; priority=1; fi
    message="Serwisy:$(printf ' %s' $SERVICES). Powod: ${AGENT_REASON:-brak}"
    GC_TIMEOUT=30 gc workflows execute "$LENIE_NOTIFY_WORKFLOW" \
        --location "${LENIE_GCP_REGION:-europe-west1}" ${LENIE_GCP_PROJECT:+--project "$LENIE_GCP_PROJECT"} \
        --data "{\"title\":\"$(json_escape "$title")\",\"message\":\"$(json_escape "$message")\",\"priority\":${priority}}" \
        >/dev/null 2>&1 || warn "Nie udalo sie wyslac powiadomienia (workflow ${LENIE_NOTIFY_WORKFLOW})"
}

# gcloud nie moze o nic pytac: przy wygaslym logowaniu pytalby o haslo w niewidocznym miejscu
# (stderr bywa wyciszony) i skrypt wisialby bez komunikatu. Zmienna dziala jak --quiet; brak
# wejscia i limit czasu to zabezpieczenie na wypadek zawieszenia z innego powodu.
export CLOUDSDK_CORE_DISABLE_PROMPTS=1
gc() {
    local limit="${GC_TIMEOUT:-60}"
    timeout "$limit" gcloud "$@" </dev/null
}

require_gcloud_auth() {
    log "Cloud: sprawdzanie logowania gcloud..."
    gc auth print-access-token >/dev/null 2>&1 \
        || error "gcloud nie jest zalogowany (lub nie odpowiada). Uruchom 'gcloud auth login' i ponow wdrozenie, albo uzyj --local-build."
}

# --- Obrazy z GHCR (--from-ghcr) ----------------------------------------------
# Obraz buduje workflow images.yml; NAS pobiera go i wypycha do wlasnego rejestru,
# wiec compose, migracje i rejestr agentow dzialaja jak przy buildzie lokalnym.
GHCR_OWNER="ziutus"
# Zrodla kazdego obrazu (jak wzorce w .github/workflows/images.yml); wspolne pliki
# przebudowuja wszystkie. worker i cloud-bridge korzystaja z obrazu backendu.
declare -A GHCR_PATHS=(
    [backend]="backend shared_python"
    [document-worker]="backend shared_python"
    [frontend]="web_interface_react shared"
    [ner-service]="ner_service"
    [lenie-mcp]="lenie_mcp"
    [whatsapp-bridge]="whatsapp_bridge"
)
declare -A GHCR_TAG=()

has_ghcr_image() { [ -n "${GHCR_PATHS[$1]:-}" ]; }

# Czy ktorakolwiek z wdrazanych uslug wymaga lokalnego Dockera.
needs_local_build() {
    local svc
    for svc in $SERVICES; do
        [ -n "${SVC_DOCKERFILE[$svc]:-}" ] || continue
        if [ "$FROM_GHCR" != "true" ] || ! has_ghcr_image "$svc"; then return 0; fi
    done
    return 1
}

ghcr_image_ref() {
    local name="${SVC_IMAGE[$1]%:*}"
    echo "ghcr.io/${GHCR_OWNER}/${name}:$2"
}

ghcr_image_exists() {
    local repo="${GHCR_OWNER}/${SVC_IMAGE[$1]%:*}" token
    token=$(curl -s -m 15 "https://ghcr.io/token?scope=repository:${repo}:pull" | sed -n 's/.*"token":"\([^"]*\)".*/\1/p')
    curl -sf -m 15 -o /dev/null -H "Authorization: Bearer ${token}" \
        -H "Accept: application/vnd.oci.image.index.v1+json, application/vnd.oci.image.manifest.v1+json, application/vnd.docker.distribution.manifest.v2+json" \
        "https://ghcr.io/v2/${repo}/manifests/$2"
}

# --- Zapas: Cloud Build + Artifact Registry (--cloud-build) -------------------
# Uzywany, gdy GHCR nie odpowiada. Zasoby: infra/gcloud/images/.
GCP_REGION="${LENIE_GCP_REGION:-europe-west1}"
GCP_PROJECT="${LENIE_GCP_PROJECT:-}"
AR_HOST="${GCP_REGION}-docker.pkg.dev"

# GHCR zdrowe odpowiada 401 bez tokenu; brak odpowiedzi lub 5xx to awaria.
ghcr_is_down() {
    local code
    code=$(curl -s -m 15 -o /dev/null -w '%{http_code}' https://ghcr.io/v2/) || true
    [[ "$code" == 000 || "$code" == 5* ]]
}

cloud_image_ref() {
    echo "${AR_HOST}/${GCP_PROJECT}/lenie-images/${SVC_IMAGE[$1]%:*}:${GHCR_TAG[$1]}"
}

# Buduje brakujace obrazy z `git archive HEAD` (tylko zacommitowane pliki).
cloud_build_images() {
    local svc paths dirty head tmp ref extra
    local wanted=""
    for svc in $SERVICES; do if has_ghcr_image "$svc"; then wanted=1; fi; done
    [ -n "$wanted" ] || return 0
    command -v gcloud >/dev/null || error "Brak gcloud. Uzyj --local-build."
    require_gcloud_auth
    [ -n "$GCP_PROJECT" ] || GCP_PROJECT=$(gc config get-value project 2>/dev/null | tr -d '\r')
    [ -n "$GCP_PROJECT" ] || error "Ustaw LENIE_GCP_PROJECT albo 'gcloud config set project'."
    head=$(git -C "$PROJECT_ROOT" rev-parse HEAD)
    tmp=$(mktemp -d)
    git -C "$PROJECT_ROOT" archive --format=tar.gz -o "${tmp}/source.tar.gz" HEAD
    for svc in $SERVICES; do
        has_ghcr_image "$svc" || continue
        read -ra paths <<<"${GHCR_PATHS[$svc]} .dockerignore"
        dirty=$(git -C "$PROJECT_ROOT" status --porcelain -- "${paths[@]}")
        [ -z "$dirty" ] || error "Niezacommitowane zmiany w zrodlach ${svc} nie trafilyby na NAS. Zacommituj albo uzyj --local-build."
        GHCR_TAG[$svc]="$head"
        ref=$(cloud_image_ref "$svc")
        log "Cloud: sprawdzanie obrazu ${svc} ${head:0:8} w Artifact Registry..."
        if gc artifacts docker images describe "$ref" --project "$GCP_PROJECT" >/dev/null 2>&1; then
            ok "Obraz w Artifact Registry: ${svc} ${head:0:8}"; continue
        fi
        extra="--extra docker"
        [ "$svc" != "document-worker" ] || extra="--extra docker --extra markdown"
        log "Cloud Build: ${svc} ${head:0:8}..."
        GC_TIMEOUT=1800 gc builds submit "${tmp}/source.tar.gz" \
            --project "$GCP_PROJECT" --region "$GCP_REGION" \
            --config "${PROJECT_ROOT}/infra/docker/cloudbuild.yaml" \
            --service-account "projects/${GCP_PROJECT}/serviceAccounts/images-build@${GCP_PROJECT}.iam.gserviceaccount.com" \
            --gcs-source-staging-dir "gs://${GCP_PROJECT}-images-source/source" \
            --substitutions "_IMAGE=${ref},_DOCKERFILE=${SVC_DOCKERFILE[$svc]},_UV_EXTRA_ARGS=${extra}" \
            || error "Cloud Build nieudany dla ${svc}. Ostatnia opcja: --local-build."
    done
    rm -rf "$tmp"
}

# NAS loguje sie krotkotrwalym tokenem tego komputera; nic nie zostaje na NAS.
pull_from_cloud() {
    local svc="$1" ref target
    ref=$(cloud_image_ref "$svc")
    target="${SVC_REGISTRY_IMAGE[$svc]}"
    log "NAS: pobieranie ${ref} i publikacja jako ${target}..."
    gc auth print-access-token | tr -d '\r' | nas_ssh "c=\$(mktemp -d) && trap 'rm -rf \$c' EXIT && ${NAS_DOCKER} --config \$c login -u oauth2accesstoken --password-stdin https://${AR_HOST} >/dev/null && ${NAS_DOCKER} --config \$c pull -q ${ref} && ${NAS_DOCKER} tag ${ref} ${target} && ${NAS_DOCKER} push -q ${target} && ${NAS_DOCKER} rmi ${ref} >/dev/null"
    ok "Obraz ${target} w registry (z Artifact Registry)"
}

# Ustala GHCR_TAG[usluga] (SHA commita) i sprawdza, ze obrazy istnieja.
# Wolane przed polaczeniem z NAS, zeby brak obrazu nie zajmowal blokady.
resolve_ghcr_tag() {
    local svc sha paths dirty head missing=""
    head=$(git -C "$PROJECT_ROOT" rev-parse HEAD)
    for svc in $SERVICES; do
        has_ghcr_image "$svc" || continue
        read -ra paths <<<"${GHCR_PATHS[$svc]} .dockerignore"
        dirty=$(git -C "$PROJECT_ROOT" status --porcelain -- "${paths[@]}")
        [ -z "$dirty" ] || error "Niezacommitowane zmiany w zrodlach ${svc} nie trafilyby na NAS. Zacommituj i wypchnij albo uzyj --local-build."
        # HEAD (build PR) albo ostatni commit ruszajacy zrodla tego obrazu.
        for sha in "$head" $(git -C "$PROJECT_ROOT" log -1 --format=%H -- "${paths[@]}" .github/workflows/images.yml); do
            if ghcr_image_exists "$svc" "$sha"; then
                GHCR_TAG[$svc]="$sha"; ok "Obraz w GHCR: ${svc} ${sha:0:8}"; break
            fi
        done
        [ -n "${GHCR_TAG[$svc]:-}" ] || missing="${missing} ${svc}"
    done
    [ -z "$missing" ] || error "Brak obrazow w GHCR dla:${missing}. Wypchnij branch z otwartym PR i poczekaj na workflow Images (gh pr checks). Gdy GitHub Actions nie dziala: --cloud-build (ostatnia opcja: --local-build)."
}

pull_from_ghcr() {
    local svc="$1" ref target
    ref=$(ghcr_image_ref "$svc" "${GHCR_TAG[$svc]}")
    target="${SVC_REGISTRY_IMAGE[$svc]}"
    log "NAS: pobieranie ${ref} i publikacja jako ${target}..."
    # Osobno: czas pobrania przez internet i czas zapisu do registry na NAS.
    step pull_image "$svc" nas_ssh "${NAS_DOCKER} pull -q ${ref}" \
        && step registry_push "$svc" nas_ssh "${NAS_DOCKER} tag ${ref} ${target} && ${NAS_DOCKER} push -q ${target} && ${NAS_DOCKER} rmi ${ref} >/dev/null" \
        || return 1
    ok "Obraz ${target} w registry (z GHCR)"
}

check_docker_local() {
    log "Sprawdzanie lokalnego Docker..."
    if ! docker info &>/dev/null; then
        error "Docker Desktop nie jest uruchomiony."
    fi
    ok "Docker lokalny OK"
}

check_registry() {
    log "Sprawdzanie registry (${REGISTRY})..."
    if ! curl -s --connect-timeout 5 "http://${REGISTRY}/v2/" &>/dev/null; then
        error "Registry niedostępne na ${REGISTRY}. Uruchom registry na NAS (patrz docs/CICD/NAS_Deployment.md)."
    fi
    ok "Registry ${REGISTRY} OK"
}

build_image() {
    local svc="$1"
    local image="${SVC_IMAGE[$svc]}"
    local dockerfile="${SVC_DOCKERFILE[$svc]}"

    log "Budowanie obrazu: ${image} (${dockerfile})..."
    cd "$PROJECT_ROOT"
    # Plain progress remains readable in non-interactive Codex/CI logs and
    # makes long dependency/export steps visible instead of buffering them.
    if [ "$svc" = "document-worker" ]; then
        docker build --progress=plain --build-arg 'UV_EXTRA_ARGS=--extra docker --extra markdown' -t "$image" -f "$dockerfile" .
    else
        docker build --progress=plain -t "$image" -f "$dockerfile" .
    fi
    ok "Obraz ${image} zbudowany"
}

# Direct `docker push` to the NAS registry is the primary, documented method
# (docs/CICD/NAS_Deployment.md) — requires the registry configured as an
# insecure-registry in Docker Desktop's daemon.json:
#   "insecure-registries": ["192.168.200.7:5005"]
# Falls back to save -> scp -> load-on-NAS -> local-push (avoids a cross-network
# push entirely) if the direct push fails. Covers two known intermittent Docker
# Desktop bugs: "server gave HTTP response to HTTPS client" (insecure-registries
# config lost, e.g. after a Docker Desktop update) and "file integrity checksum
# failed for etc/apk/..." on Alpine-based images (storage layer corruption, see
# docs/CICD/NAS_Deployment.md's troubleshooting section for the manual fix).
# NOTE (2026-07-27): this fallback itself broke when local Docker Desktop was on
# 29.6.1 vs the NAS's 27.1.2 - newer `docker save` emits an OCI blobs/ layout the
# older `docker load` can't read ("invalid tar header" / "invalid diffID"). If
# direct push ever fails again, check Docker Desktop's version drift from the
# NAS before assuming this fallback will save you.
push_image() {
    local svc="$1"
    local image="${SVC_IMAGE[$svc]}"
    local registry_image="${SVC_REGISTRY_IMAGE[$svc]}"

    log "Push obrazu ${registry_image}..."
    docker tag "$image" "$registry_image"
    if docker push "$registry_image"; then
        ok "Obraz ${registry_image} w registry"
        return
    fi

    warn "Bezpośredni push nie powiódł się dla ${svc} — fallback save/scp/load-na-NAS"
    local archive_name="lenie-deploy-${svc}-$(date +%s)-$$.tar"
    local local_archive="$(mktemp -p /tmp "${archive_name}.XXXXXX")"
    local remote_archive="${NAS_COMPOSE_DIR}/${archive_name}"
    trap 'rm -f "$local_archive"' RETURN

    log "Eksport obrazu ${image} do archiwum..."
    docker save -o "$local_archive" "$image"
    log "Transfer obrazu ${svc} na NAS..."
    scp "$local_archive" "${NAS_USER}@${NAS_HOST}:${remote_archive}"
    log "Ładowanie i publikacja obrazu ${registry_image} na NAS..."
    nas_ssh "${NAS_DOCKER} load -i ${remote_archive} && ${NAS_DOCKER} tag ${image} ${registry_image} && ${NAS_DOCKER} push ${registry_image} && rm -f ${remote_archive}"
    rm -f "$local_archive"
    trap - RETURN
    ok "Obraz ${registry_image} w registry (fallback)"
}

deploy_on_nas() {
    local services_to_pull="$1"

    log "Pulling i restartowanie na NAS..."

    if [ -n "$services_to_pull" ]; then
        # One pull call for every requested service instead of one SSH round-trip
        # per service — fewer round-trips means less total wall-clock time, which
        # matters because a slow/hanging step earlier in a multi-service deploy
        # (build, push, migration) can eat into an external caller's timeout and
        # leave later services never pulled/recreated.
        local compose_names=""
        for svc in $services_to_pull; do
            compose_names="${compose_names} ${SVC_COMPOSE_NAME[$svc]}"
        done
        log "Pull:${compose_names}..."
        nas_docker "compose -f ${NAS_COMPOSE_FILE} pull${compose_names}"
        nas_compose_up "${compose_names}"
    else
        # Pull and deploy everything
        nas_docker "compose -f ${NAS_COMPOSE_FILE} pull"
        nas_compose_up
    fi

    ok "Deploy na NAS zakończony"
}

sync_compose() {
    log "Kopiowanie compose.nas.yaml na NAS..."
    nas_ssh "mkdir -p ${NAS_COMPOSE_DIR}"
    scp "$LOCAL_COMPOSE_FILE" "${NAS_USER}@${NAS_HOST}:${NAS_COMPOSE_FILE}"
    ok "compose.nas.yaml skopiowany do ${NAS_COMPOSE_FILE}"
}

sync_site_rules() {
    log "Kopiowanie site_rules.json na NAS..."
    nas_ssh "mkdir -p ${NAS_CONFIG_DIR}"
    scp "$LOCAL_SITE_RULES_FILE" "${NAS_USER}@${NAS_HOST}:${NAS_CONFIG_DIR}/site_rules.json"
    ok "site_rules.json skopiowany do ${NAS_CONFIG_DIR}"
}

deploy_service() {
    local svc="$1"
    local skip_build="$2"

    echo ""
    echo -e "${BLUE}========================================${NC}"
    echo -e "${BLUE}  Deploying: ${svc}${NC}"
    echo -e "${BLUE}========================================${NC}"

    # No Dockerfile entry means either an official image (minio) or a service
    # that reuses another's build (worker/cloud-bridge share lenie-ai-server,
    # built via `backend`) — nothing to build here, just pull + recreate later.
    if [ -z "${SVC_DOCKERFILE[$svc]:-}" ]; then
        if [ -n "${SVC_IMAGE[$svc]:-}" ]; then
            log "Serwis ${svc} współdzieli obraz ${SVC_IMAGE[$svc]} — buduj go przez 'backend'"
        else
            log "Serwis ${svc} używa oficjalnego obrazu — pomijanie build/push"
        fi
        ok "Deploy ${svc} — rekreacja przy 'compose up' na NAS"
        return
    fi

    if [ "$FROM_GHCR" = "true" ] && has_ghcr_image "$svc"; then
        if [ "$CLOUD_BUILD" = "true" ]; then step pull_cloud "$svc" pull_from_cloud "$svc"; else pull_from_ghcr "$svc"; fi
        return
    fi

    if [ "$skip_build" = "false" ]; then
        step build_local "$svc" build_image "$svc"
    else
        warn "Pomijanie buildu (--skip-build)"
    fi

    step push_local "$svc" push_image "$svc"
    ok "Deploy ${svc} — obraz w registry"
}

show_status() {
    echo ""
    log "Stan kontenerów na NAS:"
    nas_docker "compose -f ${NAS_COMPOSE_FILE} ps" 2>/dev/null || \
        nas_docker "ps --filter name=lenie --format 'table {{.Names}}\t{{.Status}}\t{{.Ports}}'"
}

usage() {
    echo "Usage: $0 [OPTIONS] [service ...]"
    echo ""
echo "Services: frontend, app2, backend, worker, cloud-bridge, document-worker, db, minio, ner-service, whatsapp-bridge, lenie-mcp, obsidian-headless-sync, all (default: core services)"
    echo "  Note: 'all' deploys core services only (db, backend, frontend, app2)."
    echo "  minio, ner-service, whatsapp-bridge, lenie-mcp and obsidian-headless-sync must be deployed explicitly."
    echo ""
    echo "Options:"
    echo "  --skip-build      Skip Docker build, push existing local image"
    echo "  --from-ghcr       Default: backend (worker, cloud-bridge), document-worker, frontend, ner-service,"
    echo "                    lenie-mcp, whatsapp-bridge use images built by GitHub Actions; db, app2 build locally"
    echo "  --cloud-build     Fallback: build with Google Cloud Build (automatic when ghcr.io is down)"
    echo "  --local-build     Last resort: build everything with local Docker"
    echo "  --compose-only    Only run compose up on NAS (no build/push)"
    echo "  --sync-compose    Copy compose.nas.yaml to NAS before deploying"
    echo "  --preflight-only  Only run the NAS health preflight (kernel oops, Docker, RAID, data, Vault), then exit"
    echo "  --skip-preflight  Continue even if the preflight reports blockers (at your own risk)"
    echo "  --force-unlock    Take over the deploy lock even if it looks active"
    echo "  --reason \"text\"   Why this deploy happens; stored in the NAS agent registry and shown to other agents"
    echo "  --ack-overwrite   Deploy even though another agent's deployed-but-untested change touches the same service"
    echo "                    (only with the user's consent)"
    echo "  --list-deploys    Print the NAS agent registry (who deployed what, why, awaiting test) and exit"
    echo "  --mark-done[=NAME]  Mark this branch's (or NAME's) registry entry as tested by the user, then exit"
    echo "  --slot N|auto     Deploy this branch's backend and frontend to a test slot next to production"
    echo "                    (N 1-4, ports 310N/510N, production database; docs/deployment/nas/test-slots.md)"
    echo "  --release         With --slot: stop the slot and free it"
    echo "  --own-db          With --slot: give the slot its own copy of the database (automatic for migrations)"
    echo "  --refresh-db      With --slot: drop that copy and take it again from the template"
    echo "  --worker TYPES    With --slot: also run a worker for these job types (own database); none removes it"
    echo "  --no-implied      Deploy exactly the named services. By default 'backend' also recreates"
    echo "                    worker and cloud-bridge, which run the same image (lenie-ai-server)"
    echo "  (a live log is always written to \$TMPDIR/lenie-nas-deploy-<time>.log; only one deploy runs at a time)"
    echo "  --help, -h        Show this help"
    echo ""
    echo "Examples:"
    echo "  $0                           # Build, push & deploy core services"
    echo "  $0 frontend                  # Build, push & deploy frontend only"
    echo "  $0 minio                     # Deploy MinIO (official image, no build)"
    echo "  $0 obsidian-headless-sync    # Deploy obsidian-headless-sync (official image, no build)"
    echo "  $0 backend                   # Build backend image; also recreates worker + cloud-bridge"
    echo "  $0 --no-implied backend      # Backend only (worker/cloud-bridge stay on the old image)"
    echo "  $0 --skip-build backend      # Push existing image & deploy"
    echo "  $0 --compose-only            # Just compose up on NAS"
    echo "  $0 --sync-compose            # Sync compose file and deploy all"
    echo "  $0 --sync-compose frontend   # Sync compose file and deploy frontend"
    exit 0
}

# --- Main ---
SKIP_BUILD="false"
FROM_GHCR="true"      # domyslnie; --local-build wraca do lokalnego buildu
CLOUD_BUILD="false"
COMPOSE_ONLY="false"
SYNC_COMPOSE="false"
SKIP_PREFLIGHT="false"
PREFLIGHT_ONLY="false"
FORCE_UNLOCK="false"
NO_IMPLIED="false"
ACK_OVERWRITE="false"
LIST_DEPLOYS="false"
MARK_DONE="false"
MARK_DONE_NAME=""
SERVICES=""
SLOT=""
RELEASE="false"
OWN_DB="false"
REFRESH_DB="false"
WORKER=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --skip-build)    SKIP_BUILD="true"; shift ;;
        --from-ghcr)     FROM_GHCR="true"; shift ;;
        --local-build)   FROM_GHCR="false"; shift ;;
        --cloud-build)   CLOUD_BUILD="true"; shift ;;
        --compose-only)  COMPOSE_ONLY="true"; shift ;;
        --sync-compose)  SYNC_COMPOSE="true"; shift ;;
        --skip-preflight) SKIP_PREFLIGHT="true"; shift ;;
        --preflight-only) PREFLIGHT_ONLY="true"; shift ;;
        --force-unlock)  FORCE_UNLOCK="true"; shift ;;
        --no-implied)    NO_IMPLIED="true"; shift ;;
        --reason)        if [ $# -lt 2 ]; then error "--reason wymaga tekstu"; fi; AGENT_REASON="$2"; shift 2 ;;
        --reason=*)      AGENT_REASON="${1#--reason=}"; shift ;;
        --ack-overwrite) ACK_OVERWRITE="true"; shift ;;
        --list-deploys)  LIST_DEPLOYS="true"; shift ;;
        --slot)          if [ $# -lt 2 ]; then error "--slot wymaga numeru 1-4 albo auto"; fi; SLOT="$2"; shift 2 ;;
        --slot=*)        SLOT="${1#--slot=}"; shift ;;
        --release)       RELEASE="true"; shift ;;
        --own-db)        OWN_DB="true"; shift ;;
        --refresh-db)    OWN_DB="true"; REFRESH_DB="true"; shift ;;
        --worker)        if [ $# -lt 2 ]; then error "--worker wymaga typow zadan albo none"; fi; WORKER="$2"; shift 2 ;;
        --worker=*)      WORKER="${1#--worker=}"; shift ;;
        --mark-done)     MARK_DONE="true"; shift ;;
        --mark-done=*)   MARK_DONE="true"; MARK_DONE_NAME="${1#--mark-done=}"; shift ;;
        --help|-h)       usage ;;
        all)             SERVICES="$ALL_SERVICES"; shift ;;
        frontend|app2|backend|worker|cloud-bridge|document-worker|db|minio|ner-service|whatsapp-bridge|lenie-mcp|obsidian-headless-sync) SERVICES="$SERVICES $1"; shift ;;
        *) error "Nieznany argument: $1. Użyj --help." ;;
    esac
done

if [ "$LIST_DEPLOYS" = "true" ]; then
    echo "Rejestr wdrozen agentow (${AGENTS_DIR}):"
    agent_scan list
    if [ "$AGENT_HITS" -eq 0 ]; then echo "  (pusty)"; fi
    slot_list
    exit 0
fi
if [ "$MARK_DONE" = "true" ]; then
    agent_init
    agent_mark_done "${MARK_DONE_NAME:-$AGENT_ENTRY_NAME}"
    exit 0
fi

if [ -n "$SLOT" ]; then
    slot_main
    exit 0
fi
if [ "$RELEASE" = "true" ]; then error "--release wymaga --slot N|auto"; fi
if [ "$OWN_DB" = "true" ]; then error "--own-db i --refresh-db wymagaja --slot N|auto"; fi
if [ -n "$WORKER" ]; then error "--worker wymaga --slot N|auto (worker produkcyjny to usluga 'worker')"; fi

# Default: all services
if [ -z "$SERVICES" ]; then
    SERVICES="$ALL_SERVICES"
fi

# backend, worker and cloud-bridge (and lenie-migrate) run ONE image, lenie-ai-server:latest.
# Deploying `backend` alone rebuilds and pushes that image but leaves the worker and the bridge
# on the old container — stale code that keeps running unnoticed (happened on 2026-09-26: a
# migration and new column logic went live while lenie-worker kept the previous release). So a
# `backend` deploy implies the other two; they only pull + recreate, no second build.
# `--no-implied` deploys exactly what was named.
IMPLIED_SERVICES=""
if [ "$NO_IMPLIED" != "true" ] && [[ " $SERVICES " == *" backend "* ]]; then
    for implied in worker cloud-bridge; do
        if [[ " $SERVICES " != *" $implied "* ]]; then
            SERVICES="$SERVICES $implied"
            IMPLIED_SERVICES="$IMPLIED_SERVICES $implied"
        fi
    done
fi

# --skip-build i --compose-only dzialaja na lokalnych obrazach, wiec wylaczaja GHCR.
if [ "$SKIP_BUILD" = "true" ] || [ "$COMPOSE_ONLY" = "true" ]; then
    FROM_GHCR="false"
fi

# Log na zywo do pliku (i na ekran) - zawsze, bez potrzeby `| tee` po stronie
# wywolujacego. Unika slepoty `| tail` (brak podgladu do konca skryptu).
if [ -z "${LENIE_DEPLOY_LOGGED:-}" ] && [ "$PREFLIGHT_ONLY" != "true" ]; then
    DEPLOY_LOG="${LENIE_DEPLOY_LOG:-${TMPDIR:-/tmp}/lenie-nas-deploy-$(date +%Y%m%d-%H%M%S).log}"
    export LENIE_DEPLOY_LOGGED=1
    exec > >(tee -a "$DEPLOY_LOG") 2>&1
    echo "Log wdrozenia: ${DEPLOY_LOG}"
fi

echo -e "${GREEN}============================================${NC}"
echo -e "${GREEN}  Lenie NAS Deploy (Registry)${NC}"
echo -e "${GREEN}  NAS: ${NAS_HOST}${NC}"
echo -e "${GREEN}  Registry: ${REGISTRY}${NC}"
echo -e "${GREEN}  Services: ${SERVICES}${NC}"
if [ -n "$IMPLIED_SERVICES" ]; then
    echo -e "${GREEN}  Dodano (wspolny obraz z backend):${IMPLIED_SERVICES}  (--no-implied wylacza)${NC}"
fi
if [[ " $SERVICES " == *" backend "* ]] && [[ " $SERVICES " != *" document-worker "* ]]; then
    echo -e "${YELLOW}  Uwaga: document-worker ma OSOBNY obraz i nie jest odswiezany — dodaj go, jesli zmiana dotyczy przygotowania dokumentow${NC}"
fi
echo -e "${GREEN}  Skip build: ${SKIP_BUILD}${NC}"
echo -e "${GREEN}  Compose only: ${COMPOSE_ONLY}${NC}"
echo -e "${GREEN}============================================${NC}"

if [ "$FROM_GHCR" = "true" ] && [ "$PREFLIGHT_ONLY" != "true" ]; then
    if [ "$CLOUD_BUILD" != "true" ] && ghcr_is_down; then
        warn "GHCR nie odpowiada - obrazy zbuduje Google Cloud Build"
        CLOUD_BUILD="true"
    fi
    [ "$CLOUD_BUILD" = "true" ] || resolve_ghcr_tag
fi

step connect "" check_nas_connection
step preflight "" preflight_nas
if [ "$PREFLIGHT_ONLY" = "true" ]; then
    exit 0
fi

# Od tego miejsca kazde zakonczenie (takze nieudany Cloud Build) jest zglaszane.
trap 'rc=$?; timing_finish "$rc"; release_lock; notify_result "$rc"' EXIT
trap 'exit 130' INT TERM

# Przed blokada, zeby dlugi build nie wstrzymywal innych wdrozen.
if [ "$FROM_GHCR" = "true" ] && [ "$CLOUD_BUILD" = "true" ]; then
    step cloud_build "" cloud_build_images
fi

# Jedna instancja naraz (takze z innej maszyny/agenta). Zdejmowana przy wyjsciu,
# takze po error()/Ctrl+C; po twardym zabiciu zostaje - patrz --force-unlock.
agent_init
AGENT_SERVICES="$SERVICES"
acquire_lock

# Rejestr agentow: nie nadpisuj po cichu zmiany innego agenta, ktora wdrozono, a
# uzytkownik jeszcze jej nie przetestowal na NAS (ten sam serwis / ten sam obraz).
log "Rejestr wdrozen agentow: sprawdzanie konfliktow..."
agent_scan conflict
if [ "$AGENT_HITS" -gt 0 ]; then
    if [ "$ACK_OVERWRITE" = "true" ]; then
        warn "Nadpisuje zmiany innego agenta (wyzej) - uzyto --ack-overwrite"
    else
        wait_log blocked --reason=overwrite_conflict --detail="${SERVICES}"
        error "To wdrozenie nadpisze zmiany innego agenta (wyzej), ktore moga czekac na test uzytkownika. Zapytaj uzytkownika; po jego zgodzie ponow z --ack-overwrite. Wpis zamyka: --mark-done=NAZWA."
    fi
fi
if [ -z "$AGENT_REASON" ]; then
    warn "Brak --reason: inni agenci nie dowiedza sie, po co to wdrozenie (podaj --reason \"...\")"
fi
# Nocny szablon slotow (pg_dump) blokuje tabele, wiec migracje czekaja na jego koniec.
step template_wait "" wait_for_template

agent_write_entry deploying
wait_log deploy_start --detail="${SERVICES}"

sync_site_rules

# Compose must be updated before the migration runner; older Compose files do
# not know the worker/migrate services.
sync_compose

if [ "$COMPOSE_ONLY" = "true" ]; then
    # Only compose up — no build, no push
    step compose_up "" deploy_on_nas "$SERVICES"
    show_status
else
    # Full workflow: build → push → deploy
    if needs_local_build; then check_docker_local; fi
    check_registry

    for svc in $SERVICES; do
        deploy_service "$svc" "$SKIP_BUILD"
    done

    log "Uruchamianie migration runnera przed restartem aplikacji..."
    # lenie-migrate shares the backend image (lenie-ai-server:latest); without an
    # explicit pull here it silently runs against whatever was last cached on the
    # NAS docker host, even though a newer image with new migration files was just
    # pushed to the registry above (compose only pulls the *requested* services
    # further down, in deploy_on_nas, which runs AFTER this step).
    nas_docker "compose -f ${NAS_COMPOSE_FILE} pull lenie-migrate"
    # -T disables TTY allocation — `docker compose run` attaches one by default,
    # which can hang waiting on stdin over this non-interactive SSH session
    # instead of failing fast, silently eating the rest of the deploy's time
    # budget (later services in a multi-service run then never get pulled/
    # recreated, with no error printed).
    step migrate "" nas_docker "compose -f ${NAS_COMPOSE_FILE} run --rm -T lenie-migrate"
    ok "Migracje zakończone"
    step compose_up "" deploy_on_nas "$SERVICES"
    show_status
fi

# Wdrozone, ale nie przetestowane: wpis zostaje, dopoki uzytkownik nie potwierdzi
# (--mark-done) - kolejny agent wdrazajacy ten sam serwis dostanie ostrzezenie.
if [[ " $SERVICES " == *" frontend "* ]]; then
    AGENT_TEST_URL="http://${NAS_HOST}:3000"
else
    AGENT_TEST_URL="http://${NAS_HOST}:5055"
fi
agent_write_entry deployed
wait_log deploy_end --reason=udane
wait_log blocked --reason=user_test --detail="${AGENT_REASON:-}"
ok "Wpis w rejestrze: ${AGENT_ENTRY_NAME} (deployed, czeka na test). Po tescie: bash infra/docker/nas-deploy.sh --mark-done"

echo ""
ok "Deploy zakończony!"
echo ""
echo "  Frontend:    http://${NAS_HOST}:3000"
echo "  Admin Panel: http://${NAS_HOST}:3001"
echo "  Backend API: http://${NAS_HOST}:5055"
echo "  PostgreSQL:  ${NAS_HOST}:5434"
echo "  Vault UI:    http://${NAS_HOST}:8210/ui"
echo "  MinIO Console: http://${NAS_HOST}:9001"
echo ""
echo "  Registry:    http://${REGISTRY}/v2/_catalog"
echo ""
