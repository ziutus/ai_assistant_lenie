#!/bin/bash
# ============================================================================
# nas-health.sh - Snapshot stanu NAS-a (QNAP) i stacka Lenie
#
# Jedno uruchomienie zbiera to, czego zwykle szuka sie recznie przy awarii:
#   - osiagalnosc sieciowa (ping) + endpointy HTTP (backend/frontend/admin/
#     vault/minio/registry) z czasami odpowiedzi
#   - przez SSH: uptime, load vs. liczba rdzeni, pamiec + swap, zajetosc dyskow
#   - slady OOM-killera / panic / hung task w dmesg biezacego bootu
#   - snapshot hosta (busybox top): CPU idle%, procesy wg zajetosci pamieci
#   - stan kontenerow lenie: status, health, RestartCount, OOMKilled
#   - logi awarii firmware (BERT_*.crashlog), segfaulty, bledy I/O i EXT4
#   - kolejka jobow (wiszace, czekajace, z bledem) i odroczenia workerow
#   - docker stats (CPU / RAM per kontener)
#
# Kod wyjscia: 0 = OK, 1 = ostrzezenia, 2 = stan krytyczny / NAS nieosiagalny
#
# Uzycie:
#   ./nas-health.sh              # pelny raport (HTTP + SSH)
#   ./nas-health.sh --no-ssh     # tylko sondy sieciowe (gdy brak klucza SSH)
#   ./nas-health.sh --logs       # dodatkowo ostatnie linie logu backendu
#   ./nas-health.sh --json       # zwiezle podsumowanie w JSON na koncu
#   ./nas-health.sh --watch=900  # powtarzaj co 900 s; jedna linia na przebieg
#   ./nas-health.sh --watch=900 --log-file=nas-health.log   # + dopisuj do pliku
#
# Zmienne srodowiskowe:
#   NAS_HOST (domyslnie 192.168.200.7), NAS_USER (admin)
#   NAS_KNOWN_BAD_INODES - znane uszkodzone inode'y, pomijane w bledach EXT4
#   NAS_SWAP_IGNORE_MEM_MB - wolny RAM, powyzej ktorego swap nie blokuje jobow
#   LENIE_API_KEY - jesli ustawiony, dochodzi keyed test /whoami (backend + DB)
# ============================================================================
set -uo pipefail

# Bash odpalony z PowerShella moze nie miec /usr/bin w PATH i wtedy `sort` to Windowsowy sort.exe
[ -x /usr/bin/sort ] && PATH="/usr/bin:$PATH"

# --- Konfiguracja (spojna z nas-deploy.sh) ---
NAS_HOST="${NAS_HOST:-192.168.200.7}"
NAS_USER="${NAS_USER:-admin}"
NAS_DOCKER="/share/CACHEDEV2_DATA/.qpkg/container-station/bin/docker"
# /share/Container = udzial QTS (Container Station), tworzony przez system przy
# kazdym starcie. NIE uzywac recznych dowiazan (/share/ContainerNew zniknelo po
# restarcie 2026-09-24 - patrz docs/deployment/nas/nas-incident-runbook.md).
NAS_DATA_ROOT="${NAS_DATA_ROOT:-/share/Container}"
NAS_COMPOSE_FILE="${NAS_DATA_ROOT}/lenie-compose/compose.nas.yaml"
HTTP_TIMEOUT=10
SLOW_HTTP_S=2.0          # powyzej tego czasu odpowiedzi HTTP -> WARN

# Progi (load liczony wzgledem liczby rdzeni CPU)
LOAD_WARN_FACTOR=0.9
LOAD_CRIT_FACTOR=1.5
MEM_WARN_PCT=85
MEM_CRIT_PCT=95
SWAP_WARN_MB=256
DISK_WARN_PCT=85
DISK_CRIT_PCT=95
SWAP_IGNORE_MEM_MB="${NAS_SWAP_IGNORE_MEM_MB:-3072}"   # WORKER_SWAP_IGNORE_MEM_AVAILABLE_BYTES w Vault
KNOWN_BAD_INODES="${NAS_KNOWN_BAD_INODES:-8717332 8717339 8717340}"
BERT_RECENT_DAYS=3
DB_BACKUP_MAX_AGE_H=26
DB_BACKUP_DIR="${DB_BACKUP_DIR:-/share/CACHEDEV1_DATA/lenie-backups/db}"
MINIO_BACKUP_DIR="${MINIO_BACKUP_DIR:-/share/CACHEDEV1_DATA/lenie-backups/minio}"
JOB_RUNNING_MAX_MIN=60
JOB_QUEUED_MAX_MIN=15
WORKERS="lenie-worker lenie-document-worker"

# --- Flagi ---
DO_SSH=true
DO_LOGS=false
DO_JSON=false
WATCH_S=0
LOG_FILE=""
PASS_ARGS=()
while [[ $# -gt 0 ]]; do
    case "$1" in
        --no-ssh)  DO_SSH=false; PASS_ARGS+=("$1"); shift ;;
        --logs)    DO_LOGS=true; shift ;;
        --json)    DO_JSON=true; shift ;;
        --watch)   WATCH_S=900; shift ;;
        --watch=*) WATCH_S="${1#*=}"; shift ;;
        --log-file=*) LOG_FILE="${1#*=}"; shift ;;
        --help|-h)
            awk '/^#!/{next} /^#/{sub(/^# ?/,"");print;next} {exit}' "$0"
            exit 0 ;;
        *) echo "Nieznany argument: $1 (uzyj --help)" >&2; exit 64 ;;
    esac
