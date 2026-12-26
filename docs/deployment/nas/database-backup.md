# NAS database backup

[`infra/docker/nas/backup-lenie-db.sh`](../../../infra/docker/nas/backup-lenie-db.sh) runs on the NAS from
crontab every day at 02:30 and dumps the `lenie-ai` database.

| Path (under `/share/Container/lenie-backups/`) | Content |
|---|---|
| `daily/lenie-ai-<stamp>.dump` | `pg_dump -Fc`, last 7 kept |
| `daily/globals-<stamp>.sql` | roles (`pg_dumpall --globals-only`), last 7 kept |
| `weekly/` | copies of Sunday's files, last 4 of each |
| `backup.log` | one line per run (`OK` / `ERROR`) |

The dumps contain private data and password hashes; files are readable by `admin` only.

**Not covered:** the copies stay on the same NAS, so they protect against mistakes and database damage,
not against losing the machine. MinIO objects and Vault data are not part of this backup.

`nas-health.sh` warns when the newest daily dump is older than 26 hours.

## Install or update

```bash
ssh admin@192.168.200.7 'mkdir -p /share/Container/lenie-backups'
scp infra/docker/nas/backup-lenie-db.sh admin@192.168.200.7:/share/Container/lenie-backups/
ssh admin@192.168.200.7 'sh /share/Container/lenie-backups/backup-lenie-db.sh; tail -1 /share/Container/lenie-backups/backup.log'
```

Schedule it once. QTS keeps `/etc/config/crontab` across reboots:

```bash
ssh admin@192.168.200.7
grep -q backup-lenie-db /etc/config/crontab || \
  echo '30 2 * * * sh /share/Container/lenie-backups/backup-lenie-db.sh' >> /etc/config/crontab
crontab /etc/config/crontab
/etc/init.d/crond.sh restart
```

## Test a dump

Restores into a temporary database on the same server and leaves the live one alone:

```bash
D=/share/CACHEDEV2_DATA/.qpkg/container-station/bin/docker
$D exec lenie-ai-db createdb -U postgres lenie-restore-check
$D exec -i lenie-ai-db pg_restore -U postgres -d lenie-restore-check --exit-on-error < <dump>
# compare row counts with lenie-ai, then:
$D exec lenie-ai-db dropdb -U postgres lenie-restore-check
```

## Restore the live database

Destructive: everything written after the dump is lost. Stop the services that use the database
(backend, workers, cloud bridge, MCP, WhatsApp bridge), take one more dump of the current state, then
restore into a new database and rename it, keeping the old one until the result is checked. On an empty
server, load `globals-<stamp>.sql` with `psql` first.
