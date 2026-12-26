#!/bin/sh
# Runs from cron on the NAS host: pre-pull GHCR images for commits queued by the
# hook. Only fills the Docker image cache - nothing is retagged, pushed to the
# NAS registry or restarted, so a deployed stack is never changed.
HOOK_DIR="${HOOK_DIR:-$(cd "$(dirname "$0")" && pwd)}"
DOCKER="${DOCKER:-/share/CACHEDEV2_DATA/.qpkg/container-station/bin/docker}"
DEPLOY_LOCK="${DEPLOY_LOCK:-/share/Container/lenie-compose/.nas-deploy.lock}"
MDSTAT="${MDSTAT:-/proc/mdstat}"
REPO="ghcr.io/ziutus"
IMAGES="lenie-ai-server lenie-ai-document-worker lenie-ai-frontend lenie-ner-service lenie-mcp lenie-whatsapp-bridge"

say() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*"; }

[ -n "$(ls "$HOOK_DIR/requests" 2>/dev/null)" ] || exit 0
# A deploy or a RAID rebuild already loads the disks: keep the request for later.
[ ! -d "$DEPLOY_LOCK" ] || exit 0
! grep -qiE 'recovery|resync|reshape' "$MDSTAT" 2>/dev/null || exit 0
mkdir "$HOOK_DIR/.pull.lock" 2>/dev/null || exit 0
trap 'rmdir "$HOOK_DIR/.pull.lock"' EXIT
trap 'exit 130' INT TERM

for request in "$HOOK_DIR"/requests/*; do
    commit=$(basename "$request")
    case "$commit" in *[!0-9a-f]*) rm -f "$request"; continue ;; esac
    [ "${#commit}" -eq 40 ] || { rm -f "$request"; continue; }
    for image in $IMAGES; do
        # A commit has images only for the services it changed.
        "$DOCKER" pull -q "$REPO/$image:$commit" >/dev/null 2>&1 || continue
        say "pulled $image:$commit"
        # Keep one pre-pulled version per image.
        "$DOCKER" images --format '{{.Tag}}' "$REPO/$image" | while read -r tag; do
            [ "$tag" = "$commit" ] || [ "$tag" = "<none>" ] || "$DOCKER" rmi "$REPO/$image:$tag" >/dev/null 2>&1
        done
    done
    rm -f "$request"
    say "done $commit"
done