done

# --- Tryb ciagly: kazdy przebieg to zwykle uruchomienie tego skryptu ---
if [ "$WATCH_S" != 0 ]; then
    if ! [[ "$WATCH_S" =~ ^[0-9]+$ ]] || [ "$WATCH_S" -lt 60 ]; then
        echo "--watch wymaga liczby sekund >= 60" >&2; exit 64
    fi
    PREV_UP=0
    echo "Monitoring ${NAS_HOST} co ${WATCH_S} s (Ctrl+C konczy)"
    while true; do
        OUT=$(NO_COLOR=1 "$BASH" "$0" --json ${PASS_ARGS[@]+"${PASS_ARGS[@]}"} 2>&1); RC=$?
        case "$RC" in 0) STATE=OK ;; 1) STATE=WARN ;; *) STATE=CRIT ;; esac
        UP=$(grep -oE '"uptime_s":[0-9]+' <<<"$OUT" | cut -d: -f2)
        LINE="$(date '+%Y-%m-%d %H:%M:%S') ${STATE} uptime_s=${UP:-?}"
        if [ -n "${UP:-}" ] && [ "${UP:-0}" -gt 0 ]; then
            [ "$UP" -lt "$PREV_UP" ] && LINE="${LINE} RESTART-NAS-OD-POPRZEDNIEGO-PRZEBIEGU"
            PREV_UP="$UP"
        fi
        NOTES_OUT=$(grep -E '^    - (WARN|CRIT):' <<<"$OUT")
        [ -n "$NOTES_OUT" ] && LINE="${LINE}"$'\n'"${NOTES_OUT}"
        echo "$LINE"
        [ -n "$LOG_FILE" ] && echo "$LINE" >>"$LOG_FILE"
        sleep "$WATCH_S"
    done
fi

# --- Kolory (wylaczone gdy stdout nie jest terminalem albo NO_COLOR) ---
if [ -t 1 ] && [ -z "${NO_COLOR:-}" ]; then
    RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; BLUE='\033[0;34m'; DIM='\033[2m'; NC='\033[0m'
else
    RED=''; GREEN=''; YELLOW=''; BLUE=''; DIM=''; NC=''
fi

WARN_COUNT=0
CRIT_COUNT=0
declare -a NOTES=()

ok()   { echo -e "  ${GREEN}[ OK ]${NC} $*"; }
warn() { echo -e "  ${YELLOW}[WARN]${NC} $*"; WARN_COUNT=$((WARN_COUNT + 1)); NOTES+=("WARN: $*"); }
crit() { echo -e "  ${RED}[CRIT]${NC} $*"; CRIT_COUNT=$((CRIT_COUNT + 1)); NOTES+=("CRIT: $*"); }
info() { echo -e "  ${DIM}$*${NC}"; }
hdr()  { echo -e "\n${BLUE}== $* ==${NC}"; }

# awk-owe porownanie liczb zmiennoprzecinkowych: gt A B -> exit 0 gdy A > B
gt() { awk -v a="$1" -v b="$2" 'BEGIN{ exit !(a+0 > b+0) }'; }

nas_ssh() { ssh -o ConnectTimeout=8 -o BatchMode=yes "${NAS_USER}@${NAS_HOST}" "$@"; }

# http_probe NAZWA URL [oczekiwany_kod]  (0 lub "2xx/3xx" akceptowane gdy pominiete)
http_probe() {
    local name="$1" url="$2" expect="${3:-}"
    local out code t
    out=$(curl -s -m "$HTTP_TIMEOUT" -o /dev/null -w '%{http_code} %{time_total}' "$url" 2>/dev/null) || out="000 0"
    code="${out% *}"; t="${out#* }"
    if [ "$code" = "000" ]; then
        crit "${name}: brak odpowiedzi (timeout ${HTTP_TIMEOUT}s) - ${url}"
        return 1
    fi
    if [ -n "$expect" ] && [ "$code" != "$expect" ]; then
        warn "${name}: HTTP ${code} (oczekiwano ${expect}) w ${t}s - ${url}"
        return 1
    fi
    if [ -z "$expect" ] && ! [[ "$code" =~ ^[23] ]]; then
        warn "${name}: HTTP ${code} w ${t}s - ${url}"
        return 1
    fi
    if gt "$t" "$SLOW_HTTP_S"; then
        warn "${name}: HTTP ${code} ale wolno (${t}s) - mozliwe obciazenie"
    else
        ok "${name}: HTTP ${code} (${t}s)"
    fi
    return 0
}

echo -e "${GREEN}============================================${NC}"
echo -e "${GREEN}  Lenie NAS Health  -  ${NAS_HOST}${NC}"
echo -e "${GREEN}  $(date '+%Y-%m-%d %H:%M:%S %z')${NC}"
echo -e "${GREEN}============================================${NC}"

# ---------------------------------------------------------------------------
hdr "Siec"
# ---------------------------------------------------------------------------
PING_OUT=$(ping -n 3 -w 3000 "$NAS_HOST" 2>/dev/null || ping -c 3 -W 3 "$NAS_HOST" 2>/dev/null || true)
if echo "$PING_OUT" | grep -qiE 'ttl=|bytes from'; then
    RTT=$(echo "$PING_OUT" | grep -oiE 'time[=<][0-9.]+ *ms' | grep -oE '[0-9.]+' | tail -1)
    ok "ping ${NAS_HOST} odpowiada${RTT:+ (~${RTT} ms)}"
