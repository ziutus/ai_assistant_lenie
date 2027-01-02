# NAS test slots

A test slot runs one branch's backend and frontend (optionally a worker) next to production
([ADR-043](../../adr/adr-043-nas-test-slots.md)). A slot uses the production
database, or its own copy of it (see [Own database](#own-database)).

| Slot | Frontend | Backend |
|---|---|---|
| 1 | http://192.168.200.7:3101 | http://192.168.200.7:5101 |
| 2 | http://192.168.200.7:3102 | http://192.168.200.7:5102 |
| 3 (extra) | http://192.168.200.7:3103 | http://192.168.200.7:5103 |
| 4 (extra) | http://192.168.200.7:3104 | http://192.168.200.7:5104 |

A slot exists only while it is in use. `--slot auto` takes this branch's slot or
the first free one, so 3 and 4 are used only when 1 and 2 are busy. An extra slot
starts only with at least 2000 MB available on the NAS and a load below 3
(`LENIE_SLOT_MIN_FREE_MB`, `LENIE_SLOT_MAX_LOAD`; `--skip-preflight` overrides).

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

Slots also need their own OpenRouter key: create one with a spending limit at
https://openrouter.ai/settings/keys and add it to the Vault secret that holds
`OPENROUTER_API_KEY`, as `OPENROUTER_SLOT_API_KEY`. Without it OpenRouter is not
configured in a slot. The key is read at start-up, so redeploy a running slot.

## Own database

A branch that adds an Alembic migration gets its own database automatically;
`--own-db` (PowerShell `-OwnDb`) asks for one in any other case, e.g. to test
writes without touching production. It is `lenie-slot<N>`, cloned from
`lenie-template` and migrated with the branch's code. The slot keeps it across
deploys until `--release`, which drops it; `--refresh-db` takes a new copy.

In such a slot analyses run in the slot itself (branch code, the slot's
OpenRouter key), and the shopping-list sync with the phone is off. Files stay
read-only. Queued jobs wait unless the slot has a worker (see below).

`lenie-template` is rebuilt at night by `infra/docker/nas/refresh-slot-template.sh`,
so it is up to a day old. It holds private production data. Install it once:

```bash
scp infra/docker/nas/refresh-slot-template.sh admin@192.168.200.7:/share/Container/lenie-backups/
ssh admin@192.168.200.7 'sh /share/Container/lenie-backups/refresh-slot-template.sh; tail -1 /share/Container/lenie-backups/slot-template.log'
ssh admin@192.168.200.7
grep -q refresh-slot-template /etc/config/crontab || \
  echo '45 3 * * * sh /share/Container/lenie-backups/refresh-slot-template.sh' >> /etc/config/crontab
crontab /etc/config/crontab
/etc/init.d/crond.sh restart
```

## Worker in a slot

To test a change of a queued job, name the job types to run:

```bash
bash ./infra/docker/nas-deploy.sh --slot auto --worker entity_enrichment,link_embedding --reason "why"
```

(PowerShell: `-Worker entity_enrichment,link_embedding`.) It starts
`lenie-slot<N>-worker` from the branch's backend image on the slot's own database
(`--own-db` is implied) with only those types. List only what the branch changes.
Redeploys of the same branch keep it; `--worker none` removes it, `--release`
removes it with the slot.

Allowed: `channel_auto_analysis`, `content_group_suggest`, `entity_enrichment`,
`finish_chapter_analysis`, `link_embedding`, `model_catalog_check`,
`retention_sweep`, `tool_candidate_detect`. Feed checks, Obsidian, WhatsApp, the
cloud queues and `document_prepare` never run in a slot; `worker.py` refuses them.

The slot worker has no scheduler, so nothing is queued by itself: start the job
from the slot's frontend or API. Model calls are paid with the slots' key.

## Deploy a branch to a slot

```bash
bash ./infra/docker/nas-deploy.sh --slot auto --reason "why"
bash ./infra/docker/nas-deploy.sh --list-deploys      # who holds which slot
bash ./infra/docker/nas-deploy.sh --slot auto --release  # after the test
```

PowerShell: `.\infra\docker\nas-deploy.ps1 -Slot auto -Reason "why"`, `-Release`.

- A slot gets the backend and the frontend of the branch, from GHCR (or
  `--cloud-build`), so push and wait for the `Images` checks first.
- The branch must contain `backend/library/deploy_slot.py`. A branch that adds an
  Alembic revision or changes `backend/worker.py` gets an own database.
  `backend/imports` is not in the image, so its changes are not exercised.
- A slot belongs to a branch until `--release`. Taking over another branch's slot
  needs the user's consent and `--ack-overwrite`.
- A slot deploy does not touch production containers or `compose.nas.yaml`, and
  its registry entry never blocks a production deploy.

Open the slot's frontend and enter the slot's backend address and your usual API
key (stored per port, so once per slot).
