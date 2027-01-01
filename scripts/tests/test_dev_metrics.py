"""Tests of scripts/dev_metrics.py (run: cd backend && .venv/Scripts/python -m pytest ../scripts/tests/test_dev_metrics.py)."""

import importlib.util
import json
from pathlib import Path

spec = importlib.util.spec_from_file_location("dev_metrics", Path(__file__).parents[1] / "dev_metrics.py")
dev_metrics = importlib.util.module_from_spec(spec)
spec.loader.exec_module(dev_metrics)


def event(epoch, branch, kind, reason=""):
    return {"epoch": epoch, "branch": branch, "event": kind, "reason": reason}


def test_environment_waits_close_like_in_agent_log():
    events = [
        event(100, "a", "blocked", "queue"),
        event(150, "a", "blocked", "queue"),  # another attempt, same wait
        event(200, "b", "blocked", "deploy_lock"),
        event(300, "b", "acquired"),
        event(400, "a", "deploy_start"),
        event(500, "c", "blocked", "user_test"),  # not about the environment
        event(600, "c", "resumed", "user_test"),
        event(700, "d", "blocked", "queue"),  # never closed
    ]

    assert dev_metrics.waiting_intervals(events) == [("deploy_lock", "b", 200, 300), ("queue", "a", 100, 400)]


def test_parallel_waits_count_once():
    assert dev_metrics.union_seconds([(100, 400), (200, 300), (350, 500), (600, 700)]) == 500


def test_report_reads_both_logs(tmp_path, monkeypatch, capsys):
    logs = tmp_path / "logs"
    logs.mkdir()
    (logs / "waits.jsonl").write_text(
        "\n".join(json.dumps(e) for e in [event(1000, "deploy-combo-1-2", "blocked", "queue"),
                                          event(1900, "deploy-combo-1-2", "deploy_start")]) + "\nnot json\n",
        encoding="utf-8",
    )
    steps = [{"epoch": 1000, "branch": "x", "target": "slot1", "step": "pull_image", "service": "backend",
              "ms": ms, "ok": ok} for ms, ok in ((4000, True), (6000, True), (9000, False))]
    (logs / "deploy-steps.jsonl").write_text("\n".join(json.dumps(s) for s in steps), encoding="utf-8")
    monkeypatch.setenv("LENIE_AGENT_TASKS_DIR", str(tmp_path))

    assert dev_metrics.main(["--no-github"]) == 0

    out = capsys.readouterr().out
    assert "łącznie bez nakładania: 15 min" in out
    assert "deploy-combo-1-2" in out
    assert "5 s /     4 s / 2  nieudane: 1" in out


def test_hook_report_groups_runs_and_counts_failures(capsys):
    rows = [{"epoch": 10, "hook": "pre-commit", "ms": 4000, "code": 0},
            {"epoch": 20, "hook": "pre-commit", "ms": 8000, "code": 1},
            {"epoch": 999, "hook": "pre-push", "ms": 1000, "code": 0}]  # outside the period

    dev_metrics.report_hooks(rows, 0, 100)

    out = capsys.readouterr().out
    assert "pre-commit" in out and "razem 12 s" in out and "nieudane: 1" in out
    assert "pre-push" not in out


def test_hook_report_shows_scanners_and_load(capsys):
    rows = [{"epoch": 10, "run": "a", "hook": "pre-commit", "ms": 4000, "code": 0, "ram_start_mb": 3000,
             "items": 2, "scanners": {"gitleaks": 1.0}},
            {"epoch": 20, "run": "b", "hook": "pre-commit", "ms": 90000, "code": 0, "ram_start_mb": 500,
             "items": 3, "scanners": {"gitleaks": 20.0}}]
    load = [{"run": "a", "cpu": 20, "claude": 1, "codex": 0}, {"run": "b", "cpu": 95, "claude": 4, "codex": 0}]

    dev_metrics.report_hooks(rows, 0, 100, load)

    out = capsys.readouterr().out
    assert "gitleaks 10.5 / 20.0 s" in out
    assert "agenci 3+: 90 s" not in out and "agenci 3+: 2 min (1)" in out
    assert "wolny RAM 500 MB, CPU 95%" in out
