#!/bin/sh
# Daily PostgreSQL backup of the Lenie database, run on the NAS from crontab.
# Installation and restore: docs/deployment/nas/database-backup.md
#
# Writes $BACKUP_DIR/daily/lenie-ai-<stamp>.dump (custom format) plus the roles
# (globals-<stamp>.sql) on a volume on other disks than the database, copies Sunday's dump to weekly/, and keeps KEEP_DAILY /
# KEEP_WEEKLY files. Old files are removed only after a new dump passed the check.
#
# POSIX sh / BusyBox only: no bashisms.
set -eu
umask 077

VOLUME="${VOLUME:-/share/CACHEDEV1_DATA}"
BACKUP_DIR="${BACKUP_DIR:-$VOLUME/lenie-backups/db}"
DB_CONTAINER="${DB_CONTAINER:-lenie-ai-db}"
DB_NAME="${DB_NAME:-lenie-ai}"
LEDGER_DB="${LEDGER_DB:-lenie-costs}"
DB_USER="${DB_USER:-postgres}"
KEEP_DAILY="${KEEP_DAILY:-7}"
KEEP_WEEKLY="${KEEP_WEEKLY:-4}"
DOCKER="${DOCKER:-/share/CACHEDEV2_DATA/.qpkg/container-station/bin/docker}"

LOG="$BACKUP_DIR/backup.log"
LOCK="$BACKUP_DIR/.lock"
STAMP=$(date +%Y%m%d-%H%M)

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

DUMP="$BACKUP_DIR/daily/$DB_NAME-$STAMP.dump"
GLOBALS="$BACKUP_DIR/daily/globals-$STAMP.sql"

cleanup() {
    rc=$?
    rm -f "$DUMP.part" "$GLOBALS.part" "${LEDGER_DUMP:-}.part"
    rmdir "$LOCK" 2>/dev/null || true
    [ "$rc" -eq 0 ] || log "ERROR backup failed rc=$rc"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

"$DOCKER" exec "$DB_CONTAINER" pg_dump -U "$DB_USER" -Fc "$DB_NAME" > "$DUMP.part"
# Reading the table of contents catches an empty or truncated header; a full
# restore test is a manual step described in the runbook.
"$DOCKER" exec -i "$DB_CONTAINER" pg_restore -l < "$DUMP.part" > /dev/null
"$DOCKER" exec "$DB_CONTAINER" pg_dumpall -U "$DB_USER" --globals-only > "$GLOBALS.part"
mv "$DUMP.part" "$DUMP"

# The shared cost ledger (ADR-043) keeps history that exists nowhere else once a slot database is dropped.
LEDGER_DUMP="$BACKUP_DIR/daily/$LEDGER_DB-$STAMP.dump"
if "$DOCKER" exec "$DB_CONTAINER" psql -U "$DB_USER" -d postgres -Atc \
        "SELECT 1 FROM pg_database WHERE datname = '$LEDGER_DB'" | grep -q 1; then
    "$DOCKER" exec "$DB_CONTAINER" pg_dump -U "$DB_USER" -Fc "$LEDGER_DB" > "$LEDGER_DUMP.part"
    "$DOCKER" exec -i "$DB_CONTAINER" pg_restore -l < "$LEDGER_DUMP.part" > /dev/null
    mv "$LEDGER_DUMP.part" "$LEDGER_DUMP"
fi
mv "$GLOBALS.part" "$GLOBALS"

if [ "$(date +%u)" = "7" ]; then
    cp "$DUMP" "$BACKUP_DIR/weekly/"
    cp "$GLOBALS" "$BACKUP_DIR/weekly/"
    [ ! -f "$LEDGER_DUMP" ] || cp "$LEDGER_DUMP" "$BACKUP_DIR/weekly/"
fi

# Names carry the timestamp, so reverse name order is newest first.
rotate() {
    ls -1 "$1"/$2 2>/dev/null | sort -r | tail -n +$(($3 + 1)) | while read -r old; do
        rm -f "$old"
    done
}
rotate "$BACKUP_DIR/daily" "$DB_NAME-*.dump" "$KEEP_DAILY"
rotate "$BACKUP_DIR/daily" "globals-*.sql" "$KEEP_DAILY"
rotate "$BACKUP_DIR/daily" "$LEDGER_DB-*.dump" "$KEEP_DAILY"
rotate "$BACKUP_DIR/weekly" "$LEDGER_DB-*.dump" "$KEEP_WEEKLY"
rotate "$BACKUP_DIR/weekly" "$DB_NAME-*.dump" "$KEEP_WEEKLY"
rotate "$BACKUP_DIR/weekly" "globals-*.sql" "$KEEP_WEEKLY"

log "OK $DUMP $(wc -c < "$DUMP") bytes"
