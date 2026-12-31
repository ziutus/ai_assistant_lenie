#!/bin/bash
# ============================================================================
# Dziennik oczekiwan agentow: na co czekaja i jak dlugo (do usprawniania procesu).
#
#   agent-log.sh blocked --reason=ci --detail="PR 123, CodeQL"   # zaczynam czekac
#   agent-log.sh resumed --reason=ci                             # juz nie czekam
#   agent-log.sh --report [--days=7]                             # podsumowanie
#
# Czekanie konczy `resumed`, kolejny `deploy_start` tego brancha albo scalenie
# jego PR: --report dopisuje wtedy `resumed` z godzina scalenia (przez gh; bez gh
# pomija). Wiszace ponad 48 h to osobna lista - zapewne ktos nie zapisal konca.
#
# Przyczyny (--reason): deploy_lock, overwrite_conflict, preflight, user_test
# (te cztery zapisuje nas-deploy.sh), queue (celowo czekam na swoja kolej, zeby
# nie mieszac pracy agentow), tests (lokalny przebieg testow), ci,
# user_approval, not_home, other.
# Opcje: --detail="..." --task=PLIK --branch=NAZWA --agent=claude|codex|user
#
# Zapis: <katalog agent-tasks>/logs/waits.jsonl - wspolny dla wszystkich worktree
# (obok glownego checkoutu); inny katalog: LENIE_AGENT_TASKS_DIR. Brak katalogu
# agent-tasks = nic nie zapisujemy. Bez sekretow w --detail.
# ============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

tasks_dir() {
    if [ -n "${LENIE_AGENT_TASKS_DIR:-}" ]; then echo "$LENIE_AGENT_TASKS_DIR"; return; fi
    local common
    common=$(git -C "$SCRIPT_DIR" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || return 0
    echo "$(dirname "$(dirname "$common")")/agent-tasks"
}

# Do JSON trafia tylko tekst bez znakow sterujacych, cudzyslowow i backslashy.
clean() {
    printf '%s' "$1" | tr '\r\n\t"\\' "   '/" | tr -d '\000-\037' | cut -c1-300
}

detect_agent() {
    if [ -n "${LENIE_AGENT_NAME:-}" ]; then echo "$LENIE_AGENT_NAME"
    elif [ -n "${CLAUDECODE:-}" ]; then echo "claude"
    elif [ -n "${CODEX_THREAD_ID:-}${CODEX_SANDBOX:-}" ]; then echo "codex"
    else echo "user"; fi
}

current_branch() {
    local br
    br=$(git -C "$SCRIPT_DIR" rev-parse --abbrev-ref HEAD 2>/dev/null || echo unknown)
    if [ "$br" = "HEAD" ]; then br="detached-$(git -C "$SCRIPT_DIR" rev-parse --short HEAD 2>/dev/null)"; fi
    echo "$br"
}

# Scalony PR konczy czekanie na test, zgode i CI jego brancha.
close_merged() {
    local file="$1" open merged branch reason start at
    open=$(waits "$file" 0 open)
    [ -n "$open" ] || return 0
    merged=$(cd "$SCRIPT_DIR" && gh pr list --state merged --limit 200 --json headRefName,mergedAt \
        --jq '.[] | "\(.headRefName)\t\(.mergedAt | fromdate)"' 2>/dev/null | tr -d '\r') || return 0
    while IFS=$'\t' read -r branch reason start; do
        case "$reason" in user_test|user_approval|ci) ;; *) continue ;; esac
        # Najwczesniejsze scalenie po rozpoczeciu czekania (nazwy branchy wracaja).
        at=$(printf '%s\n' "$merged" | awk -F'\t' -v b="$branch" -v s="$start" \
            '$1 == b && $2 >= s && (min == "" || $2 < min) { min = $2 } END { print min }')
        [ -n "$at" ] || continue
        write_event "$file" "$at" agent-log "$branch" "" resumed "$reason" "PR scalony"
    done <<< "$open"
}

write_event() { # file epoch agent branch task event reason detail
    printf '{"ts":"%s","epoch":%s,"agent":"%s","branch":"%s","task":"%s","event":"%s","reason":"%s","detail":"%s"}\n' \
        "$(date -d "@$2" +%Y-%m-%dT%H:%M:%S%z)" "$2" \
        "$(clean "$3")" "$(clean "$4")" "$(clean "$5")" "$6" "$(clean "$7")" "$(clean "$8")" \
        >> "$1"
}

report() {
    local file="$1" days="$2"
    if [ ! -f "$file" ]; then echo "Brak dziennika: $file"; return 0; fi
    close_merged "$file"
    echo "Dziennik: $file$([ "$days" -gt 0 ] && echo " (ostatnie ${days} dni)")"
    waits "$file" "$days" report
}