else
    crit "ping ${NAS_HOST} - BRAK odpowiedzi (warstwa sieciowa)"
    if echo "$PING_OUT" | grep -qi 'unreachable'; then
        info "\"Destination host unreachable\" + brak ARP = NAS wylaczony lub twardy zwis."
        info "Sprawdz gateway: ping 192.168.200.1  (jesli dziala -> problem po stronie NAS-a)"
        info "Konieczna fizyczna interwencja: diody NAS-a, ewentualnie twardy restart."
    fi
    echo
    echo -e "${RED}NAS nieosiagalny w sieci - dalsze testy pominiete.${NC}"
    [ "$DO_JSON" = true ] && echo '{"reachable":false,"warn":0,"crit":1}'
    exit 2
fi

# ---------------------------------------------------------------------------
hdr "Endpointy HTTP"
# ---------------------------------------------------------------------------
http_probe "backend /healthz" "http://${NAS_HOST}:5055/healthz" 200
BACKEND_VER=$(curl -s -m "$HTTP_TIMEOUT" "http://${NAS_HOST}:5055/version" 2>/dev/null \
    | grep -oE '"app_version"[^,]*' | grep -oE '[0-9]+(\.[0-9]+)+' | head -1)
[ -n "$BACKEND_VER" ] && info "wersja backendu: ${BACKEND_VER}"
http_probe "frontend :3000" "http://${NAS_HOST}:3000/"
http_probe "admin :3001"    "http://${NAS_HOST}:3001/"
http_probe "MinIO :9000"    "http://${NAS_HOST}:9000/minio/health/live"
http_probe "registry :5005" "http://${NAS_HOST}:5005/v2/"

# Vault - rozroznienie sealed/unsealed
VAULT_JSON=$(curl -s -m "$HTTP_TIMEOUT" "http://${NAS_HOST}:8210/v1/sys/health" 2>/dev/null || true)
if [ -z "$VAULT_JSON" ]; then
    crit "Vault :8210 - brak odpowiedzi"
elif echo "$VAULT_JSON" | grep -q '"sealed":false'; then
    ok "Vault :8210 - odpieczetowany (unsealed)"
else
    crit "Vault :8210 - ZAPIECZETOWANY (sealed) - backend nie wczyta sekretow"
fi

# PostgreSQL - test TCP
if (exec 3<>"/dev/tcp/${NAS_HOST}/5434") 2>/dev/null; then
    exec 3>&- 3<&-
    ok "PostgreSQL :5434 - port otwarty"
else
    crit "PostgreSQL :5434 - port nieosiagalny"
fi

# Keyed test: backend + DB + auth (opcjonalny)
if [ -n "${LENIE_API_KEY:-}" ]; then
    WHOAMI=$(curl -s -m "$HTTP_TIMEOUT" -w ' [%{http_code}]' \
        -H "x-api-key: ${LENIE_API_KEY}" "http://${NAS_HOST}:5055/whoami" 2>/dev/null || true)
    if echo "$WHOAMI" | grep -q '\[200\]'; then
        ok "keyed /whoami - backend+DB+auth dzialaja end-to-end"
    else
        warn "keyed /whoami - nieoczekiwana odpowiedz:${WHOAMI:0:120}"
    fi
else
    info "LENIE_API_KEY nieustawiony - pominieto keyed test /whoami"
fi

if [ "$DO_SSH" = false ]; then
    echo -e "\n${DIM}--no-ssh: pominieto diagnostyke systemowa.${NC}"
else
# ---------------------------------------------------------------------------
hdr "System (SSH)"
# ---------------------------------------------------------------------------
if ! nas_ssh 'echo ok' >/dev/null 2>&1; then
    warn "SSH ${NAS_USER}@${NAS_HOST} nie dziala - pomijam diagnostyke systemowa (sprawdz klucz)"
