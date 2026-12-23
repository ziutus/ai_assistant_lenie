#!/usr/bin/env python3
"""One-off backfill: assign a dictionary type (``organization_types``) to organizations that have none.

For every untyped organization the model sees the name, aliases, description and up to two titles of documents that
mention it, and must pick ONE code from the dictionary or ``none`` (NER leftovers such as "ruch", "unive", a tool name,
a person with a title). Only an answer with ``confidence == "high"`` and a real code is written; everything else stays
untyped for a human. The ``country`` type is never assigned (it carries the state identity ``kraj-*`` and has its own
creation script), and an organization that already has a type is never touched.

Usage:
    cd backend
    PYTHONPATH=. python -X utf8 imports/organization_types_backfill.py                  # dry-run + CSV report
    PYTHONPATH=. python -X utf8 imports/organization_types_backfill.py --limit 60       # a sample
    PYTHONPATH=. python -X utf8 imports/organization_types_backfill.py --apply
"""

import argparse
import csv
import json
import logging
from pathlib import Path

from library.config_loader import load_config

cfg = load_config()  # noqa: F841 — side effect: populates os.environ for library modules

from sqlalchemy import text  # noqa: E402

from library.db.engine import get_session  # noqa: E402
from library.db.models import Organization  # noqa: E402
from library.organization_type_store import COUNTRY_TYPE, list_types  # noqa: E402
from library.default_models import DEFAULT_LLM_MODEL  # noqa: E402
from library import prompt_templates, review_prompt_provenance  # noqa: E402

logger = logging.getLogger(__name__)

DEFAULT_MODEL = DEFAULT_LLM_MODEL
BATCH = 12
NONE = "none"

def _model() -> str:
    return load_config().get("NER_CONTEXT_MODEL") or DEFAULT_MODEL


def _schema(codes: list[str]) -> dict:
    return {
        "type": "json_schema",
        "json_schema": {
            "name": "organization_type_backfill",
            "strict": True,
            "schema": {
                "type": "object",
                "properties": {"results": {"type": "array", "items": {
                    "type": "object",
                    "properties": {
                        "id": {"type": "integer"},
                        "type": {"type": "string", "enum": [*codes, NONE]},
                        "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
                    },
                    "required": ["id", "type", "confidence"],
                    "additionalProperties": False,
                }}},
                "required": ["results"],
                "additionalProperties": False,
            },
        },
    }


def _context(session, organization: Organization, with_titles: bool) -> dict:
    # Document titles may come from private documents: they are sent only to the in-house model, never to an
    # external provider (OpenRouter), which gets just the organization's name, aliases and short description.
    titles = session.execute(text(
        "SELECT d.title FROM document_organizations dorg JOIN documents d ON d.id = dorg.document_id "
        "WHERE dorg.organization_id = :id AND d.title IS NOT NULL ORDER BY d.id DESC LIMIT 2"
    ), {"id": organization.id}).scalars().all() if with_titles else []
    aliases = [a.alias for a in organization.aliases][:5] if hasattr(organization, "aliases") else []
    return {
        "name": organization.canonical_name,
        "aliases": aliases,
        "description": (organization.description or "")[:200],
        "documents": [t[:100] for t in titles],
    }


def classify(
    batch: list[dict], types: list, model: str, template: prompt_templates.ResolvedTemplate,
) -> tuple[dict[int, tuple[str, str]], str]:
    from library.ai import ai_ask

    catalog = "\n".join(f"- {t.code}: {t.label}" + (f" ({t.description})" if t.description else "") for t in types)
    prompt = prompt_templates.resolve_document_analysis_prompt(
        "organization_type_backfill", template, catalog=catalog, batch_json=json.dumps(batch, ensure_ascii=False),
    )
    response = ai_ask(
        prompt.user, model=model, temperature=0.0, max_token_count=900, system_prompt=prompt.system,
        response_format=_schema([t.code for t in types]), operation="organization_type_backfill", prompt_version=prompt.label,
    )
    payload = json.loads(response.response_text)
    answers = {int(r["id"]): (r["type"], r["confidence"]) for r in payload.get("results", []) if "id" in r}
    return answers, prompt.label


def main():
    parser = argparse.ArgumentParser(description="Assign dictionary types to untyped organizations (LLM).")
    parser.add_argument("--apply", action="store_true", help="Write high-confidence types (default: dry-run)")
    parser.add_argument("--limit", type=int, help="Max organizations to process")
    parser.add_argument("--report", default="tmp/organization_types_report.csv")
    parser.add_argument("--model", help="LLM model id (default: NER_CONTEXT_MODEL / Bielik)")
    args = parser.parse_args()
    model = args.model or _model()
    with_titles = not model.startswith("openrouter/")
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")

    session = get_session()
    try:
        types = [t for t in list_types(session) if t.code != COUNTRY_TYPE]
        codes = {t.code for t in types}
        query = session.query(Organization).filter(Organization.organization_type.is_(None)).order_by(Organization.id)
        if args.limit:
            query = query.limit(args.limit)
        organizations = query.all()
        logger.info("%d untyped organizations, model %s", len(organizations), model)

        template = prompt_templates.load_active_prompt("organization_type_backfill", "organization_type_backfill")
        rows, applied, kept = [], 0, 0
        for start in range(0, len(organizations), BATCH):
            chunk = organizations[start:start + BATCH]
            batch = [{"id": i, **_context(session, o, with_titles)} for i, o in enumerate(chunk)]
            try:
                answers, version = classify(batch, types, model, template)
            except Exception as exc:  # one bad batch must not stop the run; those stay untyped
                logger.warning("batch at %d failed: %s", start, exc)
                answers, version = {}, None
            for i, organization in enumerate(chunk):
                code, confidence = answers.get(i, (NONE, "low"))
                write = code in codes and confidence == "high"
                rows.append((organization.id, organization.canonical_name, code, confidence,
                             "yes" if write else "", version if i in answers else None))
                if write and args.apply:
                    current = session.get(Organization, organization.id, populate_existing=True, with_for_update=True)
                    if current is None or current.organization_type is not None:
                        kept += 1
                        continue
                    current.organization_type = code
                    review_prompt_provenance.remember(current, {"organization_type": version})
                    applied += 1
                elif not write:
                    kept += 1
            if args.apply:
                session.commit()
            logger.info("%d/%d", min(start + BATCH, len(organizations)), len(organizations))

        path = Path(args.report)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle, delimiter=";")
            writer.writerow(["id", "name", "type", "confidence", "would_write", "prompt_version"])
            writer.writerows(rows)
        would = sum(1 for r in rows if r[4])
        logger.info("%s: %d to write, %d left untyped; report %s",
                    "APPLIED" if args.apply else "DRY-RUN", applied if args.apply else would, kept, path)
    finally:
        session.close()


if __name__ == "__main__":
    main()
