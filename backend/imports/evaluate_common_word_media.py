"""Evaluate common-word media verdicts; no application DB writes (ai_ask may log usage).

PYTHONPATH=. python imports/evaluate_common_word_media.py [--model M] [--repeat N]
Filtered cases are reported separately: they exercise the deterministic gate, not a model verdict.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from library import common_word_media as classifier

FIXTURE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "common_word_media_cases.json"


def load_cases(path: Path = FIXTURE) -> list[dict]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data["cases"]


def run_once(cases: list[dict], model: str) -> list[dict]:
    results = []
    for case in cases:
        candidates = classifier.find_candidates(case["context"])
        answers = classifier.classify_common_word_media(case["context"], model=model)
        predicted = answers[0]["predicted_class"] if answers else ("missing" if candidates else "filtered")
        accepted = any(answer["is_television"] for answer in answers)
        results.append({**case, "predicted": predicted, "accepted": accepted,
                        "correct": accepted == (case["expected"] == "television"),
                        "confidence": answers[0]["confidence"] if answers else ""})
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", default=None)
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be positive")
    cases = load_cases()
    model = args.model or classifier._model()
    print(f"model={model} cases={len(cases)} repeat={args.repeat}")
    for run in range(1, args.repeat + 1):
        results = run_once(cases, model)
        for item in results:
            print(f"{item['id']} ({item['origin']}): expected={item['expected']} "
                  f"result={item['predicted']}/{item['confidence']} accepted={item['accepted']}")
        judged = [item for item in results if item["predicted"] != "filtered"]
        exact = sum(item["predicted"] == item["expected"] for item in judged)
        correct = sum(item["correct"] for item in results)
        print(f"run {run}: pipeline accuracy={correct}/{len(results)}; "
              f"verdict accuracy={exact}/{len(judged)}; "
              f"missing={sum(item['predicted'] == 'missing' for item in results)}")


if __name__ == "__main__":
    main()