else
    OS=$(nas_ssh '
        echo "===UPTIME_S===";  cat /proc/uptime
        echo "===LOADAVG===";   cat /proc/loadavg
        echo "===NCPU===";      grep -c ^processor /proc/cpuinfo
        echo "===MEMINFO===";   grep -E "^(MemTotal|MemAvailable|MemFree|SwapTotal|SwapFree):" /proc/meminfo
        echo "===DISK===";      df -h /share/CACHEDEV*_DATA 2>/dev/null
        echo "===DMESG===";     dmesg 2>/dev/null | grep -iE "out of memory|oom-kill|killed process|kernel panic|hung task|blocked for more than|general protection fault|\bOops:|\bBUG: |unable to handle (kernel|page)|Call Trace" | tail -15
        echo "===MDSTAT===";    cat /proc/mdstat 2>/dev/null
        echo "===CNEW===";
        if [ -L '"${NAS_DATA_ROOT}"' ]; then echo "link -> $(readlink '"${NAS_DATA_ROOT}"')"; elif [ -d '"${NAS_DATA_ROOT}"' ]; then echo "dir"; else echo "missing"; fi
        [ -f '"${NAS_DATA_ROOT}"'/lenie-compose/compose.nas.yaml ] && echo compose_ok || echo compose_missing
        [ -f '"${NAS_DATA_ROOT}"'/vault/config/vault.hcl ] && echo vault_cfg_ok || echo vault_cfg_missing
        [ -f '"${NAS_DATA_ROOT}"'/lenie-env/.env ] && echo env_ok || echo env_missing
        echo "===DBBACKUP===";
        if [ -d '"${DB_BACKUP_DIR}"'/daily ]; then
            f=$(ls -1 '"${DB_BACKUP_DIR}"'/daily/*.dump 2>/dev/null | sort -r | head -1)
            [ -n "$f" ] && echo "$(( $(date +%s) - $(stat -c %Y "$f") )) $(stat -c %s "$f")" || echo "empty"
        fi
        echo "===MINIOBACKUP===";
        if [ -d '"${MINIO_BACKUP_DIR}"' ]; then
            f='"${MINIO_BACKUP_DIR}"'/last-ok
            [ -f "$f" ] && echo "$(( $(date +%s) - $(stat -c %Y "$f") ))" || echo "empty"
        fi
        echo "===CRON===";
        grep -h "collect-host-health" /etc/config/crontab 2>/dev/null | while read -r line; do
            p=$(echo "$line" | grep -oE "/share/[^ ]*collect-host-health\.sh" | head -1)
            [ -n "$p" ] && { [ -f "$p" ] && echo "ok $p" || echo "broken $p"; }
        done
        echo "===TOP===";       top -bn1 2>/dev/null | head -18
        echo "===HOSTHEALTH==="; cat '"${NAS_DATA_ROOT}"'/lenie-host-health/host-health.json 2>/dev/null
        echo "===BERTNEW==="; find /mnt/HDA_ROOT/.logs -maxdepth 1 -name "BERT_*.crashlog" -mtime -'"${BERT_RECENT_DAYS}"' 2>/dev/null
        echo "===BERTLAST==="; ls -t /mnt/HDA_ROOT/.logs/BERT_*.crashlog 2>/dev/null | head -1
        echo "===FAULTS==="; dmesg 2>/dev/null | grep -E "segfault|I/O error|EXT4-fs error"
    ' 2>/dev/null)

    sect() { awk -v s="===$1===" 'f && /^===[A-Z_]+===$/{exit} $0==s{f=1;next} f' <<<"$OS"; }

    UP_S=$(sect UPTIME_S | awk '{print int($1)}'); UP_S="${UP_S:-0}"
    NCPU=$(sect NCPU | tr -dc '0-9'); NCPU="${NCPU:-0}"
    read -r L1 L5 L15 _ < <(sect LOADAVG)
    UP_H=$(awk -v s="$UP_S" 'BEGIN{d=int(s/86400);h=int(s%86400/3600);m=int(s%3600/60);
        if(d)printf "%dd %dh",d,h; else if(h)printf "%dh %dm",h,m; else printf "%dm",m}')
    echo -e "  uptime: ${UP_H}   load: ${L1:-?} / ${L5:-?} / ${L15:-?}   (rdzenie: ${NCPU:-?})"

    if [ "${NCPU:-0}" -ge 1 ] && [ -n "${L1:-}" ]; then
        LOAD_WARN=$(awk -v n="$NCPU" -v f="$LOAD_WARN_FACTOR" 'BEGIN{printf "%.2f", n*f}')
        LOAD_CRIT=$(awk -v n="$NCPU" -v f="$LOAD_CRIT_FACTOR" 'BEGIN{printf "%.2f", n*f}')
        LOAD_PCT=$(awk -v a="$L1" -v n="$NCPU" 'BEGIN{printf "%d", a/n*100}')
        if gt "$L1" "$LOAD_CRIT"; then
            crit "load ${L1} = ${LOAD_PCT}% CPU (prog ${LOAD_CRIT} = ${LOAD_CRIT_FACTOR}x rdzenie) - NAS mocno przeciazony"
        elif gt "$L1" "$LOAD_WARN"; then
            warn "load ${L1} = ${LOAD_PCT}% CPU (prog ${LOAD_WARN}) - podwyzszone obciazenie"
        else
            ok "load ${L1} = ${LOAD_PCT}% CPU (${NCPU} rdzenie) - w normie"
        fi
    else
        info "load ${L1:-?} / ${L5:-?} / ${L15:-?} (nie ustalono liczby rdzeni - brak werdyktu)"
    fi

    # Niedawny restart (< 20 min) => sprawdz przyczyne poprzedniego zejscia
    if [ "$UP_S" -gt 0 ] && [ "$UP_S" -lt 1200 ]; then
        warn "NAS wystartowal ${UP_H} temu - sprawdz przyczyne poprzedniego zejscia w QTS > System Logs"
    fi

    # --- Pamiec (z /proc/meminfo, w kB) ---
    mi() { sect MEMINFO | awk -v k="$1:" '$1==k{print $2}'; }
    MT=$(mi MemTotal); MA=$(mi MemAvailable); ST=$(mi SwapTotal); SF=$(mi SwapFree)
    if [ -n "${MT:-}" ] && [ "${MT:-0}" -gt 0 ]; then
        MA="${MA:-$(mi MemFree)}"
        MEM_USED_MB=$(( (MT - MA) / 1024 )); MEM_TOTAL_MB=$(( MT / 1024 ))
        MEM_PCT=$(( (MT - MA) * 100 / MT ))
        if [ "$MEM_PCT" -ge "$MEM_CRIT_PCT" ]; then
            crit "RAM: ${MEM_USED_MB}/${MEM_TOTAL_MB} MB (${MEM_PCT}%) - grozi OOM"
        elif [ "$MEM_PCT" -ge "$MEM_WARN_PCT" ]; then
            warn "RAM: ${MEM_USED_MB}/${MEM_TOTAL_MB} MB (${MEM_PCT}%)"
        else
            ok "RAM: ${MEM_USED_MB}/${MEM_TOTAL_MB} MB (${MEM_PCT}%)"
        fi
    fi
    if [ -n "${ST:-}" ] && [ "${ST:-0}" -gt 0 ]; then
        SWAP_USED_MB=$(( (ST - ${SF:-$ST}) / 1024 ))
        # QNAP trzyma strony w swapie takze przy wolnym RAM - ostrzegamy dopiero przy obu naraz
        if [ "$SWAP_USED_MB" -ge "$SWAP_WARN_MB" ] && [ "$(( ${MA:-0} / 1024 ))" -lt "$SWAP_IGNORE_MEM_MB" ]; then
            warn "swap w uzyciu: ${SWAP_USED_MB} MB - system pod presja pamieciowa (typowe tuz przed zwisem)"
        else
            ok "swap w uzyciu: ${SWAP_USED_MB} MB"
        fi
    fi

    # --- Dysk ---
    while read -r fs size used avail pct mnt; do
        [ -z "${pct:-}" ] && continue
        [[ "$pct" == *%* ]] || continue
        p="${pct%\%}"
        if [ "$p" -ge "$DISK_CRIT_PCT" ]; then
            crit "dysk ${mnt}: ${pct} zajete (${avail} wolne)"
        elif [ "$p" -ge "$DISK_WARN_PCT" ]; then
            warn "dysk ${mnt}: ${pct} zajete (${avail} wolne)"
        else
            ok "dysk ${mnt}: ${pct} zajete (${avail} wolne)"
        fi
    done < <(sect DISK | tail -n +2)

    # --- RAID (md): degradacja/rebuild = [U_] / [_U] albo recovery/resync ---
    MDSTAT=$(sect MDSTAT)
    if [ -z "$MDSTAT" ]; then
        info "/proc/mdstat niedostepny - pomijam kontrole RAID"
    elif MD_BAD=$(awk '/^md[0-9]+ :/{n=$1} match($0,/\[[0-9]+\/[0-9]+\]/){split(substr($0,RSTART+1,RLENGTH-2),a,"/"); if(n!="md9" && a[2]+0<a[1]+0) print n" aktywnych "a[2]" z "a[1]}' <<<"$MDSTAT"); [ -n "$MD_BAD" ]; then
        # md9 = systemowa macierz QNAP z 32 slotami ([32/4]) - zawsze "niepelna", pomijana
        crit "RAID zdegradowany (brakujacy dysk w macierzy md): $(tr '\n' ';' <<<"$MD_BAD")"
    elif grep -qiE 'recovery|resync|reshape' <<<"$MDSTAT"; then
        warn "RAID w trakcie odbudowy/synchronizacji:$(grep -iE 'recovery|resync|reshape' <<<"$MDSTAT" | head -1)"
    else
        ok "RAID: wszystkie macierze md kompletne ($(grep -cE '^md[0-9]+ :' <<<"$MDSTAT") szt.)"
    fi

    # --- ${NAS_DATA_ROOT}: compose, .env i konfiguracja Vaulta musza istniec ---
    # Gdy sciezka bind-mount nie istnieje (np. reczne dowiazanie zniknelo po
    # restarcie), Docker zaklada PUSTY katalog zamiast prawdziwych danych ->
    # Vault nie startuje ("A storage backend must be specified"), a deploy
    # dziala na pustym miejscu. Patrz docs/deployment/nas/nas-incident-runbook.md.
    CNEW=$(sect CNEW)
    if grep -q '^missing$' <<<"$CNEW" || grep -q 'compose_missing\|vault_cfg_missing\|env_missing' <<<"$CNEW"; then
        crit "${NAS_DATA_ROOT} niekompletny ($(tr '\n' ' ' <<<"$CNEW")) - dane konfiguracyjne stacku niedostepne (runbook: sekcja \"Brak /share/Container\")"
    else
        ok "${NAS_DATA_ROOT}: $(head -1 <<<"$CNEW"), compose + .env + vault.hcl obecne"
    fi

    # --- kopia bazy (backup-lenie-db.sh, raz na dobe) ---
    DBB=$(sect DBBACKUP)
    if [ -z "$DBB" ]; then
        info "kopia bazy: brak katalogu ${DB_BACKUP_DIR}/daily (patrz docs/deployment/nas/database-backup.md)"
    elif [ "$DBB" = "empty" ]; then
        warn "kopia bazy: brak zrzutu w ${DB_BACKUP_DIR}/daily"
    else
        read -r DBB_AGE DBB_SIZE <<<"$DBB"
        if [ "$DBB_AGE" -gt $(( DB_BACKUP_MAX_AGE_H * 3600 )) ]; then
            warn "kopia bazy sprzed $(( DBB_AGE / 3600 )) h (>${DB_BACKUP_MAX_AGE_H} h) - sprawdz cron i ${DB_BACKUP_DIR}/backup.log"
        else
            ok "kopia bazy sprzed $(( DBB_AGE / 3600 )) h ($(( DBB_SIZE / 1048576 )) MB)"
        fi
    fi

    MNB=$(sect MINIOBACKUP)
    if [ -z "$MNB" ]; then
        info "kopia MinIO: brak katalogu ${MINIO_BACKUP_DIR} (patrz docs/deployment/nas/database-backup.md)"
    elif [ "$MNB" = "empty" ]; then
        warn "kopia MinIO: brak udanej kopii w ${MINIO_BACKUP_DIR}"
    elif [ "$MNB" -gt $(( DB_BACKUP_MAX_AGE_H * 3600 )) ]; then
        warn "kopia MinIO sprzed $(( MNB / 3600 )) h (>${DB_BACKUP_MAX_AGE_H} h) - sprawdz cron i backup.log"
    else
        ok "kopia MinIO sprzed $(( MNB / 3600 )) h"
    fi

    # --- crontab NAS: kolektor host-health musi wskazywac istniejacy plik ---
    CRON=$(sect CRON)
    if grep -q '^broken ' <<<"$CRON"; then
        warn "crontab NAS wskazuje nieistniejacy plik kolektora: $(grep '^broken ' <<<"$CRON" | head -1 | cut -d' ' -f2) - admission gate wstrzyma workery (host-health.json nieswiezy)"
    elif [ -n "$CRON" ]; then
        ok "crontab: kolektor host-health wskazuje istniejacy plik"
    else
        info "crontab: brak wpisu collect-host-health (collector niewdrozony)"
    fi

    # --- dmesg: OOM / panic / kernel oops ---
    DMESG=$(sect DMESG)
    if [ -n "$DMESG" ]; then
        crit "dmesg biezacego bootu zawiera slady OOM/panic/hung task/kernel oops:"
        echo "$DMESG" | sed 's/^/      /'
    else
        ok "dmesg: brak OOM/panic/hung task w biezacym boocie"
        info "(bufor jadra czysci sie przy restarcie - zdarzenia sprzed reboota tylko w QTS > System Logs)"
    fi

    # --- Sprzet: logi BERT (nieczyste starty), segfaulty, bledy I/O i EXT4 ---
    BERT_NEW=$(sect BERTNEW); BERT_LAST=$(sect BERTLAST)
    if [ -n "$BERT_NEW" ]; then
        crit "nowe logi awarii BERT z ostatnich ${BERT_RECENT_DAYS} dni: $(tr '\n' ' ' <<<"$BERT_NEW")"
    else
        ok "BERT: brak nowych logow awarii${BERT_LAST:+ (ostatni: ${BERT_LAST##*/})}"
    fi
    KNOWN_RE="inode #(${KNOWN_BAD_INODES// /|}):"
    FAULTS=$(sect FAULTS | grep -vE "$KNOWN_RE")
    if [ -n "$FAULTS" ]; then
        crit "dmesg: segfaulty / bledy I/O / EXT4 (ostatnie 5 z $(grep -c . <<<"$FAULTS")):"
        tail -5 <<<"$FAULTS" | sed 's/^/      /'
    else
        ok "dmesg: brak segfaultow, bledow I/O i nowych bledow EXT4"
    fi

    # --- Snapshot admission-gate'u (host-health.json, zbierany co minute cronem) ---
    HH=$(sect HOSTHEALTH)
    if [ -z "$HH" ]; then
        info "host-health.json brak - collector nie wdrozony albo sciezka sie zmienila (patrz docs/deployment/nas/host-health-collector.md)"
    else
        hv() { grep -oE "\"$1\":[^,}]*" <<<"$HH" | head -1 | sed 's/^[^:]*://; s/"//g'; }
        HH_AT=$(hv collected_at); HH_IO=$(hv iowait_percent)
        HH_MEM=$(hv mem_available_bytes); HH_SWAP=$(hv swap_used_bytes)
        HH_TEMPS=$(grep -oE '"disk_temperatures_c":\[[^]]*\]' <<<"$HH" | grep -oE '[0-9]+' | sort -rn | head -1)
        HH_TS=$(date -d "$HH_AT" +%s 2>/dev/null || true)
        HH_AGE=$([ -n "$HH_TS" ] && echo $(( $(date -u +%s) - HH_TS )) || echo -1)
        if [ "$HH_AGE" -lt 0 ]; then
            info "host-health.json: nie sparsowano znacznika czasu (${HH_AT})"
        elif [ "$HH_AGE" -gt 120 ]; then
            warn "host-health.json sprzed ${HH_AGE}s (>120s) - collector/cron na QNAP prawdopodobnie nie dziala; admission gate defensywnie wstrzymuje workery"
        else
            ok "host-health.json swiezy (${HH_AGE}s temu)"
        fi
        # iowait > 15% = sygnatura zajechanego dysku (backup QNAP, reindeks multimediow)
        if [ -n "${HH_IO:-}" ] && gt "$HH_IO" 15; then
            warn "iowait ${HH_IO}% (>15%) - dysk przeciazony (backup / reindeks?); typowa przyczyna spowolnienia calego NAS-a"
        elif [ -n "${HH_IO:-}" ]; then
            ok "iowait ${HH_IO}%"
        fi
        if [ -n "${HH_MEM:-}" ]; then
            HH_MEM_MB=$(( HH_MEM / 1048576 ))
            [ "$HH_MEM_MB" -lt 2048 ] && warn "mem_available ${HH_MEM_MB} MB (<2048) - admission gate blokuje claim (memory_low)" \
                                      || info "mem_available ${HH_MEM_MB} MB"
        fi
        [ -n "${HH_SWAP:-}" ] && [ "$(( HH_SWAP / 1048576 ))" -gt 256 ] && [ -n "${HH_MEM:-}" ] && \
            [ "$(( HH_MEM / 1048576 ))" -lt "$SWAP_IGNORE_MEM_MB" ] && \
            warn "swap ${HH_SWAP} B (>256 MB) przy mem_available <${SWAP_IGNORE_MEM_MB} MB - admission gate blokuje claim (swap_high)"
        [ -n "${HH_TEMPS:-}" ] && { [ "$HH_TEMPS" -gt 55 ] && warn "temp. dysku ${HH_TEMPS}C (>55)" || ok "temp. dysku max ${HH_TEMPS}C"; }
    fi

    # --- Snapshot procesow / CPU (top -bn1, sortowane wg %CPU) ---
    TOP=$(sect TOP)
    if [ -n "$TOP" ] && ! grep -qi 'VmSize' <<<"$TOP"; then
        echo -e "  ${DIM}snapshot host (busybox top; lista wg %VSZ = pamiec, %CPU tylko z 1 probki):${NC}"
        printf '%s\n' "$TOP" | sed 's/^/      /'
    else
        info "host: pelna lista procesow niedostepna po SSH (busybox) - patrz QTS > Resource Monitor"
    fi
