#!/usr/bin/env python3
"""Development cycle metrics: waiting for the NAS, combined deploys, PR lead time, CI, deploy step and git hook times.

    python scripts/dev_metrics.py --days 30
    python scripts/dev_metrics.py --split 2026-12-31      # before and after a change, side by side in turn

Sources: <agent-tasks>/logs/waits.jsonl (agent-log.sh), <agent-tasks>/logs/deploy-steps.jsonl (nas-deploy.sh),
<agent-tasks>/logs/hooks.jsonl and hooks-load.jsonl (hook-timing.sh)
and, unless --no-github, the `gh` CLI. Standard library only. See docs/CICD/deploy-metrics.md.
"""

import argparse
import datetime as dt
import json
import os
import re
import statistics
import subprocess
import sys
from collections import defaultdict
from pathlib import Path

# Waiting because the test environment is taken; waiting for the user or CI is a different thing.
ENVIRONMENT_REASONS = ("queue", "overwrite_conflict", "deploy_lock")
COMBINED_BRANCH = re.compile(r"combo|^deploy/")


def read_jsonl(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return rows


def tasks_dir() -> Path:
    if os.environ.get("LENIE_AGENT_TASKS_DIR"):
        return Path(os.environ["LENIE_AGENT_TASKS_DIR"])
    common = subprocess.run(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"],
        cwd=Path(__file__).parent, capture_output=True, text=True, check=False,
    ).stdout.strip()
    return Path(common).parent.parent / "agent-tasks"


def waiting_intervals(events: list[dict]) -> list[tuple[str, str, int, int]]:
    """(reason, branch, start, end) of closed environment waits, with the closing rules of agent-log.sh."""
    open_: dict[tuple[str, str], int] = {}
    closed = []

    def close(branch: str, reason: str, end: int) -> None:
        start = open_.pop((branch, reason), None)
        if start is not None:
            closed.append((reason, branch, start, end))

    for event in sorted(events, key=lambda e: e["epoch"]):
        branch, reason, kind, when = event["branch"], event["reason"], event["event"], event["epoch"]
        if kind == "blocked" and reason in ENVIRONMENT_REASONS:
            open_.setdefault((branch, reason), when)
        elif kind == "resumed":
            close(branch, reason, when)
        elif kind == "acquired":
            close(branch, "deploy_lock", when)
        elif kind == "deploy_start":
            close(branch, "overwrite_conflict", when)
            close(branch, "queue", when)
    return closed


def union_seconds(spans: list[tuple[int, int]]) -> int:
    """Total covered time: parallel waits of several agents count once."""
    total, reached = 0, 0
    for start, end in sorted(spans):
        start = max(start, reached)
        if end > start:
            total += end - start
        reached = max(reached, end)
    return total


def percentile(values: list[float], fraction: float) -> float:
    ordered = sorted(values)
    return ordered[int(fraction * (len(ordered) - 1))]


def epoch(iso: str) -> float:
    return dt.datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def duration(seconds: float) -> str:
    if seconds < 90:
        return f"{seconds:.0f} s"
    if seconds < 5400:
        return f"{seconds / 60:.0f} min"
    return f"{seconds / 3600:.1f} h"


def gh(*args: str):
    result = subprocess.run(["gh", *args], capture_output=True, text=True, encoding="utf-8", check=False)
    if result.returncode != 0:
        print(f"  (gh niedostępne: {result.stderr.strip()[:120]})")
        return None
    return json.loads(result.stdout)


def report_waiting(events: list[dict], since: float, until: float) -> None:
    print("\nCzekanie na środowisko testowe (dziennik oczekiwań)")
    logged = [e["epoch"] for e in events if since <= e["epoch"] < until]
    if not logged:
        print("  brak zapisów w tym okresie")
        return
    days = max(1.0, (max(logged) - min(logged)) / 86400)
    waits = [w for w in waiting_intervals(events) if since <= w[2] < until]
    covered = union_seconds([(w[2], w[3]) for w in waits])
    print(f"  dni w dzienniku: {days:.1f}; przypadków: {len(waits)}, w tym ponad 10 min: "
          f"{sum(1 for w in waits if w[3] - w[2] > 600)}")
    print(f"  łącznie bez nakładania: {duration(covered)}, średnio {duration(covered / days)} na dzień")
    for reason in ENVIRONMENT_REASONS:
        spans = [w[3] - w[2] for w in waits if w[0] == reason]
        if spans:
            print(f"    {reason:20} {len(spans):3}  razem {duration(sum(spans)):>7}  najdłużej {duration(max(spans))}")


def report_combined(rows: list[dict], since: float, until: float) -> None:
    branches = sorted({r.get("branch", "") for r in rows
                       if since <= r["epoch"] < until and COMBINED_BRANCH.search(r.get("branch", ""))})
    print(f"\nGałęzie łączone i wdrożeniowe (combo, deploy/...): {len(branches)}")
    if branches:
        print("  " + ", ".join(branches))


def report_steps(rows: list[dict], since: float, until: float) -> None:
    print("\nKroki wdrożeń (nas-deploy.sh), udane: mediana / p90 / liczba")
    groups = defaultdict(list)
    failed = defaultdict(int)
    for row in rows:
        if not since <= row["epoch"] < until:
            continue
        key = ("slot" if row["target"].startswith("slot") else row["target"], row["step"], row["service"])
        if row["step"] == "total":
            key = (key[0], "total", "")
        if row["ok"]:
            groups[key].append(row["ms"] / 1000)
        else:
            failed[key] += 1
    if not groups and not failed:
        print("  brak zapisów w tym okresie")
    for key in sorted(groups.keys() | failed.keys()):
        values = groups.get(key)
        timing = (f"{duration(statistics.median(values)):>7} / {duration(percentile(values, 0.9)):>7} / {len(values)}"
                  if values else "      -")
        errors = f"  nieudane: {failed[key]}" if failed.get(key) else ""
        print(f"  {key[0]:5} {key[1]:14} {key[2]:28} {timing}{errors}")


def report_hooks(rows: list[dict], since: float, until: float, load: list[dict] = ()) -> None:
    print("\nHooki git (hook-timing.sh): mediana / p90 / liczba, łącznie")
    groups = defaultdict(list)
    for row in rows:
        if since <= row["epoch"] < until:
            groups[row["hook"]].append(row)
    if not groups:
        print("  brak zapisów w tym okresie")
    for hook, runs in sorted(groups.items()):
        values = [r["ms"] / 1000 for r in runs]
        failed = sum(1 for r in runs if r["code"] != 0)
        errors = f"  nieudane: {failed}" if failed else ""
        print(f"  {hook:12} {duration(statistics.median(values)):>7} / {duration(percentile(values, 0.9)):>7} / "
              f"{len(values)}, razem {duration(sum(values))}{errors}")
        report_hook_load(runs, {r["run"]: r for r in load})


def report_hook_load(runs: list[dict], load: dict[str, dict]) -> None:
    """Medians that tell the causes of slow runs apart; runs logged without these fields are skipped."""
    scanners = defaultdict(list)
    for run in runs:
        for name, seconds in run.get("scanners", {}).items():
            scanners[name].append(seconds)
    if scanners:
        print("    skanery (mediana / maks): " + ", ".join(
            f"{name} {statistics.median(v):.1f} / {max(v):.1f} s" for name, v in sorted(scanners.items())))
    slow = percentile([r["ms"] for r in runs], 0.75)
    groups = {"agenci 0-1": [], "agenci 2": [], "agenci 3+": []}
    speed = {"wolne (najwolniejsza 1/4)": [], "pozostałe": []}
    for run in runs:
        probe = load.get(run.get("run"))
        if probe:
            agents = probe["claude"]
            groups["agenci 0-1" if agents < 2 else "agenci 2" if agents == 2 else "agenci 3+"].append(run["ms"] / 1000)
        if run.get("ram_start_mb") is not None:
            speed["wolne (najwolniejsza 1/4)" if run["ms"] > slow else "pozostałe"].append((run, probe))
    if any(groups.values()):
        print("    mediana wg liczby sesji Claude: " + ", ".join(
            f"{name}: {duration(statistics.median(v))} ({len(v)})" for name, v in groups.items() if v))
    for name, pairs in speed.items():
        if not pairs:
            continue
        cpu = [p["cpu"] for _, p in pairs if p]
        items = [r["items"] for r, _ in pairs if r.get("items") is not None]
        print(f"    {name}: {len(pairs)}, wolny RAM {statistics.median(r['ram_start_mb'] for r, _ in pairs):.0f} MB"
              + (f", CPU {statistics.median(cpu):.0f}%" if cpu else "")
              + (f", plików/commitów {statistics.median(items):.0f}" if items else ""))


def report_pull_requests(since: float, until: float) -> None:
    print("\nPR od otwarcia do scalenia")
    prs = gh("pr", "list", "--state", "merged", "--limit", "500", "--json", "createdAt,mergedAt")
    if prs is None:
        return
    hours = [(epoch(p["mergedAt"]) - epoch(p["createdAt"])) for p in prs if since <= epoch(p["mergedAt"]) < until]
    if hours:
        print(f"  liczba {len(hours)}, mediana {duration(statistics.median(hours))}, p90 {duration(percentile(hours, 0.9))}")
    else:
        print("  brak scalonych PR w tym okresie")


def report_ci(since: float, until: float) -> None:
    print("\nGitHub Actions (udane, pierwsza próba, ostatnie 100 przebiegów): mediana / p90 / liczba")
    for workflow in ("images.yml", "tests.yml"):
        data = gh("api", f"repos/{{owner}}/{{repo}}/actions/workflows/{workflow}/runs?per_page=100")
        if data is None:
            return
        values = [epoch(r["updated_at"]) - epoch(r["run_started_at"]) for r in data["workflow_runs"]
                  if r["conclusion"] == "success" and r["run_attempt"] == 1
                  and since <= epoch(r["created_at"]) < until]
        if values:
            print(f"  {workflow:12} {duration(statistics.median(values)):>7} / "
                  f"{duration(percentile(values, 0.9)):>7} / {len(values)}")
        else:
            print(f"  {workflow:12} brak w tym okresie")


def day(text: str) -> float:
    return dt.datetime.strptime(text, "%Y-%m-%d").timestamp()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--days", type=int, help="only the last N days")
    parser.add_argument("--since", type=day, help="YYYY-MM-DD")
    parser.add_argument("--until", type=day, help="YYYY-MM-DD (exclusive)")
    parser.add_argument("--split", type=day, help="YYYY-MM-DD: report the time before and after it separately")
    parser.add_argument("--no-github", action="store_true", help="only the local logs")
    args = parser.parse_args(argv)

    now = dt.datetime.now().timestamp()
    since = args.since or (now - args.days * 86400 if args.days else 0)
    until = args.until or float("inf")
    if args.split:
        periods = [("przed", since, args.split), ("po", args.split, until)]
    else:
        periods = [("", since, until)]

    logs = tasks_dir() / "logs"
    events = read_jsonl(logs / "waits.jsonl")
    steps = read_jsonl(logs / "deploy-steps.jsonl")
    hooks = read_jsonl(logs / "hooks.jsonl")
    hook_load = read_jsonl(logs / "hooks-load.jsonl")
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")

    for label, start, end in periods:
        if label:
            print(f"\n=== {label} {dt.date.fromtimestamp(args.split)} ===")
        report_waiting(events, start, end)
        report_combined(events + steps, start, end)
        report_steps(steps, start, end)
        report_hooks(hooks, start, end, hook_load)
        if not args.no_github:
            report_pull_requests(start, end)
            report_ci(start, end)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
