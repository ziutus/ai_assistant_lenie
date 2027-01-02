# infra/docker

Docker Compose files and operational scripts for the local stack and the NAS. Runbook:
[NAS_Deployment.md](../../docs/CICD/NAS_Deployment.md); local development:
[Docker_Local.md](../../docs/CICD/Docker_Local.md).

Every operational script has its logic in `.sh`; the `.ps1` next to it is a thin wrapper (see `AGENTS.md`).

## Compose and images

| File | Purpose |
|---|---|
| `compose.yaml` | Local development stack |
| `compose.nas.yaml` | NAS production stack |
| `compose.slot.yaml` | One NAS test slot: backend, frontend and optional worker of a branch |
| `cloudbuild.yaml` | Fallback image build in Google Cloud Build |
| `Postgresql/` | Database image (PostgreSQL with pgvector and PostGIS) |
| `*.env.example` | Templates of the environment files |
| `minio-slot-readonly-policy.json` | Policy of the slots' read-only MinIO user |

## Scripts run from the development machine

| Script | Purpose |
|---|---|
| `nas-deploy.sh` | Deploy to production, or to a test slot with `--slot` |
| `nas-deploy-agents.sh`, `nas-deploy-slot.sh` | Registry and slot functions sourced by `nas-deploy.sh` |
| `nas-health.sh` | Snapshot of the NAS and the stack |
| `nas-slot-minio-user.sh` | One-time: MinIO user and `slot.env` for test slots |
| `nas-hook-install.sh` (`nas-hook/`) | Install the image pre-pull hook on the NAS |
| `agent-log.sh` | Log of what agents wait for |
| `docker_images_clean.sh` | Remove local images by name prefix (`--remove-name`), then prune Docker |

## Scripts run on the NAS from crontab (`nas/`)

| Script | Purpose | Installation |
|---|---|---|
| `backup-lenie-db.sh` | Database dumps | [database-backup.md](../../docs/deployment/nas/database-backup.md) |
| `backup-lenie-minio.sh` | MinIO snapshots | [database-backup.md](../../docs/deployment/nas/database-backup.md) |
| `cleanup-lenie-registry.sh` | Registry garbage collection | [registry-cleanup.md](../../docs/deployment/nas/registry-cleanup.md) |
| `collect-host-health.sh` | Snapshot for the worker admission gate | [host-health-collector.md](../../docs/deployment/nas/host-health-collector.md) |
| `refresh-slot-template.sh` | Nightly database copy for test slots | [test-slots.md](../../docs/deployment/nas/test-slots.md) |

## Local tests

```bash
bash infra/docker/test-nas-deploy-agents.sh
bash infra/docker/test-nas-deploy-slot.sh
bash infra/docker/test-nas-powershell-parity.sh
bash infra/docker/test-agent-log.sh
```