fi

# ---------------------------------------------------------------------------
hdr "Kontenery Lenie (SSH + Docker)"
# ---------------------------------------------------------------------------
if ! nas_ssh 'echo ok' >/dev/null 2>&1; then
    warn "SSH niedostepny - pomijam kontrole kontenerow"
else
    DK=$(nas_ssh "
        D='${NAS_DOCKER}'
        if [ ! -x \"\$D\" ]; then D=docker; fi
        echo '===INSPECT==='
        for id in \$(\$D ps -aq --filter name=lenie); do
            \$D inspect -f '{{.Name}}|{{.State.Status}}|{{if .State.Health}}{{.State.Health.Status}}{{else}}-{{end}}|{{.RestartCount}}|{{.State.OOMKilled}}|{{.State.ExitCode}}' \"\$id\"
        done
        echo '===STATS==='
        \$D stats --no-stream --format '{{.Name}}|{{.CPUPerc}}|{{.MemUsage}}|{{.MemPerc}}' 2>/dev/null | grep -i lenie
    " 2>/dev/null)

    dsect() { awk -v s="===$1===" 'f && /^===/{exit} $0==s{f=1;next} f' <<<"$DK"; }

    RUNNING=0; TOTAL=0
    while IFS='|' read -r name status health restarts oom exitcode; do
        [ -z "$name" ] && continue
        name="${name#/}"
        TOTAL=$((TOTAL + 1))
        case "$name" in *migrate*|*minio-init*) EXPECT_EXIT=true ;; *) EXPECT_EXIT=false ;; esac
        if [ "$status" = "running" ]; then
            RUNNING=$((RUNNING + 1))
            if [ "$health" = "unhealthy" ]; then
                crit "${name}: running ale UNHEALTHY"
            elif [ "$oom" = "true" ]; then
                crit "${name}: running, ale byl juz ubity przez OOM (OOMKilled=true)"
            elif [ "${restarts:-0}" -ge 3 ] 2>/dev/null; then
                warn "${name}: running, ale RestartCount=${restarts} - sprawdz logi"
            else
                ok "${name}: running${health:+ ($health)}  restarts=${restarts}"
            fi
        elif [ "$EXPECT_EXIT" = true ] && { [ "$status" = "exited" ] || [ "$status" = "removing" ]; } && [ "${exitcode:-1}" = "0" ]; then
            ok "${name}: exited(0) - zadanie jednorazowe, OK"
        else
            crit "${name}: ${status}${exitcode:+ (exit ${exitcode})}${oom:+ OOMKilled=$oom}"
        fi
    done < <(dsect INSPECT)

    if [ "$TOTAL" -eq 0 ]; then
        crit "Nie znaleziono zadnych kontenerow 'lenie' - stack nie wstal (Container Station?)"
    else
        info "kontenerow: ${TOTAL}, running: ${RUNNING}"
    fi

    STATS=$(dsect STATS)
    if [ -n "$STATS" ]; then
        echo -e "  ${DIM}docker stats (CPU / RAM per kontener):${NC}"
        printf '%s\n' "$STATS" | awk -F'|' '{printf "      %-26s cpu %-8s mem %-22s %s\n",$1,$2,$3,$4}'
    fi
