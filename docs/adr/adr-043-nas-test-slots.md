# ADR-043: Test slots on the NAS, with an optional database copy

**Status:** Accepted (implementation in progress: stages 0 to 5 done)

## Context

There is one place on the NAS to test a change. A deploy takes minutes, but the place stays taken until the maintainer has tested the change, so other branches wait. The wait log for the 14 days before 2026-12-30 shows 93 successful deploys totalling 2 h 26 min (median 1 min), against about 24 h of `queue` and `overwrite_conflict` entries.

Measured on 2026-12-30, at rest:

| Resource | Value |
|---|---|
| NAS | QNAP TS-453Be, Celeron J3455 (4 cores), 15.5 GB RAM, about 10 GB available, load about 0.9 |
| Disk | 1 TB free |
| Database `lenie-ai` | 733 MB; `max_connections` 100, 13 in use |
| Memory per container | backend 262 MB, frontend 5 MB, worker 184 MB, `ner-service` 1 GB, database 358 MB |

Of the last 60 first-parent commits on `main` that changed backend or frontend code, classified automatically by path (approximate): 3 were frontend only, 29 backend without a migration or worker change, 7 touched worker code, 21 added an Alembic migration.

The development machine (2 cores, 3.5 GB free RAM) is not an option for extra instances.

## Decision

Add **test slots** next to production: two as standard, up to four on demand (`--slot auto`). A slot is a backend and a frontend built from one branch, optionally with a worker. Everything else is shared.

| | Production | Slot N (1-4) |
|---|---|---|
| Frontend | 3000 | 310N |
| Backend | 5055 | 510N |
| Database (own-DB mode) | `lenie-ai` | `lenie-slotN` |

Slots 3 and 4 are extra: they start only when the NAS has at least 2000 MB available and a load below 3, because each backend may take half of one of the 4 cores.

Shared: PostgreSQL server, Vault, MinIO, `ner-service`. A slot never runs `cloud-bridge`, `whatsapp-bridge`, `obsidian-headless-sync`, `lenie-mcp`, `vault` or a registry. A branch that changes one of those services, `ner-service` or `document-worker` is still tested through the production path.

### Database mode

| Mode | When | Notes |
|---|---|---|
| Shared (production database) | frontend or backend change with no new migration | writes are real |
| Own (`--own-db`) | new Alembic revision, worker or job code, data backfill, new prompt version, anything that rewrites existing rows | data is thrown away |

An own database is a second database in the same PostgreSQL server, not a second container. The deploy script selects own mode by itself when the branch has an Alembic revision that the production database does not have, or changes worker code, and refuses shared mode in that case.

### Isolation rules

These are requirements, not options.

1. **Configuration override.** The database name comes from Vault, and environment variables do not override Vault values. A small helper reads `LENIE_SLOT_<KEY>` first, for a closed list of keys (`POSTGRESQL_DATABASE`, `STORAGE_ACCESS_KEY`, `STORAGE_SECRET_KEY`). `library/db/engine.py` is the only place that opens the application database, so backend and Alembic both follow it.
2. **Fail closed.** A container with `LENIE_SLOT` set refuses to start without a database mode, and in own mode when the database name is missing or equals the production name.
3. **Analysis thread.** The backend runs a queue consumer thread (`start_analysis_worker()`). An advisory lock lets one process per database consume, so a shared-mode slot could take over the production queue while the production backend restarts, and its start-up recovery would requeue running jobs. In shared mode the thread is switched off. Analyses started in such a slot are executed by production, with production code.
4. **Cloned queues.** A database copy carries queued and running rows. They are cancelled in the template, so a slot does not repeat paid model calls.
5. **Object storage.** A cloned database points at the real MinIO objects, so deleting a document in a slot would delete real files. Slots use a MinIO user with read-only access. Uploads and deletes fail in a slot; a change to file handling is tested through the production path until there is a need for a per-slot bucket.
6. **Vault folder.** The Obsidian vault is mounted read-only.
7. **Images.** A slot never pushes or pulls `:latest`. It uses its own tag (`:slot1`, `:slot2`), so a later `compose up` of production cannot pick up branch code.
8. **Older branches.** An image without `library/deploy_slot.py` would ignore `LENIE_SLOT` and run as a second production backend, so the slot's start command imports it first and stops when it is missing.
9. **WhatsApp bridge.** A slot does not see the bridge: its pairing and avatar endpoints would drive the real device.
10. **Compose file.** Slots live in `infra/docker/compose.slot.yaml`. A slot deploy does not sync `compose.nas.yaml` or `site_rules.json` and does not run `lenie-migrate` against production.

