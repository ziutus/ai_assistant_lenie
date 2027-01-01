"""Chapter-local common organization nouns; never registry aliases or row variants."""

from __future__ import annotations

import json
import logging
import re

from library.prompt_templates import load_active_prompt, resolve_document_analysis_prompt
from library.article_tagging import DEFAULT_TAGGING_MODEL
from library.config_loader import load_config
from library.llm_parallel import map_llm_calls
from library.transcript_chapter_boundaries import parse_sections

TASK = "ner_org_bare_head_verification"
logger = logging.getLogger(__name__)
HEAD_FORMS = {"koalicja": ("koalicja", "koalicji", "koalicję", "koalicją", "koalicjo")}
MAX_MENTIONS = 12


def _pattern(forms):
    return re.compile(r"(?<!\w)(?:" + "|".join(
        r"\s+".join(re.escape(word) for word in form.split()) for form in forms
    ) + r")(?!\w)", re.IGNORECASE)


def _snippet(text, start, end, window):
    return " ".join(text[max(0, start - window):end + window].split())


def find_batches(rows, text):
    """Return bounded chapter/row batches, using indexes rather than ORM objects in workers."""
    batches = []
    for forms in HEAD_FORMS.values():
        head = _pattern(forms)
        eligible = {}
        for index, row in enumerate(rows):
            if row.entity_type != "orgName":
                continue
            names = [row.entity_text, *(row.variants or [])]
            full = [name for name in names if len(name.split()) > 1 and head.match(name)]
            if full:
                eligible[index] = (_pattern(full), _pattern(names))
        for section in parse_sections(text):
            body = section.body
            present = [index for index, (full, _) in eligible.items() if full.search(body)]
            if len(present) != 1:
                continue
            index = present[0]
            spans = [match.span() for match in eligible[index][1].finditer(body)]
            mentions = []
            for match in head.finditer(body):
                start, end = match.span()
                if any(left <= start and end <= right for left, right in spans):
                    continue
                following = re.match(r"\s+(\w+)", body[end:])
                if following and following[1][0].isupper():
                    continue
                mentions.append({"form": match[0], "quote": _snippet(body, start, end, 30),
                                 "context": " ".join((
                                     body[max(0, start - 200):start] + "[[" + body[start:end] + "]]"
                                     + body[end:end + 200]
                                 ).split())})
            for offset in range(0, len(mentions), MAX_MENTIONS):
                batches.append({"row": index, "chapter": section.heading.removeprefix("## "),
                                "name": rows[index].entity_text,
                                "mentions": mentions[offset:offset + MAX_MENTIONS]})
    return batches


def _verify(batch, title, document_id, template):
    from library.ai import ai_ask

    verdict_schema = {
        "type": "object", "properties": {
            "number": {"type": "integer"}, "refers": {"type": "boolean"},
            "confidence": {"type": "string", "enum": ["high", "medium", "low"]},
        }, "required": ["number", "refers", "confidence"], "additionalProperties": False,
    }
    payload = json.dumps({
        "title": title, "chapter": batch["chapter"], "organization": batch["name"],
        "mentions": [{"number": i, "form": mention["form"], "context": mention["context"]}
                     for i, mention in enumerate(batch["mentions"], 1)],
    }, ensure_ascii=False)
    prompt = resolve_document_analysis_prompt(TASK, template, payload=payload)
    response = ai_ask(
        prompt.user,
        model=load_config().get("NER_CONTEXT_MODEL") or DEFAULT_TAGGING_MODEL,
        temperature=0.0, max_token_count=256 + 100 * len(batch["mentions"]),
        system_prompt=prompt.system, prompt_version=prompt.label,
        response_format={"type": "json_schema", "json_schema": {
            "name": "ner_org_bare_head_verification", "strict": True, "schema": {
                "type": "object", "properties": {"mentions": {"type": "array", "items": verdict_schema}},
                "required": ["mentions"], "additionalProperties": False,
            },
        }}, operation="ner_org_bare_head_verification", document_id=document_id,
    )
    result = json.loads(response.response_text)
    if not isinstance(result, dict) or set(result) != {"mentions"} or not isinstance(result["mentions"], list):
        raise ValueError("Invalid bare-head verdict")
    verdicts = {}
    for verdict in result["mentions"]:
        if (not isinstance(verdict, dict) or set(verdict) != {"number", "refers", "confidence"}
                or type(verdict["number"]) is not int or type(verdict["refers"]) is not bool
                or verdict["confidence"] not in ("high", "medium", "low")
                or verdict["number"] in verdicts):
            raise ValueError("Invalid bare-head mention verdict")
        verdicts[verdict["number"]] = verdict
    if set(verdicts) != set(range(1, len(batch["mentions"]) + 1)):
        raise ValueError("Incomplete bare-head verdict")
    return [{"form": mention["form"], "quote": mention["quote"], "prompt_version": prompt.label}
            for i, mention in enumerate(batch["mentions"], 1)
            if verdicts[i]["refers"] and verdicts[i]["confidence"] in ("high", "medium")]