fi

# ---------------------------------------------------------------------------
hdr "Joby i workery"
# ---------------------------------------------------------------------------
JOB_SQL="select case when status='running' and started_at < now() - interval '${JOB_RUNNING_MAX_MIN} minutes' then 'stuck'
 when status='queued' and available_at < now() - interval '${JOB_QUEUED_MAX_MIN} minutes' then 'waiting'
 when status in ('failed','needs_intervention') and created_at > now() - interval '24 hours' then 'failed' end as kind,
 type, count(*) from jobs group by 1,2 order by 1,2"
# SQL idzie przez stdin, zeby nie cytowac go drugi raz w powloce na NAS
if JOB_ROWS=$(nas_ssh "D='${NAS_DOCKER}'; [ -x \"\$D\" ] || D=docker; \$D exec -i lenie-ai-db psql -U postgres -d lenie-ai -v ON_ERROR_STOP=1 -tA" <<<"$JOB_SQL" 2>/dev/null); then
    BAD_JOBS=0
    while IFS='|' read -r kind jtype jcount; do
        case "$kind" in
            stuck)   BAD_JOBS=1; crit "job ${jtype}: ${jcount} w stanie running dluzej niz ${JOB_RUNNING_MAX_MIN} min - worker zawieszony?" ;;
            waiting) BAD_JOBS=1; warn "job ${jtype}: ${jcount} czeka w kolejce dluzej niz ${JOB_QUEUED_MAX_MIN} min" ;;
            failed)  BAD_JOBS=1; warn "job ${jtype}: ${jcount} z bledem w ostatnich 24 h" ;;
        esac
    done <<<"$JOB_ROWS"
    [ "$BAD_JOBS" = 0 ] && ok "kolejka jobow: nic nie wisi, nie czeka za dlugo i nie ma bledow"