### Slot worker

`--worker TYPES` adds a container from the slot's backend image that runs `worker.py` for the listed job types, on the slot's own database only. The types are named by the caller, not derived from the changed files. It never runs the scheduler, so feeds, retention and polling start only when somebody queues them. `deploy_slot.check_worker` allows a closed list of types that write only to the database and call models; feed checks, Obsidian reimport, WhatsApp, the cloud queues (they would consume production's messages) and `document_prepare` (needs the document-worker image and writes files) are refused.

### Cost ledger

A slot with its own database records its model calls there, and they disappear when the database is dropped. All instances therefore also write to one shared database, `lenie-costs`, in the same PostgreSQL server.

- `llm_usage_logs` stays in each instance's database: it has foreign keys to documents, analysis runs and jobs, and the cost report and progress views use them.
- Every call adds a short row to `lenie-costs`: unique id, environment (`prod`, `slot1`, `slot2`, `dev`), branch, provider, model, operation, tokens, cost with currency and status, time. No content, titles or document data.
- `lenie-costs` is never cloned into a slot and never dropped with one. Its name is not covered by the slot database override.
- The total cost and the CloudFerro balance estimate in production are read from `lenie-costs`.
- A ledger that cannot be reached never fails a model call; the local row remains and the gap can be filled later.
- Code: `library/llm_usage/ledger.py`, table `llm_cost_entries` (no Alembic: it is not the application schema). The ledger is on when `LLM_LEDGER_DATABASE` is set; setup: [runbook](../deployment/nas/cost-ledger.md).

A separate cost service (own container, authentication, buffering) is not needed while every writer reaches this PostgreSQL server. It becomes worth it for writers outside the home network or for blocking calls over a budget; the row format allows adding it later.

The ledger holds what Lenie calculates from price lists. The provider's figure is the real one, so slots use their **own OpenRouter API key with a spending limit** (`OPENROUTER_SLOT_API_KEY` in Vault, next to the production key; a slot without it has no OpenRouter): the dashboard then shows what slots really spent, and a loop in branch code cannot exhaust the production budget.

### Template database

`lenie-template` is a nightly copy of production (`pg_dump` and `pg_restore` inside the database container), with queued and running jobs cancelled and the data of `llm_call_payloads` left out. It is restored under a temporary name and renamed when complete, and accepts no connections. A slot gets its database with `CREATE DATABASE ... TEMPLATE`, then runs the branch's migrations. `--refresh-db` drops and recreates it. The template can be up to a day behind production.

`infra/docker/nas/refresh-slot-template.sh` builds it at 03:45; a slot keeps its copy until release. In a slot with its own database the shopping-list sync is off, because it would send stale data to the phone.

The copy holds private data. It stays in the same PostgreSQL server and follows the same access rules as production.

### Deploy script

`nas-deploy.sh --slot N|auto [--own-db] [--refresh-db] [--worker TYPES] backend frontend` and `--slot N --release`; `nas-deploy.ps1` gets `-Slot`, `-OwnDb`, `-RefreshDb`, `-Release` (logic stays in `.sh`). Each slot has its own lock and its own entry in the deploy registry. A slot belongs to one branch until it is released; another branch cannot take it without the user's consent. The preflight checks of a production deploy apply.

Frontend settings are stored per origin, so the API address and key are entered once per slot. API keys are copied with the database, so the same key works.

### Workflow after adoption

Deploy to a free slot, the user tests there, merge the PR, deploy production from `main`. Production no longer holds untested branch code. `AGENTS.md` changes accordingly in the last stage.

## Plan

One PR per stage, each usable or harmless on its own.

| Stage | Content | Done when |
|---|---|---|
| 0 | Measure on the NAS: dump and restore time, size and load of the template, clone time; confirm that ports 3101, 3102, 5101, 5102 are free | numbers recorded here |
| 1 | Backend: slot override helper, fail-closed start-up, switch for the analysis thread | unit tests; production behaviour unchanged without `LENIE_SLOT` |
| 2 | `compose.slot.yaml`, read-only MinIO user, resource limits (backend 768 MB and 0.5 CPU, frontend 128 MB and 0.25 CPU) | one slot started by hand; a delete of a stored file is refused |
| 3 | `nas-deploy.sh --slot` in shared mode: tags, lock, registry, release; PowerShell wrapper and parity test | two branches tested at the same time |
| 3b | Cost ledger `lenie-costs` (writer, backfill from production, report reads it); slots use their own OpenRouter key | a call made in a slot shows in the production total with its environment |
| 4 | Template job and `--own-db`, with automatic mode selection | a branch with a migration runs in a slot; production `alembic_version` unchanged |
| 5 | Optional worker in an own-DB slot, job types limited to the ones the branch changes; never feeds, Obsidian or WhatsApp | a worker change tested in a slot |
| 6 | Update `AGENTS.md`, `docs/CICD/NAS_Deployment.md`, `infra/docker/README.md` | agents use slots by default |

Stages 1 to 3 are deployed and tested through the current production path.

## Stage 0 results

Measured on 2026-12-30 on the NAS, database container limited to 1.25 CPU, `llm_call_payloads` data left out, both temporary databases dropped afterwards.

| Step | Result |
|---|---|
| `pg_dump -Fc` of production (733 MB) | 168 s, 390 MB file |
| `pg_restore` into an empty database | 141 s, 613 MB |
| `CREATE DATABASE ... TEMPLATE` | 24 s |
| Row counts of `documents` and `document_embeddings` | equal to production (11 241 and 31 924) |
| NAS load during dump and restore | up to 4.26 (4 cores) |
| Ports 3101, 3102, 5101, 5102 | free |

`/healthz` of the production backend stayed under 10 ms. It does not query the database, so the effect on real queries was not measured.

Consequences for stage 4:

- A slot database is ready in under half a minute, the template takes about five minutes to build.
- The template is built at night: the load reaches the number of cores.
- `pg_dump` holds `ACCESS SHARE` locks, so a migration that alters a table waits until the dump ends. The template job does not start while a deploy lock exists, and a production deploy waits for a running job.

## Stage 4 results

Measured on 2026-12-30: building the template took 4 min 50 s (613 MB). A branch with a probe migration was
deployed to slot 1: the database was cloned and migrated, the production `alembic_version` and schema did not
change, and `--release` dropped the slot database.

## Stage 5 results

Measured on 2026-12-31: a branch was deployed to slot 1 with `--worker retention_sweep`. A job queued in the slot
database was done by the slot worker (89 MB at rest) and did not appear in production; `worker.py` refused
`feed_daily` and `--scheduler`; `--release` removed the containers and the database.

## Consequences

- Two more changes (four with extra slots) can be tested without blocking each other. About 270 MB of RAM per slot at rest, so memory is not the limit; CPU is, when heavy analyses run in several places at once.
- Model calls made from a slot cost real money, in both modes.
- Stage 3b comes before own-database slots, so no slot costs are lost.
- Merging two branches is not tested by two separate slots. A combined branch can still be deployed to one slot.
- The deploy script grows; the slot logic goes into its own sourced file, like `nas-deploy-agents.sh`.

## Alternatives considered

- **A full stack per branch.** Needs its own Vault, MinIO, `ner-service` (1 GB) and PostgreSQL, with little extra isolation where it matters.
- **Shared database only.** Would leave almost half of the recent changes in the single queue.
- **Instances on the development machine.** Not enough memory or CPU, and the user could not test from other devices.
- **Kubernetes preview environments.** The cluster of [ADR-036](adr-036-kubernetes-cka-learning-environment.md) is a learning environment, not a deployment target.
