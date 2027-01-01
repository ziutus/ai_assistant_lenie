# ADR-044: Monitoring on the NAS — Prometheus, VictoriaLogs, Grafana

**Date:** 2027-01-01
**Status:** Accepted
**Decision makers:** Ziutus

## Context

Git hooks, deploys and agent waits are timed into JSON Lines files in `agent-tasks/logs/`, and
`scripts/dev_metrics.py` summarizes them. That does not answer why a run was slow (memory, CPU, several agents at
once), and growing the script into a monitoring system is not wanted. Ready tools should collect and draw.

The NAS (Celeron J3455, 16 GB) had about 10 GB of memory available and about 1 TB of free disk when this was decided.

## Options

- **Metrics:** Prometheus, or VictoriaMetrics (usually lighter, simpler backfill). Prometheus is the standard the
  author knows; with one or two targets the difference in resources is expected to be small (not measured).
- **Events:** Loki, or VictoriaLogs (single binary, little configuration, accepts JSON Lines and the Loki push
  protocol, expected to need less memory; not measured).
- **Traces** (Tempo, Jaeger): would show a deploy or a hook as spans, but need OpenTelemetry instrumentation. Later.
- **Custom reports:** more code to maintain and no time axis shared with system metrics.

## Decision

- Prometheus, VictoriaLogs and Grafana in their own Compose project, `infra/docker/monitoring/`, with memory
  limits (together at most about 1.3 GB) and bounded retention (metrics 90 days / 10 GB, logs 180 days / 10 GiB).
- Metrics are **pulled**: Prometheus scrapes `windows_exporter` on the development machine. Time away from the home
  network is a gap in the metrics, which is accepted.
- Events stay in the local `.jsonl` files as the source; a shipper on the development machine sends them to
  VictoriaLogs and catches up after an absence.
- Deployed by hand ([runbook](../deployment/nas/monitoring.md)), not by `nas-deploy.sh`.

## Consequences

- Prometheus and VictoriaLogs have **no authentication**: anyone on the home LAN can read them and write logs.
  Acceptable for the household network; do not publish these ports or put them behind the tunnel. Grafana needs a
  password.
- Logs must not contain secrets or personal data (the same rule as for `agent-log` details).
- Still to do: `windows_exporter` and the log shipper (Grafana Alloy is the candidate) on the development machine,
  dashboards, and optionally Claude Code's OpenTelemetry export. `dev_metrics.py` stays until dashboards replace it.
