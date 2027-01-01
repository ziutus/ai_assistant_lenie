# Development cycle metrics

Answers two questions: how long work waits for a place to be tested, and where a deploy spends its time.
Used to compare before and after a change of the process or hardware.

```bash
python scripts/dev_metrics.py --days 30
python scripts/dev_metrics.py --split 2026-12-31   # before / after that day
python scripts/dev_metrics.py --no-github          # local logs only
```

| Section | Source |
|---|---|
| Waiting for a test environment (`queue`, `overwrite_conflict`, `deploy_lock`; parallel waits counted once) | `agent-tasks/logs/waits.jsonl` ([AGENTS.md](../../AGENTS.md), "Dziennik oczekiwań") |
| Combined branches (`combo`, `deploy/...`) | branch names in both logs |
| Deploy steps: median, p90, count, failures | `agent-tasks/logs/deploy-steps.jsonl` |
| Git hooks `pre-commit`, `pre-push`: median, p90, count, total, failures | `agent-tasks/logs/hooks.jsonl` |
| Pull request from opening to merge | `gh pr list` |
| `Images` and tests workflow duration | GitHub Actions API, last 100 runs |

## Deploy steps

`nas-deploy.sh` writes one line per step (`nas-deploy-timing.sh`), for production and test slots:

| Step | Measures |
|---|---|
| `connect`, `preflight` | SSH check and NAS health checks |
| `pull_image` | image from GHCR to the NAS over the internet |
| `registry_push` | from the NAS Docker to the NAS registry |
| `pull_cloud`, `cloud_build` | the Google Cloud fallback |
| `build_local`, `push_local` | build on the development machine and push to the NAS registry |
| `template_wait`, `db_prepare`, `migrate` | database work |
| `compose_up` | pull from the NAS registry and container restart |
| `health`, `worker_up` | slot only: until the backend and the worker answer |
| `total` | the whole run; the user's test is not part of it |

A pull is fast when the layers are already on the NAS, so compare medians of many deploys, not single runs.

## Git hooks

`scripts/hook-timing.sh install` (run by `scripts/setup-dev-hooks.ps1`) wraps the installed `pre-commit` and
`pre-push` hooks and writes one line per run to `hooks.jsonl`. Manual `pre-commit run` is not logged. `pre-commit install`
removes the wrapper, so run the setup script (or `bash scripts/hook-timing.sh install`) again after it.
Test: `bash scripts/tests/test_hook_timing.sh`.

| Field | Meaning |
|---|---|
| `ms`, `code` | time and result of the whole hook |
| `scanners` | seconds of each scanner (`verbose: true` in `.pre-commit-config.yaml`) |
| `ram_start_mb`, `ram_end_mb` | free physical memory |
| `items` | staged files (`pre-commit`) or pushed commits (`pre-push`) |
| `cpu`, `claude`, `codex` | in `hooks-load.jsonl`, joined by `run`; Windows only |

The load probe (`scripts/hook-load.ps1`) takes several seconds, so it runs in the background and does not delay
the hook; its CPU value therefore includes the hook and the probe itself. `claude` counts Claude Code sessions,
`codex` all `codex.exe` processes; an idle process counts too. All scanners slow at once points to the machine,
TruffleHog alone to the network (it verifies secrets online).

## Comparing build hosts

To compare a GitHub runner with a local builder, deploy the same commit both ways several times:

- `nas-deploy.sh backend` (or `--slot auto`): the build time is the `Images` workflow, the download is `pull_image`.
- `nas-deploy.sh --local-build backend`: `build_local` and `push_local`.

Repeat for a code-only change, a dependency change (`uv.lock`) and a build without cache, and keep the
architecture in mind: the NAS is `amd64`, an Apple Silicon machine builds `arm64` natively and `amd64` only
through slow emulation.
