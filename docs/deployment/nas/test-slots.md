# NAS test slots

A test slot runs one branch's backend and frontend next to production
([ADR-043](../../adr/adr-043-nas-test-slots.md)). Only `shared` database mode
exists so far.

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

## Deploy a branch to a slot

```bash
bash ./infra/docker/nas-deploy.sh --slot auto --reason "why"
bash ./infra/docker/nas-deploy.sh --list-deploys      # who holds which slot
bash ./infra/docker/nas-deploy.sh --slot auto --release  # after the test
```

PowerShell: `.\infra\docker\nas-deploy.ps1 -Slot auto -Reason "why"`, `-Release`.

- A slot gets the backend and the frontend of the branch, from GHCR (or
  `--cloud-build`), so push and wait for the `Images` checks first.
- The branch must contain `backend/library/deploy_slot.py` and add no Alembic
  revision compared with `origin/main`. Worker changes are not exercised.
- A slot belongs to a branch until `--release`. Taking over another branch's slot
  needs the user's consent and `--ack-overwrite`.
- A slot deploy does not touch production containers or `compose.nas.yaml`, and
  its registry entry never blocks a production deploy.

Open the slot's frontend and enter the slot's backend address and your usual API
key (stored per port, so once per slot).
