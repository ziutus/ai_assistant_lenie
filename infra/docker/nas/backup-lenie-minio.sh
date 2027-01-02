#!/bin/sh
# Daily backup of the Lenie MinIO data, run on the NAS from crontab.
# Installation and restore: docs/deployment/nas/database-backup.md
#
# Copies the whole MinIO data directory to another volume (other disks) as a dated
# snapshot; unchanged files are hard links to the previous one. Keeps KEEP_DAILY /
# KEEP_WEEKLY snapshots. Old ones are removed only after a new one succeeded.
#
# POSIX sh / BusyBox only: no bashisms.
set -eu
umask 077

VOLUME="${VOLUME:-/share/CACHEDEV1_DATA}"
BACKUP_DIR="${BACKUP_DIR:-$VOLUME/lenie-backups/minio}"
MINIO_CONTAINER="${MINIO_CONTAINER:-lenie-minio}"
KEEP_DAILY="${KEEP_DAILY:-7}"
KEEP_WEEKLY="${KEEP_WEEKLY:-4}"
DOCKER="${DOCKER:-/share/CACHEDEV2_DATA/.qpkg/container-station/bin/docker}"

LOG="$BACKUP_DIR/backup.log"
LOCK="$BACKUP_DIR/.lock"
STAMP=$(date +%Y%m%d-%H%M%S)

# Without the volume the path would be created on the NAS ramdisk.
grep -q " $VOLUME " /proc/mounts || { echo "volume $VOLUME is not mounted" >&2; exit 1; }
mkdir -p "$BACKUP_DIR/daily" "$BACKUP_DIR/weekly"

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >> "$LOG"; }

if ! mkdir "$LOCK" 2>/dev/null; then
    # A lock left by a reboot must not stop backups forever.
    if [ -n "$(find "$LOCK" -maxdepth 0 -mmin +180 2>/dev/null)" ]; then
        log "WARN removing stale lock"
    else
        log "ERROR another backup is running"
        exit 1
    fi
fi

PART="$BACKUP_DIR/.part"
cleanup() {
    rc=$?
    rm -rf "$PART"
    rmdir "$LOCK" 2>/dev/null || true
    [ "$rc" -eq 0 ] || log "ERROR backup failed rc=$rc"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

SOURCE=$("$DOCKER" inspect "$MINIO_CONTAINER" --format '{{range .Mounts}}{{if eq .Destination "/data"}}{{.Source}}{{end}}{{end}}')
# An empty or wrong source must never push good snapshots out of the rotation.
[ -n "$SOURCE" ] && [ -d "$SOURCE/.minio.sys" ] || { log "ERROR no MinIO data in '$SOURCE'"; exit 1; }

newest() { ls -1d "$BACKUP_DIR/daily"/20* 2>/dev/null | sort -r | head -1; }
PREVIOUS=$(newest)

rm -rf "$PART"
rc=0
rsync -a ${PREVIOUS:+--link-dest="$PREVIOUS"} "$SOURCE"/ "$PART"/ || rc=$?
# 24 = a file vanished while copying, normal for a running server.
[ "$rc" -eq 0 ] || [ "$rc" -eq 24 ] || exit "$rc"
mv "$PART" "$BACKUP_DIR/daily/$STAMP"

if [ "$(date +%u)" = "7" ]; then
    cp -al "$BACKUP_DIR/daily/$STAMP" "$BACKUP_DIR/weekly/$STAMP"
fi

# Names are timestamps, so reverse name order is newest first.
rotate() {
    ls -1d "$1"/20* 2>/dev/null | sort -r | tail -n +$(($2 + 1)) | while read -r old; do
        rm -rf "$old"
    done
}
rotate "$BACKUP_DIR/daily" "$KEEP_DAILY"
rotate "$BACKUP_DIR/weekly" "$KEEP_WEEKLY"

touch "$BACKUP_DIR/last-ok"
log "OK $BACKUP_DIR/daily/$STAMP $(find "$BACKUP_DIR/daily/$STAMP" -type f | wc -l) files"
