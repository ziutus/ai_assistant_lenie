# NAS test slots

A test slot runs one branch's backend and frontend next to production
([ADR-043](../../adr/adr-043-nas-test-slots.md)). `nas-deploy.sh` does not handle
slots yet: a slot is started by hand, and only in `shared` database mode.

| Slot | Frontend | Backend |
|---|---|---|
| 1 | http://192.168.200.7:3101 | http://192.168.200.7:5101 |
| 2 | http://192.168.200.7:3102 | http://192.168.200.7:5102 |

In a `shared` slot every write changes production data and every model call costs
money. Files can be read but not uploaded or deleted. Analyses started there are
run by the production backend. The WhatsApp bridge is not available.

## One-time setup

From the home network:

```bash
bash infra/docker/nas-slot-minio-user.sh
```

It creates the MinIO user `lenie-slot` (read and list on `lenie-storage` only),
writes `/share/Container/lenie-env/slot.env` and reports that writing and
deleting are refused.

## Start slot 1

The branch must contain `backend/library/deploy_slot.py` and have no Alembic
revision that production lacks. `<sha>` is a commit whose images the `Images`
workflow has built.

```bash
scp infra/docker/compose.slot.yaml admin@192.168.200.7:/share/Container/lenie-compose/
ssh admin@192.168.200.7
```

On the NAS:

```bash
D=/share/CACHEDEV2_DATA/.qpkg/container-station/bin/docker
R=192.168.200.7:5005
for pair in lenie-ai-server:<sha> lenie-ai-frontend:<sha>; do
  name=${pair%:*}
  $D pull ghcr.io/ziutus/$pair
  $D tag ghcr.io/ziutus/$pair $R/$name:slot1
  $D push $R/$name:slot1
done
cd /share/Container/lenie-compose
LENIE_SLOT=1 LENIE_SLOT_DB_MODE=shared $D compose -p lenie-slot1 -f compose.slot.yaml up -d
$D logs lenie-slot1-server | grep "Test slot"
```

Open the slot's frontend and enter the backend address
`http://192.168.200.7:5101` and your usual API key.

## Stop a slot

```bash
LENIE_SLOT=1 LENIE_SLOT_DB_MODE=shared $D compose -p lenie-slot1 -f compose.slot.yaml down
```

`down` keeps the slot's data volume and does not touch production containers.