# mode=report: tabela; mode=open: niezamkniete czekania jako "branch TAB przyczyna TAB start".
waits() {
    local file="$1" days="$2" mode="$3" since=0
    if [ "$days" -gt 0 ]; then since=$(( $(date +%s) - days * 86400 )); fi
    # Czekanie trwa od pierwszego `blocked` (branch + przyczyna) do zamkniecia:
    # `resumed` z ta przyczyna, `acquired` (deploy_lock, preflight) albo
    # `deploy_start` (overwrite_conflict, queue, user_test, user_approval).
    # Kolejne `blocked` to nieudane proby. Sortowanie po epoch, bo `resumed` po
    # scaleniu PR jest dopisywane z data wsteczna.
    LC_ALL=C sort -s -t, -k2.9n,2 "$file" | awk -v since="$since" -v now="$(date +%s)" -v mode="$mode" '
    function field(name,   re) {
        re = "\"" name "\":\"[^\"]*\""
        if (!match($0, re)) return ""
        return substr($0, RSTART + length(name) + 4, RLENGTH - length(name) - 5)
    }
    function dur(s) {
        if (s < 60) return s " s"
        if (s < 3600) return sprintf("%d min", s / 60)
        return sprintf("%d h %02d min", s / 3600, (s % 3600) / 60)
    }
    function add(r, d, what,   i) {
        n[r]++; total[r] += d; v[r, n[r]] = d
        if (n[r] == 1 || d > max[r]) { max[r] = d; worst[r] = what }
    }
    function finish(b, r,   k) {
        k = b SUBSEP r
        if (!(k in start)) return
        if (start[k] >= since) add(r, t - start[k], b ", proby: " tries[k] (info[k] != "" ? ", " info[k] : ""))
        delete start[k]; delete tries[k]; delete info[k]
    }
    {
        if (!match($0, /"epoch":[0-9]+/)) next
        t = substr($0, RSTART + 8, RLENGTH - 8) + 0
        e = field("event"); b = field("branch"); r = field("reason")
        if (e == "blocked") {
            k = b SUBSEP r
            if (!(k in start)) { start[k] = t; info[k] = field("detail") }
            tries[k]++
        }
        else if (e == "resumed") finish(b, r)
        else if (e == "acquired") { finish(b, "deploy_lock"); finish(b, "preflight") }
        else if (e == "deploy_start") { finish(b, "overwrite_conflict"); finish(b, "queue"); finish(b, "user_test"); finish(b, "user_approval"); dstart[b] = t }
        else if (e == "deploy_end" && (b in dstart)) {
            if (dstart[b] >= since) add("(wdrozenie " r ")", t - dstart[b], b)
            delete dstart[b]
        }
    }
    END {
        if (mode == "open") {
            for (k in start) { split(k, p, SUBSEP); print p[1] "\t" p[2] "\t" start[k] }
            exit
        }
        printf "\n%-24s %5s %14s %14s %14s\n", "przyczyna", "ile", "razem", "mediana", "najdluzej"
        for (r in n) {
            for (i = 2; i <= n[r]; i++) {
                x = v[r, i]
                for (j = i - 1; j >= 1 && v[r, j] > x; j--) v[r, j + 1] = v[r, j]
                v[r, j + 1] = x
            }
            m = n[r]
            med = (m % 2) ? v[r, (m + 1) / 2] : int((v[r, m / 2] + v[r, m / 2 + 1]) / 2)
            printf "%-24s %5d %14s %14s %14s\n", r, m, dur(total[r]), dur(med), dur(max[r])
        }
        print "\nNajdluzsze przypadki:"
        for (r in n) print "  " r ": " dur(max[r]) " - " worst[r]
        print "\nNadal czekaja:"
        for (k in start) {
            split(k, p, SUBSEP)
            line = "  " p[1] ": " p[2] " od " dur(now - start[k]) (info[k] != "" ? " - " info[k] : "")
            if (now - start[k] > 172800) old[++stale] = line
            else { print line; open++ }
        }
        if (!open) print "  (nikt)"
        if (stale) {
            print "\nNiezamkniete od ponad 48 h (zamknij: resumed --reason=... --branch=...):"
            for (i = 1; i <= stale; i++) print old[i]
        }
    }'
}

EVENT=""; REASON=""; DETAIL=""; TASK=""; BRANCH=""; AGENT=""; REPORT="false"; DAYS=0
while [ $# -gt 0 ]; do
    case "$1" in
        blocked|resumed|acquired|deploy_start|deploy_end) EVENT="$1" ;;
        --report)   REPORT="true" ;;
        --days=*)   DAYS="${1#--days=}" ;;
        --reason=*) REASON="${1#--reason=}" ;;
        --detail=*) DETAIL="${1#--detail=}" ;;
        --task=*)   TASK="${1#--task=}" ;;
        --branch=*) BRANCH="${1#--branch=}" ;;
        --agent=*)  AGENT="${1#--agent=}" ;;
        --help|-h)  sed -n 2,22p "${BASH_SOURCE[0]}"; exit 0 ;;
        *) echo "Nieznany argument: $1 (--help)" >&2; exit 2 ;;
    esac
    shift
done

DIR="$(tasks_dir)"
if [ "$REPORT" = "true" ]; then
    [[ "$DAYS" =~ ^[0-9]+$ ]] || { echo "--days wymaga liczby" >&2; exit 2; }
    report "$DIR/logs/waits.jsonl" "$DAYS"
    exit 0
fi

[ -n "$EVENT" ] || { echo "Podaj zdarzenie (blocked/resumed) albo --report" >&2; exit 2; }
case "$EVENT" in
    blocked|resumed) [ -n "$REASON" ] || { echo "$EVENT wymaga --reason=..." >&2; exit 2; } ;;
esac
if [ -z "$DIR" ] || [ ! -d "$DIR" ]; then
    echo "Brak katalogu agent-tasks (${DIR:-?}) - nie zapisano" >&2
    exit 0
fi
mkdir -p "$DIR/logs"
write_event "$DIR/logs/waits.jsonl" "$(date +%s)" "${AGENT:-$(detect_agent)}" \
    "${BRANCH:-$(current_branch)}" "$TASK" "$EVENT" "$REASON" "$DETAIL"
