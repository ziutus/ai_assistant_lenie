#!/usr/bin/env bash
# Measures how long the git hooks (pre-commit, pre-push) take.
#
#   hook-timing.sh install                  # wrap the installed hooks of this clone (safe to re-run)
#   hook-timing.sh run HOOK FILE [ARGS...]  # called by the wrapped hook
#
# `install` copies this script into the hooks directory, so every worktree is measured, whatever its branch.
# One line per run goes to <agent-tasks>/logs/hooks.jsonl (LENIE_AGENT_TASKS_DIR overrides the directory);
# no agent-tasks directory = nothing is written. Report: python scripts/dev_metrics.py
# Fields for finding why a run was slow: free RAM at start and end, the number of staged files or pushed commits,
# the time of each scanner (needs `verbose: true` in .pre-commit-config.yaml; the extra output of passed hooks
# is filtered out again) and, on Windows, CPU load and agent processes (hook-load.ps1, hooks-load.jsonl).
# `pre-commit install` overwrites the hooks: run `install` again afterwards (setup-dev-hooks.ps1 does).
# A logging problem must never change the result of the hook.
set -u

MARKER='# lenie-hook-timing'
COPY=lenie-hook-timing.sh
PROBE=lenie-hook-load.ps1

install_wrappers() {
    local dir hook file
    dir=$(git rev-parse --git-path hooks) || return 1
    cp "${BASH_SOURCE[0]}" "$dir/$COPY" || return 1
    cp "$(dirname "${BASH_SOURCE[0]}")/hook-load.ps1" "$dir/$PROBE" || return 1
    for hook in pre-commit pre-push; do
        file="$dir/$hook"
        if [ ! -f "$file" ]; then echo "hook-timing: brak hooka $hook, pomijam" >&2; continue; fi
        if grep -q "^$MARKER" "$file"; then echo "hook-timing: $hook juz mierzony"; continue; fi
        # Right after the shebang; the rest of the file stays as pre-commit generated it.
        {
            head -n 1 "$file"
            echo "$MARKER"
            echo "_t=\"\$(dirname \"\$0\")/$COPY\"; if [ -z \"\${LENIE_HOOK_TIMED:-}\" ] && [ -f \"\$_t\" ]; then exec bash \"\$_t\" run $hook \"\$0\" \"\$@\"; fi"
            tail -n +2 "$file"
        } > "$file.tmp" && cat "$file.tmp" > "$file" && rm -f "$file.tmp" || return 1
        echo "hook-timing: $hook mierzony"
    done
}

clean() {
    printf '%s' "$1" | tr '\r\n\t"\\' "   '/" | tr -d '\000-\037' | cut -c1-200
}

log_dir() {
    local dir common
    dir="${LENIE_AGENT_TASKS_DIR:-}"
    if [ -z "$dir" ]; then
        common=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || return 0
        dir="$(dirname "$(dirname "$common")")/agent-tasks"
    fi
    [ -d "$dir" ] || return 0
    mkdir -p "$dir/logs" 2>/dev/null || return 0
    echo "$dir/logs"
}

free_ram_mb() { # null where /proc/meminfo is missing
    local mb
    mb=$(awk '/^MemAvailable:/ { a = $2 } /^MemFree:/ { f = $2 } END { v = a ? a : f; if (v) printf "%d", v / 1024 }' \
        /proc/meminfo 2>/dev/null)
    echo "${mb:-null}"
}

# Fully detached: git waits for everyone who holds its output, so the probe must hold none.
start_probe() { # run_id log_dir
    local probe log
    probe="$(dirname "${BASH_SOURCE[0]}")/$PROBE"
    [ -f "$probe" ] && command -v powershell.exe >/dev/null 2>&1 || return 0
    log="$2/hooks-load.jsonl"
    if command -v cygpath >/dev/null 2>&1; then probe=$(cygpath -w "$probe"); log=$(cygpath -w "$log"); fi
    ( cd "$2" && exec powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$probe" -Run "$1" -Log "$log" ) </dev/null >/dev/null 2>&1 &
}

staged_files() {
    git diff --cached --name-only 2>/dev/null | wc -l | tr -d ' '
}

pushed_commits() { # file with the pre-push lines "local_ref local_sha remote_ref remote_sha"
    local total=0 sha remote n
    while read -r _ sha _ remote; do
        case "$sha" in *[!0]*) ;; *) continue ;; esac   # deleted branch
        case "$remote" in *[!0]*) ;; *) remote=origin/main ;; esac   # new branch
        n=$(git rev-list --count "$remote..$sha" 2>/dev/null) && total=$((total + n))
    done < "$1"
    echo "$total"
}

