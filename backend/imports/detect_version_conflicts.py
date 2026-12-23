"""Compare models on one or more public documents without writing to the database.

Run from backend/: PYTHONPATH=. python -X utf8 imports/detect_version_conflicts.py 11355 [--model ...]
"""

import argparse
import json
import os
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import requests

from library.pr_analysis import RESPONSE_FORMAT, analyze


def fetch_document(doc_id: int, base_url: str) -> dict:
    response = requests.get(f"{base_url}/website_get", params={"id": doc_id},
                            headers={"x-api-key": os.environ["LENIE_API_KEY"]}, timeout=30)
    response.raise_for_status()
    return response.json()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("doc_ids", type=int, nargs="*")
    parser.add_argument("--file", action="append", default=[], help="document JSON saved earlier (no API call)")
    parser.add_argument("--model", action="append", help="repeat to compare models")
    parser.add_argument("--base-url", default="http://192.168.200.7:5055")
    args = parser.parse_args()

    from library import prompt_templates
    from library.ai import ai_ask
    from library.default_models import BIELIK_MODEL

    task = prompt_templates.TASK_PR_ANALYSIS
    template = prompt_templates.load_active_prompt(task, prompt_templates.PR_VARIANT)
    usage = []

    def ask(prompt: str, model: str) -> str:
        response = ai_ask(prompt, model, temperature=0.1, max_token_count=4000, store_payload=False,
                          operation="version_conflict_prototype", response_format=RESPONSE_FORMAT,
                          prompt_version=template.label)
        usage.append((response.prompt_tokens, response.completion_tokens))
        return response.response_text

    with ExitStack() as stack:
        stack.enter_context(patch("library.external_service_events.record_external_service_event"))
        stack.enter_context(patch("library.ai._record_usage", return_value=None))
        documents = [json.loads(Path(path).read_text(encoding="utf-8")) for path in args.file]
        documents += [fetch_document(doc_id, args.base_url) for doc_id in args.doc_ids]
        for document in documents:
            for model in args.model or [BIELIK_MODEL]:
                try:
                    usage.clear()
                    result = analyze(document, model, ask, template=template)
                    result["reference_date"] = result["reference_date"].isoformat()
                except Exception as error:  # one bad model answer must not stop the comparison
                    result = {"prompt_version": template.label, "error": f"{type(error).__name__}: {error}"}
                print(json.dumps({"doc_id": document.get("id"), "title": document.get("title"), "model": model,
                                  "tokens": usage[-1] if usage else None, **result}, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
