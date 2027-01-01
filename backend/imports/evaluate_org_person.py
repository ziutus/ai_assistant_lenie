"""Evaluate org-to-person conversion with the real model and production two-pass confirmation.

From backend: PYTHONPATH=. python imports/evaluate_org_person.py --model M --repeat 2 --verbose
Calls record model usage, without a document id.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import random
from collections import Counter
from pathlib import Path

from library import org_person_classifier as classifier, prompt_templates

FIXTURE = Path(__file__).resolve().parent.parent / "tests" / "fixtures" / "org_person_cases.json"


def load_cases(path: Path = FIXTURE) -> tuple[str, list[dict]]:
    data = json.loads(path.read_text(encoding="utf-8"))
    return data.get("title", ""), data["cases"]


def evaluation_template(system: str | None = None) -> prompt_templates.ResolvedTemplate:
    template = prompt_templates.builtin(classifier.TASK, classifier.TASK)
    if system is None:
        return template
    digest = hashlib.sha256(system.encode("utf-8")).hexdigest()[:24]
    return prompt_templates.ResolvedTemplate(
        None, f"{classifier.TASK}-file-{digest}", "{{ " + json.dumps(system, ensure_ascii=False) + " }}",
        template.user,
    )


def run_once(title: str, cases: list[dict], model: str, single_pass: bool = False, *, template=None) -> list[dict]:
    """One pass over every case; returns the cases with `predicted`, `confidence`, `dropped`, `rationale`."""
    candidates = [{"entity_text": case["candidate"], "context": case["context"]} for case in cases]
    if template is None:
        template = evaluation_template()
    if single_pass:
        answers = classifier._classify_all(candidates, title, None, model, template)
    else:
        answers = classifier.classify_candidates(candidates, title, None, model, template=template)
    by_text = {answer["entity_text"]: answer for answer in answers}
    results = []
    for case in cases:
        answer = by_text.get(case["candidate"])
        results.append({
            **case,
            "predicted": answer["predicted_class"] if answer else "missing",
            "confidence": answer["confidence"] if answer else "",
            "dropped": bool(answer and answer["dropped"]),
            "rationale": answer["rationale"] if answer else "",
            "prompt_version": answer["prompt_version"] if answer else None,
            "confirmation_prompt_version": answer.get("confirmation_prompt_version") if answer else None,
        })
    return results


def score(results: list[dict]) -> dict:
    """Harmful: any non-person converted; missed: person not converted."""
    harmful = [r for r in results if r["expected"] != "person" and r["dropped"]]
    missed = [r for r in results if r["expected"] == "person" and not r["dropped"]]
    return {
        "total": len(results),
        "harmful_conversions": len(harmful),
        "missed_conversions": len(missed),
        "missing": sum(1 for r in results if r["predicted"] == "missing"),
        "confusion": dict(Counter((r["expected"], r["predicted"], r["confidence"]) for r in results)),
        "harmful": [r["candidate"] for r in harmful],
        "missed": [r["candidate"] for r in missed],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--model", default=None, help="model id (default: NER_ORG_PERSON_MODEL / openrouter/google/gemma-4-31b-it)")
    parser.add_argument("--prompt-file", default=None, help="file with an alternative system prompt")
    parser.add_argument("--repeat", type=int, default=1)
    parser.add_argument("--single-pass", action="store_true", help="skip the confirming second pass")
    parser.add_argument("--shuffle", action="store_true",
                        help="a different batch composition on every run (a verdict depends on the neighbours)")
    parser.add_argument("--verbose", action="store_true", help="print every wrong verdict with its rationale")
    args = parser.parse_args()

    system = Path(args.prompt_file).read_text(encoding="utf-8").strip() if args.prompt_file else None
    template = evaluation_template(system)
    model = args.model or classifier._model()
    title, cases = load_cases()
    print(f"model={model} prompt={template.label} cases={len(cases)} "
          f"batch={classifier.MAX_CANDIDATES_PER_CALL} repeat={args.repeat}")
    for run in range(1, args.repeat + 1):
        order = random.Random(run).sample(cases, len(cases)) if args.shuffle else cases
        results = run_once(title, order, model, single_pass=args.single_pass, template=template)
        summary = score(results)
        print(f"run {run}: harmful_conversions={summary['harmful_conversions']} missed_conversions={summary['missed_conversions']} "
              f"missing={summary['missing']} of {summary['total']}")
        print("   harmful:", summary["harmful"])
        print("   missed: ", summary["missed"])
        if args.verbose:
            for r in results:
                wrong = (r["expected"] != "person" and r["dropped"]) or (r["expected"] == "person" and not r["dropped"])
                if wrong:
                    print(f"   - {r['candidate']}: {r['predicted']}/{r['confidence']} :: {r['rationale']}")


if __name__ == "__main__":
    main()