# Passes the output of pre-commit through without the verbose part of passed and skipped hooks,
# and writes "hook-id seconds" lines to $1.
filter_output() {
    awk -v times="$1" '
        { plain = $0; gsub(/\033\[[0-9;]*m/, "", plain); sub(/\r$/, "", plain) }
        plain ~ /\.\.\..*(Passed|Failed|Skipped)$/ { quiet = (plain !~ /Failed$/); print; fflush(); next }
        plain ~ /^- hook id: / { id = substr(plain, 12) }
        plain ~ /^- duration: / && id != "" { print id, substr(plain, 13) + 0 >> times }
        !quiet || plain ~ /^\[(INFO|WARNING|ERROR)\]/ { print; fflush() }
    '
}

run_hook() {
    local hook="$1" file="$2" start code logs run ram items=null tmp scanners branch agent
    shift 2
    logs=$(log_dir)
    tmp=$(mktemp -d 2>/dev/null) || tmp=""
    if [ -z "$logs" ] || [ -z "$tmp" ]; then
        [ -n "$tmp" ] && rm -rf "$tmp"
        LENIE_HOOK_TIMED=1 exec "$file" "$@"
    fi
    run="$(date +%s%N)-$$"
    ram=$(free_ram_mb)
    # pre-push gets the refs on stdin: keep a copy to count the commits, and give the same to the hook.
    if [ "$hook" = pre-push ]; then cat > "$tmp/stdin"; items=$(pushed_commits "$tmp/stdin"); else items=$(staged_files); fi
    start_probe "$run" "$logs"
    if [ -t 1 ]; then export PRE_COMMIT_COLOR="${PRE_COMMIT_COLOR:-always}"; fi
    start=$(date +%s%3N)
    if [ "$hook" = pre-push ]; then
        LENIE_HOOK_TIMED=1 "$file" "$@" < "$tmp/stdin" | filter_output "$tmp/times"
    else
        LENIE_HOOK_TIMED=1 "$file" "$@" | filter_output "$tmp/times"
    fi
    code=${PIPESTATUS[0]}
    local ms=$(( $(date +%s%3N) - start ))
    scanners=$(awk '{ printf "%s\"%s\":%s", (NR > 1 ? "," : ""), $1, $2 }' "$tmp/times" 2>/dev/null)
    branch=$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo unknown)
    if [ -n "${LENIE_AGENT_NAME:-}" ]; then agent="$LENIE_AGENT_NAME"
    elif [ -n "${CLAUDECODE:-}" ]; then agent=claude
    elif [ -n "${CODEX_THREAD_ID:-}${CODEX_SANDBOX:-}" ]; then agent=codex
    else agent=user; fi
    printf '{"epoch":%s,"run":"%s","agent":"%s","branch":"%s","hook":"%s","ms":%s,"code":%s,"ram_start_mb":%s,"ram_end_mb":%s,"items":%s,"scanners":{%s}}\n' \
        "$(date +%s)" "$run" "$(clean "$agent")" "$(clean "$branch")" "$hook" "$ms" "$code" \
        "$ram" "$(free_ram_mb)" "${items:-null}" "$scanners" >> "$logs/hooks.jsonl" 2>/dev/null || true
    rm -rf "$tmp"
    return "$code"
}

case "${1:-}" in
    install) install_wrappers ;;
    run) shift; run_hook "$@" ;;
    *) echo "uzycie: hook-timing.sh install | run HOOK FILE [ARGS...]" >&2; exit 2 ;;
esac
