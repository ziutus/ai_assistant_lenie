#!/bin/bash
# Testy agent-log.sh na tymczasowym dzienniku, z atrapa gh.
set -euo pipefail
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TMP=$(mktemp -d)
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/logs" "$TMP/bin"
LOG="$TMP/logs/waits.jsonl"
now=$(date +%s)

event() { # seconds_ago branch event reason
    printf '{"ts":"x","epoch":%s,"agent":"t","branch":"%s","task":"","event":"%s","reason":"%s","detail":""}\n' \
        $(( now - $1 )) "$2" "$3" "$4" >> "$LOG"
}

# Atrapa gh: branch `merged` scalony 1 h temu.
printf '#!/bin/bash\nprintf "merged\\t%s\\n"\n' $(( now - 3600 )) > "$TMP/bin/gh"
chmod +x "$TMP/bin/gh"

event 7200 merged blocked user_test
event 1800 reused blocked user_test
event 7200 deployed blocked user_approval
event 3600 deployed deploy_start ""
event 400000 forgotten blocked user_approval

report() { PATH="$TMP/bin:$PATH" LENIE_AGENT_TASKS_DIR="$TMP" bash "$DIR/agent-log.sh" --report; }
fail() { echo "FAIL: $1"; echo "$out"; exit 1; }

out=$(report)
grep -Eq '^user_test +1 +1 h 00 min' <<< "$out" || fail "scalony PR konczy czekanie w chwili scalenia"
grep -Eq '^user_approval +1 +1 h 00 min' <<< "$out" || fail "deploy_start konczy czekanie na zgode"
open=$(sed -n '/^Nadal czekaja/,/^Niezamkniete/p' <<< "$out")
grep -q 'reused: user_test' <<< "$open" || fail "swieze czekanie zostaje otwarte"
grep -q 'forgotten' <<< "$open" && fail "stare czekanie nie moze byc w 'Nadal czekaja'"
sed -n '/^Niezamkniete/,$p' <<< "$out" | grep -q 'forgotten: user_approval' || fail "stare czekanie na osobnej liscie"
report >/dev/null
[ "$(grep -c '"event":"resumed"' "$LOG")" = "1" ] || fail "ponowny raport nie dopisuje duplikatow"
echo "OK"
