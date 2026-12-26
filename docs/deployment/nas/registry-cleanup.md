# NAS registry cleanup

Every deploy leaves the previous image untagged in the NAS registry, and its layers stay on disk.
[`infra/docker/nas/cleanup-lenie-registry.sh`](../../../infra/docker/nas/cleanup-lenie-registry.sh) removes them
with `registry garbage-collect --delete-untagged`. Old untagged images cannot be pulled afterwards.

The script:

- holds the deploy lock (`lenie-compose/.nas-deploy.lock`) and skips the run when a deploy holds it,
- stops when a tag points to a multi-architecture index (registry 2.8 would delete its child manifests),
- checks that every tag has its manifest and blobs, before and after,
- restarts `lenie-registry` after the cleanup,
- logs to `/share/Container/lenie-backups/registry-cleanup.log`.

## Install or update

```bash
scp infra/docker/nas/cleanup-lenie-registry.sh admin@192.168.200.7:/share/Container/lenie-backups/
ssh admin@192.168.200.7 'sh /share/Container/lenie-backups/cleanup-lenie-registry.sh --dry-run'
```

Schedule it weekly, after the nightly backups:

```bash
ssh admin@192.168.200.7
grep -q cleanup-lenie-registry /etc/config/crontab || \
  echo '30 4 * * 0 sh /share/Container/lenie-backups/cleanup-lenie-registry.sh' >> /etc/config/crontab
crontab /etc/config/crontab
/etc/init.d/crond.sh restart
```
