#!/bin/bash
# Step timing for nas-deploy.sh (sourced, not run on its own): docs/CICD/deploy-metrics.md.
# One JSON line per step in <agent-tasks>/logs/deploy-steps.jsonl, next to the wait log
# (LENIE_AGENT_TASKS_DIR overrides; no directory = nothing is written).
# A write problem never stops a deploy.

# Milliseconds since the epoch. EPOCHREALTIME (bash 5) also works on macOS, where `date` has no %N.
timing_now() {
    if [ -n "${EPOCHREALTIME:-}" ]; then
        local t="${EPOCHREALTIME//[!0-9]/}"
        echo "${t%???}"
    else
        echo "$(date +%s)000"
    fi
}

TIMING_T0=$(timing_now)
TIMING_RUN="$(( TIMING_T0 / 1000 ))-$$"
TIMING_TARGET="prod"
TIMING_STEP=""
TIMING_STEP_SERVICE=""
TIMING_STEP_T0=""
TIMING_FILE=""
TIMING_BRANCH=$(git -C "$PROJECT_ROOT" rev-parse --abbrev-ref HEAD 2>/dev/null || true)
TIMING_COMMIT=$(git -C "$PROJECT_ROOT" rev-parse --short HEAD 2>/dev/null || true)

timing_file() {
    local dir="${LENIE_AGENT_TASKS_DIR:-}" common
    if [ -z "$dir" ]; then
        common=$(git -C "$PROJECT_ROOT" rev-parse --path-format=absolute --git-common-dir 2>/dev/null) || return 0
        dir="$(dirname "$(dirname "$common")")/agent-tasks"
    fi
    if [ -d "$dir" ]; then echo "$dir/logs/deploy-steps.jsonl"; fi
}

timing_clean() { printf '%s' "$1" | tr -cd 'A-Za-z0-9._/ -' | cut -c1-100; }

timing_record() { # step, service, start in ms, true|false
    local now
    now=$(timing_now)
    [ -n "$TIMING_FILE" ] || TIMING_FILE=$(timing_file)
    [ -n "$TIMING_FILE" ] || return 0
    {
        mkdir -p "$(dirname "$TIMING_FILE")" &&
        printf '{"epoch":%s,"run":"%s","target":"%s","branch":"%s","commit":"%s","step":"%s","service":"%s","ms":%s,"ok":%s}\n' \
            "$(( now / 1000 ))" "$TIMING_RUN" "$TIMING_TARGET" \
            "$(timing_clean "$TIMING_BRANCH")" "$(timing_clean "$TIMING_COMMIT")" \
            "$1" "$(timing_clean "$2")" "$(( now - $3 ))" "$4" >> "$TIMING_FILE"
    } 2>/dev/null || true
}

# step NAME SERVICE command... - runs the command and records how long it took.
# The command is not wrapped in a condition here, so `set -e` behaves as without step();
# a step that ends the script is recorded by timing_finish.
step() {
    local name="$1" service="$2" rc
    shift 2
    TIMING_STEP="$name"; TIMING_STEP_SERVICE="$service"; TIMING_STEP_T0=$(timing_now)
    "$@"
    rc=$?
    timing_record "$name" "$service" "$TIMING_STEP_T0" "$([ "$rc" -eq 0 ] && echo true || echo false)"
    TIMING_STEP=""
    return "$rc"
}

# Called from the EXIT trap: the interrupted step, then the whole deploy.
timing_finish() { # exit code
    local ok
    ok=$([ "$1" -eq 0 ] && echo true || echo false)
    if [ -n "$TIMING_STEP" ]; then
        timing_record "$TIMING_STEP" "$TIMING_STEP_SERVICE" "$TIMING_STEP_T0" false
        TIMING_STEP=""
    fi
    timing_record total "${SERVICES# }" "$TIMING_T0" "$ok"
}
