# Monitoring stack (Prometheus, VictoriaLogs, Grafana)

Decision: [ADR-044](../../adr/adr-044-nas-monitoring-stack.md). Files: `infra/docker/monitoring/`.

| Service | Address | Login |
|---|---|---|
| Grafana | `http://192.168.200.7:3030` | `admin` + `GRAFANA_ADMIN_PASSWORD` |
| Prometheus | `http://192.168.200.7:9090` | none |
| VictoriaLogs (UI at `/select/vmui/`) | `http://192.168.200.7:9428` | none |

## Install and update

Only from the home LAN ([AGENTS.md](../../../AGENTS.md)). Run from the repository root, in Git Bash. Use the Docker
path and the directory of the other services from the top of `infra/docker/nas-deploy.sh`.

```bash
NAS=admin@192.168.200.7
DIR=<compose directory on the NAS>/monitoring
ssh $NAS "mkdir -p $DIR"
scp -O -r infra/docker/monitoring/. $NAS:$DIR/
ssh $NAS "cd $DIR && test -f monitoring.env || cp monitoring.env.example monitoring.env"
# set GRAFANA_ADMIN_PASSWORD in monitoring.env on the NAS, then:
ssh $NAS "cd $DIR && <docker> compose --env-file monitoring.env up -d"
```

The password is applied only when Grafana creates its database; change it later in the Grafana UI.

## Checks

- `http://192.168.200.7:9090/targets`: `prometheus` and `victorialogs` are up; `windows` is down until
  `windows_exporter` listens on the development machine (port 9182, allowed in its firewall from the NAS only).
- Grafana, *Connections, Data sources*: both sources pass *Save & test*.

## Sending a file by hand

```bash
curl --data-binary @../agent-tasks/logs/hooks.jsonl \
  'http://192.168.200.7:9428/insert/jsonline?_time_field=epoch&_stream_fields=hook'
```

Sending the same file again duplicates the entries, so this is a test, not the shipper.

## Remove

`docker compose --env-file monitoring.env down` keeps the data; adding `-v` deletes it.
