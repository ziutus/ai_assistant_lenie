# NAS image hook

After a push to `main` builds images, the NAS pre-pulls them from GHCR, so a later
deploy is faster. It **never** retags, pushes to the NAS registry, runs migrations
or restarts anything.

```
GitHub Actions (nas-hook.yml) --HTTPS, HMAC--> hooks.lenie-ai.eu (Cloudflare)
  --tunnel--> cloudflared --> lenie-hook --> requests/<commit>
  <-- cron every 5 min: pull-images.sh on the NAS host
```

- No port is opened on the router; `cloudflared` connects outwards.
- The two containers form their own compose project and network (`infra/docker/nas-hook/`).
- The internet-facing container has no Docker socket. It accepts only a commit SHA,
  signed with `NAS_HOOK_SECRET` over a timestamp not older than 5 minutes.
- Pulling waits while a deploy holds its lock or the RAID is resyncing.
- One pre-pulled version per image is kept. Only commits of `main` are sent.

## Setup (once)

1. Cloudflare: create a tunnel `lenie-nas` and a published application route
   `hooks.lenie-ai.eu` to `http://lenie-hook:8080`.
2. Vault (`secret/lenie/<env>`): add `NAS_HOOK_TUNNEL_TOKEN` and `NAS_HOOK_SECRET`
   (random, at least 32 characters).
3. GitHub: secret `NAS_HOOK_SECRET` (same value), variable
   `NAS_HOOK_URL=https://hooks.lenie-ai.eu/images`.
4. From the home LAN: `bash ./infra/docker/nas-hook-install.sh`
   (PowerShell `.\infra\docker\nas-hook-install.ps1`). Run it again after changing files.

## Operations

`nas-hook-install.sh --status` shows containers, pending requests and the pull log;
`--remove` stops the containers and drops the cron job. To disable only the sender,
delete the `NAS_HOOK_URL` variable.

Tests: `uv run --no-project --with pytest pytest infra/docker/nas-hook -q -p no:cacheprovider`
and `bash infra/docker/nas-hook/test-pull-images.sh`.
