#!/usr/bin/env bash
# Install or update the image hook on the NAS (tunnel + receiver + cron job).
# Secrets come from Vault (or the environment) and go to the NAS over ssh stdin:
#   NAS_HOOK_SECRET        shared with the GitHub secret of the same name
#   NAS_HOOK_TUNNEL_TOKEN  token of the Cloudflare tunnel
#
#   ./nas-hook-install.sh             # copy files, start containers, add cron job
#   ./nas-hook-install.sh --status    # containers, pending requests, last log lines
#   ./nas-hook-install.sh --remove    # stop containers and drop the cron job
set -euo pipefail

# Bash started from PowerShell may resolve System32 first: Windows ssh.exe gets NAS paths
# rewritten to C:/Program Files/Git/... and timeout.exe is a different program.
[ -x /usr/bin/ssh ] && PATH="/usr/bin:$PATH"

NAS_HOST="192.168.200.7"
NAS_USER="admin"
NAS_DOCKER="/share/CACHEDEV2_DATA/.qpkg/container-station/bin/docker"
HOOK_DIR="/share/Container/lenie-hook"
CRON_LINE="*/5 * * * * sh ${HOOK_DIR}/pull-images.sh >> ${HOOK_DIR}/pull.log 2>&1"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

die() { echo "ERROR: $*" >&2; exit 1; }
nas_ssh() { ssh -o ConnectTimeout=5 -o BatchMode=yes "${NAS_USER}@${NAS_HOST}" "$@"; }
compose() { nas_ssh "cd ${HOOK_DIR} && ${NAS_DOCKER} compose -f compose.yaml $*"; }

# Environment first, then .env (also the one of the main checkout when in a worktree).
env_value() {
    local key=$1 v="${!1:-}" f common
    if [ -z "$v" ]; then
        common=$(git -C "${PROJECT_ROOT}" rev-parse --path-format=absolute --git-common-dir 2>/dev/null || true)
        for f in "${PROJECT_ROOT}/.env" "${common:+${common}/../.env}"; do
            [ -n "$f" ] && [ -f "$f" ] || continue
            v=$(grep -E "^${key}=" "$f" | tail -1 | cut -d= -f2- | tr -d "\r\"'" || true)
            [ -z "$v" ] || break
        done
    fi
    printf '%s' "$v"
}

secret() {
    local v addr token env_name body
    v=$(env_value "$1")
    if [ -z "$v" ]; then
        addr=$(env_value VAULT_ADDR); addr="${addr:-http://${NAS_HOST}:8210}"
        token=$(env_value VAULT_TOKEN)
        env_name=$(env_value VAULT_ENV); env_name="${env_name:-dev}"
        [ -n "$token" ] || die "no VAULT_TOKEN and $1 is not set"
        body=$(curl -s -m 8 -H "X-Vault-Token: ${token}" "${addr%/}/v1/secret/data/lenie/${env_name}") || die "Vault unreachable"
        v=$(printf '%s' "$body" | sed -n "s/.*\"$1\"[[:space:]]*:[[:space:]]*\"\([^\"]*\)\".*/\1/p" | head -1)
    fi
    [ -n "$v" ] || die "missing $1 (Vault or environment)"
    printf '%s' "$v"
}

case "${1:-}" in
    --status)
        compose ps
        nas_ssh "echo 'pending:'; ls ${HOOK_DIR}/requests; tail -n 10 ${HOOK_DIR}/pull.log 2>/dev/null; true"
        exit 0 ;;
    --remove)
        compose down
        nas_ssh "sed -i '/lenie-hook\/pull-images.sh/d' /etc/config/crontab && crontab /etc/config/crontab"
        echo "Removed. Files stay in ${HOOK_DIR}."
        exit 0 ;;
    "") ;;
    *) die "unknown option: $1" ;;
esac

hook_secret=$(secret NAS_HOOK_SECRET)
tunnel_token=$(secret NAS_HOOK_TUNNEL_TOKEN)

nas_ssh "mkdir -p ${HOOK_DIR}/requests && chown 65534:65534 ${HOOK_DIR}/requests"
for file in server.py compose.yaml pull-images.sh; do
    scp -q "${SCRIPT_DIR}/nas-hook/${file}" "${NAS_USER}@${NAS_HOST}:${HOOK_DIR}/${file}"
done
printf 'NAS_HOOK_SECRET=%s\nNAS_HOOK_TUNNEL_TOKEN=%s\n' "$hook_secret" "$tunnel_token" \
    | nas_ssh "umask 077 && cat > ${HOOK_DIR}/.env"
# server.py is bind-mounted, so recreate to load a new version.
compose up -d --force-recreate
nas_ssh "grep -qF 'lenie-hook/pull-images.sh' /etc/config/crontab || echo '${CRON_LINE}' >> /etc/config/crontab; crontab /etc/config/crontab"
compose ps
