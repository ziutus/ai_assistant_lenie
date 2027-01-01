#!/usr/bin/env bash
# Exercises pull-images.sh with a stub docker.
set -u
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
new=$(printf 'a%.0s' $(seq 40)); old=$(printf 'b%.0s' $(seq 40))
cat > "$tmp/docker" <<STUB
#!/bin/sh
echo "\$*" >> "$tmp/calls"
case "\$1" in
  pull) case "\$3" in */lenie-mcp:*) exit 0 ;; *) exit 1 ;; esac ;;
  images) printf '%s\n%s\n' "$new" "$old" ;;
esac
STUB
chmod +x "$tmp/docker"
mkdir "$tmp/requests"; : > "$tmp/mdstat"
run() { HOOK_DIR="$tmp" DOCKER="$tmp/docker" DEPLOY_LOCK="$tmp/lock" MDSTAT="$tmp/mdstat" sh "$DIR/pull-images.sh" >/dev/null; }
fails=0
check() { if eval "$2"; then echo "PASS $1"; else echo "FAIL $1"; fails=$((fails + 1)); fi; }

touch "$tmp/requests/$new"; mkdir "$tmp/lock"; run
check "waits while a deploy holds the lock" '[ -f "$tmp/requests/$new" ] && [ ! -f "$tmp/calls" ]'
rmdir "$tmp/lock"; echo "resync = 5%" > "$tmp/mdstat"; run
check "waits during RAID resync" '[ -f "$tmp/requests/$new" ] && [ ! -f "$tmp/calls" ]'
: > "$tmp/mdstat"; run
check "request is consumed" '[ ! -f "$tmp/requests/$new" ]'
check "pulls the queued commit" 'grep -q "pull -q ghcr.io/ziutus/lenie-mcp:$new" "$tmp/calls"'
check "removes only the older tag" 'grep -q "rmi ghcr.io/ziutus/lenie-mcp:$old" "$tmp/calls" && ! grep -q "rmi .*:$new" "$tmp/calls"'
check "never retags, pushes or restarts" '! grep -qE "^(tag|push|compose|run|restart)" "$tmp/calls"'
check "lock is released" '[ ! -d "$tmp/.pull.lock" ]'
[ "$fails" -eq 0 ] && echo OK || { echo "$fails failed"; exit 1; }
