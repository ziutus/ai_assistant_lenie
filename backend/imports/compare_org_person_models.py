"""Export public NER candidates and compare models; keep all outputs outside Git."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
from threading import Lock
from time import perf_counter
from unittest.mock import patch

from imports.evaluate_org_person import evaluation_template
from imports.relation_extraction_eval import validate_output_path
from library import org_person_classifier as classifier
from library.org_ambiguous_words import PUBLIC_DOCUMENT_TYPES

OPTIONS = {
    "person": "imię lub nazwisko jednego konkretnego człowieka",
    "organization": "firma, urząd, instytucja, medium, partia, sojusz, gang lub grupa zbrojna",
    "place": "miasto, kraj lub region",
    "group": "członek lub członkowie partii, narodu albo wyznania, np. Republikanin",
    "thing": "statek, tankowiec, produkt, program lub ustawa",
    "phrase": "zwykły wyraz lub zwrot (np. z kretesem) albo sklejka dwóch nazw",
    "uncertain": "kontekst nie pozwala rozstrzygnąć",
}
DEFAULT_LABELS = Path(__file__).resolve().parents[1] / "tests/fixtures/org_person_real_labels.json"


def export_dataset(document_ids, base_url, *, get=None):
    if get is None:
        from requests import get
    headers = {"x-api-key": os.environ["LENIE_API_KEY"]}
    documents = []
    for document_id in dict.fromkeys(document_ids):
        def fetch(endpoint):
            response = get(f"{base_url.rstrip('/')}/{endpoint}", params={"id": document_id},
                           headers=headers, timeout=60)
            response.raise_for_status()
            return response.json()

        doc = fetch("website_get")
        if doc.get("document_type") not in PUBLIC_DOCUMENT_TYPES:
            print(f"Skipping document {document_id}: non-public or unknown type")
            continue
        entities = fetch("website_entities")["entities"].get("orgName", [])
        groups = {
            ("orgName", row["text"]): {"count": row.get("count", 0), "variants": row.get("variants") or []}
            for row in entities
            if not row.get("organization_description") and not row.get("organization_type")
            and row.get("source") != "manual"
        }
        # Registry metadata has already been checked above; export never opens a DB session.
        with patch("library.organization_registry.resolve_alias", return_value=None):
            candidates = classifier._candidate_payloads(None, doc.get("text") or doc.get("text_md") or "", groups)
        documents.append({"document_id": document_id, "title": doc.get("title") or "",
                          "candidates": [{k: c[k] for k in ("entity_text", "context")} for c in candidates]})
    return {"created_on": datetime.now(timezone.utc).isoformat(), "documents": documents}


def occurrences(dataset):
    rows, seen = [], set()
    for doc in dataset["documents"]:
        for candidate in doc["candidates"]:
            key = (doc["document_id"], candidate["entity_text"])
            if key in seen:
                raise ValueError("Duplicate (document, name) in dataset")
            seen.add(key)
            rows.append({"document_id": key[0], "name": key[1], "title": doc["title"],
                         "context": candidate["context"]})
    return rows


def field(value, name):
    return value.get(name) if isinstance(value, dict) else getattr(value, name, None)


def cost_amount(usage):
    cost = field(usage, "cost")
    amount = field(cost, "amount") if not isinstance(cost, (int, float)) else cost
    try:
        value = float(amount)
        return value if math.isfinite(value) and value >= 0 else None
    except (ValueError, TypeError):
        return None


def probability(answer, selected):
    probabilities = answer.get("probabilities")
    value = probabilities.get(selected) if isinstance(probabilities, dict) else None
    if value is None:
        value = answer.get("confidence")
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1:
        return value
    return None


def decision_results(items, model, choose):
    def run(item):
        costs, errors = [], []
        for _attempt in range(2):
            try:
                selected, answer = choose(
                    f"Tytuł: {item['title']}\nFragment transkrypcji (nazwy bywają przekręcone):\n{item['context']}",
                    f"Czym w tym fragmencie jest „{item['name']}”?", OPTIONS, model=model,
                )
                costs.append(cost_amount(answer.get("usage")))
                if selected not in OPTIONS:
                    raise ValueError("Invalid selected class")
                return {"selected": selected, "probability": probability(answer, selected)}, costs, errors
            except (Exception, SystemExit) as exc:
                costs.append(None)
                errors.append(type(exc).__name__)  # Never persist provider errors containing contexts.
        return None, costs, errors

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(run, items))
    return ([r[0] for r in results], [cost for r in results for cost in r[1]],
            [error for r in results for error in r[2]])


def llm_results(dataset, items, model, ask, template):
    costs, errors, answers = [], [], {}
    lock = Lock()

    def tracked(*args, **kwargs):
        try:
            response = ask(*args, **kwargs)
        except (Exception, SystemExit) as exc:
            with lock:
                costs.append(None)
                errors.append(type(exc).__name__)
            raise
        with lock:
            costs.append(cost_amount(field(response, "usage")))
        return response

    with patch("library.ai.ai_ask", side_effect=tracked):
        for doc in dataset["documents"]:
            try:
                results = classifier.classify_candidates(
                    doc["candidates"], doc["title"], doc["document_id"], model, template=template,
                )
                for result in results:
                    answers[(doc["document_id"], result["entity_text"])] = {
                        "converted": bool(result["dropped"]), "prompt_version": result.get("prompt_version"),
                        "confirmation_prompt_version": result.get("confirmation_prompt_version"),
                    }
            except (Exception, SystemExit) as exc:
                errors.append(type(exc).__name__)
                costs.append(None)
    return [answers.get((r["document_id"], r["name"])) for r in items], costs, errors


def score(items, answers, labels, threshold=None):
    detail = []
    for item, answer in zip(items, answers, strict=True):
        converted = bool(answer and (answer.get("converted", False) if threshold is None else
                         answer["selected"] == "person" and
                         (answer["probability"] is None or answer["probability"] >= threshold)))
        detail.append({"document_id": item["document_id"], "name": item["name"],
                       "label": labels.get(item["name"]), "converted": converted, "answered": answer is not None,
                       "prompt_version": answer.get("prompt_version") if answer else None,
                       "confirmation_prompt_version": answer.get("confirmation_prompt_version") if answer else None})
    wrong = [r for r in detail if r["converted"] and r["label"] and r["label"] != "person"]
    unlabelled = [r for r in detail if r["converted"] and not r["label"]]
    missed = [r for r in detail if not r["converted"] and r["label"] == "person"]
    def names(rows):
        return [{"document_id": r["document_id"], "name": r["name"]} for r in rows]

    answered = sum(r["answered"] for r in detail)
    return {"converted": sum(r["converted"] for r in detail),
            "correct": sum(r["converted"] and r["label"] == "person" for r in detail),
            "wrong": len(wrong), "wrong_names": names(wrong), "unlabelled": names(unlabelled),
            "missed": len(missed), "missed_names": names(missed),
            "answered": answered, "total": len(detail), "failed": len(detail) - answered, "occurrences": detail}


def compare(dataset, models, labels, thresholds, *, ask=None, choose=None, prompt=None):
    from library.ai import ai_ask
    from library.fabryka_client import choose_openrouter

    items = occurrences(dataset)
    rows = []
    template = evaluation_template(prompt)
    for model in models:
        start = perf_counter()
        decision = model.startswith("decision:")
        try:
            if decision:
                answers, costs, errors = decision_results(items, model.removeprefix("decision:"),
                                                         choose or choose_openrouter)
            else:
                answers, costs, errors = llm_results(dataset, items, model, ask or ai_ask, template)
        except (Exception, SystemExit) as exc:
            answers, costs, errors = [None] * len(items), [None], [type(exc).__name__]
        seconds = perf_counter() - start
        for threshold in thresholds if decision else [None]:
            row = score(items, answers, labels, threshold)
            row.update(model=model, threshold=threshold, seconds=seconds, errors=errors,
                       prompt_version=None if decision else template.label,
                       cost="unknown" if any(c is None for c in costs) else sum(costs))
            rows.append(row)
    return rows


def markdown(rows):
    def cell(value):
        return str(value).replace("|", "\\|").replace("\n", " ").replace("\r", " ")

    def table_row(values):
        return "| " + " | ".join(map(cell, values)) + " |"

    lines = ["# Org-to-person model comparison", "",
             "Counts are per (document, name). Unlabelled lists converted occurrences without labels.",
             "Failed counts unanswered occurrences; errors also include failed attempts. Thresholds reuse the same calls.",
             "", "| Row | Model | Threshold | Converted | Correct | Wrong | Unlabelled | Missed | Answered/total | Failed | Cost | Seconds |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for index, row in enumerate(rows, 1):
        lines.append(table_row([index, row["model"], row["threshold"], row["converted"], row["correct"],
                                row["wrong"], len(row["unlabelled"]), row["missed"],
                                f"{row['answered']}/{row['total']}", row["failed"], row["cost"], round(row["seconds"], 3)]))
    for index, row in enumerate(rows, 1):
        lines.extend(["", f"## Row {index}"])
        if label := row.get("prompt_version"):
            lines.append(f"- Prompt version: {label}")
        for kind in ("wrong_names", "unlabelled", "missed_names"):
            lines.append(f"- {kind}: " + "; ".join(f"{r['document_id']}: {cell(r['name'])}" for r in row[kind]))
        if row["errors"] or row["failed"]:
            lines.append(f"- Failures: {row['failed']} unanswered; attempt errors: {', '.join(row['errors']) or 'none reported'}. Continued with other models.")
    lines.extend(["", "## Per-occurrence conversions", "",
                  table_row(["Document", "Name", "Label", *range(1, len(rows) + 1)]),
                  table_row(["---"] * (3 + len(rows)))])
    if rows:
        for index, item in enumerate(rows[0]["occurrences"]):
            converted = [row["occurrences"][index]["converted"] for row in rows]
            if item["label"] or any(converted):
                lines.append(table_row([item["document_id"], item["name"], item["label"] or "unlabelled",
                                        *["yes" if value else "no" for value in converted]]))
    return "\n".join(lines) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--export", action="store_true")
    mode.add_argument("--dataset", type=Path)
    parser.add_argument("--documents", type=int, nargs="+")
    parser.add_argument("--out")
    parser.add_argument("--base-url", default="http://192.168.200.7:5055")
    parser.add_argument("--models", nargs="+")
    parser.add_argument("--out-dir")
    parser.add_argument("--labels", type=Path, default=DEFAULT_LABELS)
    parser.add_argument("--prompt-file", type=Path)
    parser.add_argument("--thresholds", nargs="+", type=float, default=[0, 0.6, 0.9, 0.95])
    args = parser.parse_args(argv)
    try:
        if args.export:
            if not args.documents or not args.out or any(doc <= 0 for doc in args.documents):
                parser.error("--export requires positive --documents and --out")
            out = validate_output_path(args.out)
            dataset = export_dataset(args.documents, args.base_url)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(dataset, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        else:
            if not args.models or not args.out_dir:
                parser.error("--dataset requires --models and --out-dir")
            if any(not 0 <= t <= 1 for t in args.thresholds):
                parser.error("thresholds must be between 0 and 1")
            out = validate_output_path(args.out_dir)
            result_path = validate_output_path(out / "results.json")
            report_path = validate_output_path(out / "report.md")
            dataset = json.loads(args.dataset.read_text(encoding="utf-8"))
            labels = json.loads(args.labels.read_text(encoding="utf-8"))["labels"]
            prompt = args.prompt_file.read_text(encoding="utf-8") if args.prompt_file else None
            rows = compare(dataset, args.models, labels, args.thresholds, prompt=prompt)
            out.mkdir(parents=True, exist_ok=True)
            result_path.write_text(json.dumps({"rows": rows}, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            report_path.write_text(markdown(rows), encoding="utf-8")
    except ValueError as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