else
    warn "Nie udalo sie odczytac tabeli jobs"
fi

# Plik logu zamiast `docker logs`: po twardym restarcie NAS log ma bloki NUL i `docker logs` pada.
SINCE=$(date -u -d '1 hour ago' '+%Y-%m-%dT%H:%M:%S')
for w in $WORKERS; do
    if ! LOG_TAIL=$(nas_ssh "D='${NAS_DOCKER}'; [ -x \"\$D\" ] || D=docker; f=\$(\$D inspect --format '{{.LogPath}}' ${w}) && [ -r \"\$f\" ] && tail -c 400000 \"\$f\" | tr -d '\\000'" 2>/dev/null); then
        warn "${w}: nie udalo sie odczytac logu"
        continue
    fi
    DEFERRED=$(awk -v since="$SINCE" 'index($0,"claim deferred") && match($0,/"time":"[^"]+/) && substr($0,RSTART+8,19) >= since' <<<"$LOG_TAIL" \
        | grep -oE 'reason=[a-z_0-9]+' | sort | uniq -c | awk '{printf "%s x%s ", $2, $1}')
    DEFER_COUNT=$(grep -oE 'x[0-9]+' <<<"$DEFERRED" | tr -d x | awk '{s+=$1} END{print s+0}')
    if [ "$DEFER_COUNT" -ge 30 ]; then
        warn "${w}: odracza joby przez wiekszosc ostatniej godziny (${DEFERRED% })"
    elif [ "$DEFER_COUNT" -gt 0 ]; then
        info "${w}: chwilowe odroczenia w ostatniej godzinie (${DEFERRED% })"
    else
        ok "${w}: brak odroczen w ostatniej godzinie"
    fi
