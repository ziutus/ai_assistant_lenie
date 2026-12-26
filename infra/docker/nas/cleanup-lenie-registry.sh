#!/bin/sh
# Weekly garbage collection of the NAS image registry, run on the NAS from crontab.
# Installation: docs/deployment/nas/registry-cleanup.md
#
# Deletes untagged manifests and their layers. Holds the deploy lock, refuses to
# run when a tag points to a multi-architecture index (registry 2.8 would delete
# its child manifests), and checks every tag afterwards.
#
# --dry-run lists what would be removed and changes nothing.
# POSIX sh / BusyBox only: no bashisms.
set -eu

COMPOSE_DIR="${COMPOSE_DIR:-/share/Container/lenie-compose}"
REGISTRY_CONTAINER="${REGISTRY_CONTAINER:-lenie-registry}"
REGISTRY_URL="${REGISTRY_URL:-http://127.0.0.1:5005}"
LOG="${LOG:-/share/Container/lenie-backups/registry-cleanup.log}"
DOCKER="${DOCKER:-/share/CACHEDEV2_DATA/.qpkg/container-station/bin/docker}"
CONFIG=/etc/docker/registry/config.yml
LOCK="$COMPOSE_DIR/.nas-deploy.lock"

DRY=""
[ "${1:-}" = "--dry-run" ] && DRY="--dry-run"

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*" | tee -a "$LOG"; }

ACCEPT="application/vnd.docker.distribution.manifest.v2+json,application/vnd.oci.image.manifest.v1+json,application/vnd.docker.distribution.manifest.list.v2+json,application/vnd.oci.image.index.v1+json"

# Prints "repo tag" for every tag in the registry.
tags() {
    curl -fsS "$REGISTRY_URL/v2/_catalog?n=1000" | sed 's/.*\[//; s/\].*//; s/"//g' | tr ',' '\n' | while read -r repo; do
        [ -n "$repo" ] || continue
        curl -sS "$REGISTRY_URL/v2/$repo/tags/list" | grep -o '"tags":\[[^]]*\]' | sed 's/.*\[//; s/\].*//; s/"//g' |
            tr ',' '\n' | while read -r tag; do
                [ -n "$tag" ] && echo "$repo $tag"
            done
    done
}

# Fails on an index, a missing manifest or a missing blob.
check_tags() {
    echo "$TAGS" | while read -r repo tag; do
        manifest=$(curl -fsS -H "Accept: $ACCEPT" "$REGISTRY_URL/v2/$repo/manifests/$tag") ||
            { log "ERROR no manifest $repo:$tag"; exit 1; }
        case "$manifest" in
            *'"manifests"'*) log "ERROR $repo:$tag is a multi-architecture index"; exit 1 ;;
        esac
        for digest in $(echo "$manifest" | grep -o 'sha256:[0-9a-f]\{64\}'); do
            curl -fsSI "$REGISTRY_URL/v2/$repo/blobs/$digest" >/dev/null ||
                { log "ERROR missing blob in $repo:$tag"; exit 1; }
        done
    done
}

mkdir "$LOCK" 2>/dev/null || { log "SKIP deploy lock is held"; exit 0; }
trap 'rm -rf "$LOCK"' EXIT
trap 'exit 1' HUP INT TERM
echo "registry-cleanup $(date '+%Y-%m-%d %H:%M:%S')" > "$LOCK/owner"

TAGS=$(tags)
[ -n "$TAGS" ] || { log "ERROR no tags found"; exit 1; }
check_tags

if [ -n "$DRY" ]; then
    out=$("$DOCKER" exec "$REGISTRY_CONTAINER" registry garbage-collect --dry-run --delete-untagged "$CONFIG" 2>&1)
    log "DRY-RUN $(echo "$TAGS" | wc -l) tags OK; $(echo "$out" | grep -c 'eligible for deletion') blobs and manifests eligible for deletion"
    exit 0
fi

"$DOCKER" exec "$REGISTRY_CONTAINER" registry garbage-collect --delete-untagged "$CONFIG" >/dev/null 2>&1 ||
    { log "ERROR garbage-collect failed"; exit 1; }
# The running registry caches blob descriptors; restart so pushes re-upload removed layers.
"$DOCKER" restart "$REGISTRY_CONTAINER" >/dev/null
sleep 10
check_tags
log "OK $(echo "$TAGS" | wc -l) tags verified"