def refresh_scoped_mentions(rows, text, title="", document_id=None):
    """Replace only scoped_mentions, atomically per row; failed rows retain previous evidence."""
    def verify(batch):
        try:
            return _verify(batch, title, document_id, template)
        except (Exception, SystemExit):  # config loading can exit
            logger.warning("Bare-head verification failed for document %s", document_id, exc_info=True)
            return None

    batches = find_batches(rows, text)
    template = load_active_prompt(TASK, TASK) if batches else None
    results = map_llm_calls(verify, batches)
    accepted = {i: [] for i, row in enumerate(rows) if row.entity_type == "orgName"}
    failed = set()
    for batch, result in zip(batches, results, strict=True):
        if result is None:
            failed.add(batch["row"])
        else:
            accepted[batch["row"]].extend(result)
    for index, mentions in accepted.items():
        if index not in failed:
            other = [m for m in (rows[index].scoped_mentions or [])
                     if not any(_pattern(forms).fullmatch(m["form"]) for forms in HEAD_FORMS.values())]
            rows[index].scoped_mentions = other + mentions or None


def _normalized(text):
    # Reader emphasis/removed-span markers do not carry identity evidence.
    return " ".join(re.sub(r"[*_~]", "", text).casefold().split())


def matched_scoped_forms(mentions, text, matched_spans):
    """Locate stored quotes, excluding mentions already counted by name matching."""
    normalized = _normalized(text)
    occupied = [(len(_normalized(text[:start])), len(_normalized(text[:end]))) for start, end in matched_spans]
    forms = []
    used = set()
    for mention in mentions:
        quote, form = _normalized(mention["quote"]), _normalized(mention["form"])
        if not quote or not form:
            continue
        # At a chapter edge the mention need not be central in its quote. Rebuild
        # the evidence window first, so a nearby full name cannot steal its match.
        exact = []
        offset = 0
        for section in parse_sections(text):
            offset += len(section.heading)
            for match in _pattern([mention["form"]]).finditer(section.body):
                if _normalized(_snippet(section.body, *match.span(), 30)) == quote:
                    end = len(_normalized(text[:offset + match.end()]))
                    exact.append((end - len(form), end))
            offset += len(section.body)
        if exact:
            for span in exact:
                if span not in used:
                    used.add(span)
                    if not any(left <= span[0] and span[1] <= right for left, right in occupied):
                        forms.append(mention["form"])
                    break
            continue
        # A quote can occur repeatedly; consume at most one occurrence per stored mention.
        for occurrence in re.finditer(re.escape(quote), normalized):
            candidates = list(_pattern([form]).finditer(quote))
            candidates.sort(key=lambda m: abs(m.start() - (len(quote) - m.end())))
            if not candidates:
                continue
            match = candidates[0]
            span = (occurrence.start() + match.start(), occurrence.start() + match.end())
            if span in used:
                continue
            used.add(span)
            if not any(left <= span[0] and span[1] <= right for left, right in occupied):
                forms.append(mention["form"])
            break
    return forms
