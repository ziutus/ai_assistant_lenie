#!/bin/sh
# Rebuild lenie-template, the copy of production that own-database test slots are cloned from
# (docs/adr/adr-043-nas-test-slots.md). Run on the NAS from crontab.
# Installation: docs/deployment/nas/test-slots.md
#
# POSIX sh / BusyBox only: no bashisms.
set -eu
umask 077

DB_CONTAINER="${DB_CONTAINER:-lenie-ai-db}"
DB_USER="${DB_USER:-postgres}"
SOURCE_DB="${SOURCE_DB:-lenie-ai}"
TEMPLATE_DB="lenie-template"
NEW_DB="lenie-template-new"
COMPOSE_DIR="${COMPOSE_DIR:-/share/Container/lenie-compose}"
LOG="${LOG:-/share/Container/lenie-backups/slot-template.log}"
DOCKER="${DOCKER:-/share/CACHEDEV2_DATA/.qpkg/container-station/bin/docker}"
# A production deploy waits for this lock: pg_dump holds locks that block migrations.
LOCK="$COMPOSE_DIR/.nas-template.lock"
DEPLOY_LOCK="$COMPOSE_DIR/.nas-deploy.lock"
DUMP=/tmp/slot-template.dump

log() { echo "$(date '+%Y-%m-%d %H:%M:%S') $*" >> "$LOG"; }
psql_run() { "$DOCKER" exec "$DB_CONTAINER" psql -U "$DB_USER" -d "$1" -v ON_ERROR_STOP=1 -qAtc "$2"; }

# One build at a time: two would drop each other's half-restored database.
BUILD_LOCK="$COMPOSE_DIR/.nas-template-build.lock"

# A lock left by a reboot must not block deploys or later builds forever.
[ -z "$(find "$BUILD_LOCK" -maxdepth 0 -mmin +180 2>/dev/null)" ] || rmdir "$BUILD_LOCK" 2>/dev/null || true
[ -z "$(find "$LOCK" -maxdepth 0 -mmin +60 2>/dev/null)" ] || rmdir "$LOCK" 2>/dev/null || true
mkdir "$BUILD_LOCK" 2>/dev/null || { log "SKIP another template build is running"; exit 0; }
HOLDS_LOCK=""

cleanup() {
    rc=$?
    "$DOCKER" exec "$DB_CONTAINER" rm -f "$DUMP" 2>/dev/null || true
    [ -z "$HOLDS_LOCK" ] || rmdir "$LOCK" 2>/dev/null || true
    rmdir "$BUILD_LOCK" 2>/dev/null || true
    [ "$rc" -eq 0 ] || log "ERROR template build failed rc=$rc"
}
trap cleanup EXIT
trap 'exit 1' HUP INT TERM

mkdir "$LOCK" 2>/dev/null || { log "SKIP $LOCK exists"; exit 0; }
HOLDS_LOCK=1
# Checked after taking the own lock, so a deploy cannot slip in between.
[ ! -d "$DEPLOY_LOCK" ] || { log "SKIP a deploy is running"; exit 0; }
! grep -q resync /proc/mdstat || { log "SKIP RAID resync"; exit 0; }

"$DOCKER" exec "$DB_CONTAINER" pg_dump -U "$DB_USER" -Fc --exclude-table-data=llm_call_payloads \
    -f "$DUMP" "$SOURCE_DB"
# The dump is done: nothing below locks production, so deploys may go on.
rmdir "$LOCK"
HOLDS_LOCK=""

psql_run postgres "DROP DATABASE IF EXISTS \"$NEW_DB\" WITH (FORCE)"
psql_run postgres "CREATE DATABASE \"$NEW_DB\""
"$DOCKER" exec "$DB_CONTAINER" pg_restore -U "$DB_USER" -d "$NEW_DB" --exit-on-error "$DUMP"
# A copy must not repeat paid work that was waiting or running in production.
psql_run "$NEW_DB" "UPDATE jobs SET status = 'cancelled' WHERE status IN ('queued', 'running', 'cancel_requested');
UPDATE document_analysis_jobs SET status = 'failed' WHERE status IN ('queued', 'running')"
# No connections: CREATE DATABASE ... TEMPLATE needs an idle source.
psql_run postgres "ALTER DATABASE \"$NEW_DB\" WITH ALLOW_CONNECTIONS false"
psql_run postgres "DROP DATABASE IF EXISTS \"$TEMPLATE_DB\""
psql_run postgres "ALTER DATABASE \"$NEW_DB\" RENAME TO \"$TEMPLATE_DB\""
log "OK $TEMPLATE_DB rebuilt from $SOURCE_DB"
