#!/bin/bash
# Creates (or repairs) the read-only MinIO user of the NAS test slots and writes
# its credentials to /share/Container/lenie-env/slot.env on the NAS (ADR-043).
# Safe to run again: an existing slot.env keeps its credentials. The secret never
# leaves the NAS and is not printed.
#
#   bash infra/docker/nas-slot-minio-user.sh
set -euo pipefail

NAS="${LENIE_NAS_SSH:-admin@192.168.200.7}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENV_DIR=/share/Container/lenie-env

ssh -o BatchMode=yes "$NAS" "cat > ${ENV_DIR}/slot-minio-policy.json" < "${SCRIPT_DIR}/minio-slot-readonly-policy.json"

ssh -o BatchMode=yes "$NAS" 'sh -s' <<'REMOTE'
set -eu
D=/share/CACHEDEV2_DATA/.qpkg/container-station/bin/docker
E=/share/Container/lenie-env
F=$E/slot.env
if [ ! -f "$F" ]; then
    secret=$(tr -dc 'A-Za-z0-9' </dev/urandom | head -c 40)
    (umask 077; printf 'LENIE_SLOT_STORAGE_ACCESS_KEY=lenie-slot\nLENIE_SLOT_STORAGE_SECRET_KEY=%s\n' "$secret" >"$F")
fi
SLOT_KEY=$(sed -n 's/^LENIE_SLOT_STORAGE_ACCESS_KEY=//p' "$F")
SLOT_SECRET=$(sed -n 's/^LENIE_SLOT_STORAGE_SECRET_KEY=//p' "$F")
export SLOT_KEY SLOT_SECRET
$D compose -f /share/Container/lenie-compose/compose.nas.yaml run --rm --no-deps -T \
    -e SLOT_KEY -e SLOT_SECRET -v "$E/slot-minio-policy.json:/policy.json:ro" \
    --entrypoint /bin/sh lenie-minio-init -c '
set -eu
mc alias set root http://lenie-minio:9000 "$MINIO_ROOT_USER" "$MINIO_ROOT_PASSWORD" >/dev/null
mc admin policy create root lenie-slot-readonly /policy.json >/dev/null
mc admin user add root "$SLOT_KEY" "$SLOT_SECRET" >/dev/null
mc admin policy attach root lenie-slot-readonly --user "$SLOT_KEY" >/dev/null 2>&1 || true

# Prove the limits on an object created for this check only.
mc alias set slot http://lenie-minio:9000 "$SLOT_KEY" "$SLOT_SECRET" >/dev/null
probe=lenie-storage/_slot-probe/object
echo probe | mc pipe "root/$probe" >/dev/null
trap "mc rm root/$probe >/dev/null 2>&1; mc rm root/$probe.write >/dev/null 2>&1 || true" EXIT
mc ls slot/lenie-storage >/dev/null && echo "list: allowed"
mc cat "slot/$probe" >/dev/null && echo "read: allowed"
if echo probe | mc pipe "slot/$probe.write" >/dev/null 2>&1; then echo "write: ALLOWED - wrong"; exit 1; fi
echo "write: refused"
mc rm "slot/$probe" >/dev/null 2>&1 || true
mc stat "root/$probe" >/dev/null 2>&1 || { echo "delete: ALLOWED - wrong"; exit 1; }
echo "delete: refused"
'
REMOTE