done

# Query the configured PostgreSQL database through the backend container; never fetch provider catalogs here.
hdr "Modele LLM"
MODEL_WARNINGS=$(nas_ssh "D='${NAS_DOCKER}'; [ -x \"\$D\" ] || D=docker; \$D exec lenie-ai-server /app/.venv/bin/python -c '
from library.db.engine import get_session
from library.llm_catalog_monitor import alerts
with get_session() as session:
    for alert in alerts(session):
        if alert[\"kind\"] in (\"retiring\", \"missing\"):
            print(alert[\"kind\"], alert[\"provider\"], alert[\"model_id\"], alert.get(\"deprecation_date\", \"\"))
'" 2>/dev/null)
if [ "$?" -ne 0 ]; then
    warn "Nie udało się sprawdzić modeli LLM w bazie"
elif [ -n "$MODEL_WARNINGS" ]; then
    while IFS= read -r model_warning; do
        warn "Model LLM wymaga uwagi: ${model_warning}"
    done <<<"$MODEL_WARNINGS"
else
    ok "Brak wycofywanych lub brakujących modeli LLM"
fi

# --- Logi backendu (opcjonalnie) ---
if [ "$DO_LOGS" = true ] && nas_ssh 'echo ok' >/dev/null 2>&1; then
    hdr "Ostatnie logi backendu"
    nas_ssh "D='${NAS_DOCKER}'; [ -x \"\$D\" ] || D=docker; \$D logs --tail 40 lenie-ai-server 2>&1" \
        2>/dev/null | sed 's/^/  /'
fi
fi   # DO_SSH

# ---------------------------------------------------------------------------
hdr "Podsumowanie"
# ---------------------------------------------------------------------------
if [ "$CRIT_COUNT" -eq 0 ] && [ "$WARN_COUNT" -eq 0 ]; then
    echo -e "  ${GREEN}NAS zdrowy - brak ostrzezen.${NC}"
    RC=0
elif [ "$CRIT_COUNT" -eq 0 ]; then
    echo -e "  ${YELLOW}${WARN_COUNT} ostrzezenie/a - warto zerknac, ale nic krytycznego.${NC}"
    RC=1
else
    echo -e "  ${RED}${CRIT_COUNT} problem(y) krytyczne, ${WARN_COUNT} ostrzezenie/a.${NC}"
    RC=2
fi
for n in "${NOTES[@]:-}"; do [ -n "$n" ] && echo "    - $n"; done

if [ "$RC" -ge 1 ]; then
    echo
    echo -e "  ${DIM}Dalej: QTS panel  http://${NAS_HOST}:8080  > System Logs / Resource Monitor${NC}"
    echo -e "  ${DIM}      historia CPU/RAM/swap i zdarzenia sprzed ostatniego restartu.${NC}"
fi

if [ "$DO_JSON" = true ]; then
    echo
    echo "{\"reachable\":true,\"uptime_s\":${UP_S:-0},\"backend_version\":\"${BACKEND_VER:-}\",\"warn\":${WARN_COUNT},\"crit\":${CRIT_COUNT},\"rc\":${RC}}"
fi

exit "$RC"
