# NAS database and MinIO backup

[`infra/docker/nas/backup-lenie-db.sh`](../../../infra/docker/nas/backup-lenie-db.sh) runs on the NAS from
crontab every day at 02:30 and dumps the `lenie-ai` database to a volume on other disks than the database.

| Path (under `/share/CACHEDEV1_DATA/lenie-backups/db/`) | Content |
|---|---|
| `daily/lenie-ai-<stamp>.dump` | `pg_dump -Fc`, last 7 kept |
| `daily/globals-<stamp>.sql` | roles (`pg_dumpall --globals-only`), last 7 kept |
| `weekly/` | copies of Sunday's files, last 4 of each |
| `backup.log` | one line per run (`OK` / `ERROR`) |

The dumps contain private data and password hashes; files are readable by `admin` only.

**Not covered:** the copies stay on the same NAS, so they protect against mistakes and database damage,
not against losing the machine. Vault data is not part of this backup; MinIO has its own (below).

`nas-health.sh` warns when the newest daily dump is older than 26 hours.

## Install or update

```bash
ssh admin@192.168.200.7 'mkdir -p /share/Container/lenie-backups'
scp infra/docker/nas/backup-lenie-db.sh admin@192.168.200.7:/share/Container/lenie-backups/
ssh admin@192.168.200.7 'sh /share/Container/lenie-backups/backup-lenie-db.sh; tail -1 /share/CACHEDEV1_DATA/lenie-backups/db/backup.log'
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

## MinIO

[`infra/docker/nas/backup-lenie-minio.sh`](../../../infra/docker/nas/backup-lenie-minio.sh) runs at 02:45 and
copies the MinIO data directory (webpage HTML, photos, images, attachments) to
`/share/CACHEDEV1_DATA/lenie-backups/minio/`, a volume on other disks than the data.

| Path | Content |
|---|---|
| `daily/<stamp>/` | full snapshot, last 7 kept; unchanged files are hard links |
| `weekly/<stamp>/` | Sunday's snapshots, last 4 |
| `last-ok`, `backup.log` | time of the last good run, one line per run |

`nas-health.sh` warns when the last good run is older than 26 hours.

Install or update as above, with `backup-lenie-minio.sh` and `45 2 * * *`. The script stays in
`/share/Container/lenie-backups/`.

Restore: stop `lenie-minio`, copy the files of the chosen snapshot back into the `lenie-minio-data` volume
(`rsync -a <snapshot>/ <volume>/_data/`), start the container. For a single lost object copy only its
directory (`lenie-storage/<key>/`).
