"""Replay labelled place-classification batches with the production classifier.

With no --model, score the captured baseline without making LLM calls.
Each --model adds one live run and may record paid usage without a document ID.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

FIXTURE = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "place_context_cases.json"


def evaluate_model(batches: list[dict], model: str) -> list[dict]:
    from library import place_context_classifier as classifier, prompt_templates

    template = prompt_templates.builtin(classifier.TASK, classifier.TASK)
    evaluations = []
    for batch in batches:
        candidates = [
            {"key": item["id"], "entity_text": item["candidate"], "surfaces": item["surfaces"],
             "context": item["context"], "following": item["following"]}
            for item in batch["candidates"]
        ]
        verdicts = classifier._classify_with_split(candidates, batch["title"], None, model, template)
        evaluations.append({
            "model": model,
            "system_prompt_sha256": hashlib.sha256(template.system.encode("utf-8")).hexdigest(),
            "prompt_version": template.label,
            "results": [
                {"id": verdict["key"], "class": verdict["predicted_class"],
                 "confidence": verdict["confidence"], "rationale": verdict["rationale"],
                 "prompt_version": verdict["prompt_version"]}
                for verdict in verdicts
            ],
        })
    return evaluations


def score(batches: list[dict], evaluations: list[dict]) -> dict:
    cases = []
    runs = []
    for batch, evaluation in zip(batches, evaluations, strict=True):
        runs.append({
            "document_id": batch["document_id"],
            **{key: value for key, value in evaluation.items() if key != "results"},
        })
        verdicts = {item["id"]: item for item in evaluation["results"]}
        for item in batch["candidates"]:
            if "expected" not in item:
                continue
            verdict = verdicts.get(item["id"], {})
            expected = item["expected"]
            predicted = verdict.get("class")
            confidence = verdict.get("confidence")
            cases.append({
                "document_id": batch["document_id"],
                "id": item["id"],
                "candidate": item["candidate"],
                "expected": expected,
                "predicted": predicted,
                "confidence": confidence,
                "rationale": verdict.get("rationale"),
                "prompt_version": verdict.get("prompt_version"),
                "correct": expected == predicted,
                "high_confidence_correct": expected == predicted and confidence == "high",
            })
    return {
        "runs": runs,
        "total": len(cases),
        "correct": sum(case["correct"] for case in cases),
        "high_confidence_correct": sum(case["high_confidence_correct"] for case in cases),
        "missing": sum(case["predicted"] is None for case in cases),
        "cases": cases,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", type=Path, default=FIXTURE)
    parser.add_argument("--model", action="append", default=[], help="Model ID, repeat to compare multiple models")
    args = parser.parse_args()
    batches = json.loads(args.dataset.read_text(encoding="utf-8"))["batches"]
    report = {
        "baseline": score(batches, [batch["baseline"] for batch in batches]),
        "evaluations": [score(batches, evaluate_model(batches, model)) for model in args.model],
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
