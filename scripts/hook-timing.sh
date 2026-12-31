#!/usr/bin/env bash
# Measures how long the git hooks (pre-commit, pre-push) take.
#
#   hook-timing.sh install                  # wrap the installed hooks of this clone (safe to re-run)
#   hook-timing.sh run HOOK FILE [ARGS...]  # called by the wrapped hook
#
# `install` copies this script into the hooks directory, so every worktree is measured, whatever its branch.
# One line per run goes to <agent-tasks>/logs/hooks.jsonl (LENIE_AGENT_TASKS_DIR overrides the directory);
# no agent-tasks directory = nothing is written. Report: python scripts/dev_metrics.py
# `pre-commit install` overwrites the hooks: run `install` again afterwards (setup-dev-hooks.ps1 does).
# A logging problem must never change the result of the hook.
set -u

MARKER='# lenie-hook-timing'
COPY=lenie-hook-timing.sh

install_wrappers() {
    local dir hook file
    dir=$(git rev-parse --git-path hooks) || return 1
    cp "${BASH_SOURCE[0]}" "$dir/$COPY" || return 1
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

log_run() { # hook milliseconds exit_code
    local dir common branch agent now
    dir="${LENIE_AGENT_TASKS_DIR:-}"
    if [ -z "$dir" ]; then
        common=$(git rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || return 0
        dir="$(dirname "$(dirname "$common")")/agent-tasks"
    fi
    [ -d "$dir" ] || return 0
    mkdir -p "$dir/logs" || return 0
    branch=$(git rev-parse --abbrev-ref HEAD 2>/dev/null || echo unknown)
    if [ -n "${LENIE_AGENT_NAME:-}" ]; then agent="$LENIE_AGENT_NAME"
    elif [ -n "${CLAUDECODE:-}" ]; then agent=claude
    elif [ -n "${CODEX_THREAD_ID:-}${CODEX_SANDBOX:-}" ]; then agent=codex
    else agent=user; fi
    now=$(date +%s)
    printf '{"epoch":%s,"agent":"%s","branch":"%s","hook":"%s","ms":%s,"code":%s}\n' \
        "$now" "$(clean "$agent")" "$(clean "$branch")" "$1" "$2" "$3" >> "$dir/logs/hooks.jsonl"
}

run_hook() {
    local hook="$1" file="$2" start code
    shift 2
    start=$(date +%s%3N)
    LENIE_HOOK_TIMED=1 "$file" "$@"   # stdin is inherited: pre-push reads the refs from it
    code=$?
    log_run "$hook" $(( $(date +%s%3N) - start )) "$code" 2>/dev/null || true
    return "$code"
}

case "${1:-}" in
    install) install_wrappers ;;
    run) shift; run_hook "$@" ;;
    *) echo "uzycie: hook-timing.sh install | run HOOK FILE [ARGS...]" >&2; exit 2 ;;
esac
