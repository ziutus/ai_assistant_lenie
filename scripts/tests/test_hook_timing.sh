#!/usr/bin/env bash
# Test of scripts/hook-timing.sh on a throwaway repository: bash scripts/tests/test_hook_timing.sh
set -eu
SCRIPT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)/hook-timing.sh"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
export LENIE_AGENT_TASKS_DIR="$TMP/tasks"
unset LENIE_HOOK_TIMED
mkdir -p "$TMP/tasks" "$TMP/repo"
cd "$TMP/repo"
git init -q .
# pre-push stand-in: CRLF like the generated hooks on Windows is covered by the real install.
printf '#!/bin/sh\ncat > stdin.txt\necho "$@" > args.txt\nexit 3\n' > .git/hooks/pre-push
printf '#!/bin/sh\nexit 0\n' > .git/hooks/pre-commit
chmod +x .git/hooks/pre-push .git/hooks/pre-commit

bash "$SCRIPT" install > /dev/null
bash "$SCRIPT" install > /dev/null
[ "$(grep -c '^# lenie-hook-timing' .git/hooks/pre-push)" = 1 ] || { echo "FAIL: wrapped twice"; exit 1; }

code=0; echo "refs line" | .git/hooks/pre-push origin url || code=$?
[ "$code" = 3 ] || { echo "FAIL: exit code $code"; exit 1; }
[ "$(cat stdin.txt)" = "refs line" ] || { echo "FAIL: stdin lost"; exit 1; }
[ "$(cat args.txt)" = "origin url" ] || { echo "FAIL: arguments lost"; exit 1; }
.git/hooks/pre-commit
log="$TMP/tasks/logs/hooks.jsonl"
[ "$(wc -l < "$log")" -eq 2 ] || { echo "FAIL: expected 2 log lines"; exit 1; }
grep -q '"hook":"pre-push","ms":[0-9]*,"code":3}' "$log" || { echo "FAIL: log line"; cat "$log"; exit 1; }
echo OK
