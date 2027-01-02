# Shared LLM cost ledger

One database, `lenie-costs`, with a short row for every model call of every
instance ([ADR-043](../../adr/adr-043-nas-test-slots.md), "Cost ledger").
`/llm-costs` shows it per environment and the CloudFerro estimate reads it.
It is off until `LLM_LEDGER_DATABASE` is set.

## One-time setup

The backend must already run a version with `library/llm_usage/ledger.py`, deployed
with the current `compose.nas.yaml` (it labels production rows `prod`).

```bash
ssh admin@192.168.200.7
D=/share/CACHEDEV2_DATA/.qpkg/container-station/bin/docker
$D exec lenie-ai-server /app/.venv/bin/python -m library.llm_usage.ledger init
$D exec lenie-ai-server /app/.venv/bin/python -m library.llm_usage.ledger backfill --environment prod
$D exec lenie-ai-server /app/.venv/bin/python -m library.llm_usage.ledger backfill --environment prod --apply
```

Then add `LLM_LEDGER_DATABASE=lenie-costs` to the Vault secret of the application
and restart `lenie-ai-server` and `lenie-worker` (the setting is read at start-up).

Run the `backfill --apply` command once more afterwards: it copies the calls made
between the first copy and the restart, and any gap left while the database was
unreachable. It never duplicates a row and keeps the environment already stored.

## Backup

`infra/docker/nas/backup-lenie-db.sh` dumps `lenie-costs` when it exists. The NAS
runs its own copy of the script, so install the new version
([database backup](database-backup.md)).
