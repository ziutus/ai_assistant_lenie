"""Read-only relation proposals. The caller supplies the model callable and capabilities."""

import json
import re
import time
import unicodedata
from collections import Counter

from library.company_registry_service import normalize_name
from library.entity_relation_vocabulary import PIPELINE_TYPES, VOCABULARY, SYMMETRIC, allowed
from library.llm_usage.report import combine_usage_reports, usage_report
from library.prompt_templates import load_active_prompt, resolve_document_analysis_prompt

EXTRACTION_TASK = "relation_extraction"
VERIFICATION_TASK = "relation_verification"

ROLES = frozenset(VOCABULARY)
CLAIMS = frozenset(("fakt", "zarzut_instytucji", "anonimowe_zrodlo", "deklaracja_strony", "zaprzeczenie"))


def clean_markdown(text):
    for marker in ("**", "__", "*", "_"):
        text = re.sub(re.escape(marker) + r"(\S(?:.*?\S)?)" + re.escape(marker), r"\1", text)
    return text


def normalized(text):
    return " ".join(unicodedata.normalize("NFC", text).casefold().split())


def chunk_text(text, chunk_chars=3500):
    """Prefer paragraphs, then sentences; an indivisible sentence may exceed the target."""
    if chunk_chars <= 0:
        raise ValueError("chunk_chars must be positive")
    chunks, current = [], ""
    for paragraph in re.split(r"\n\s*\n", clean_markdown(text).strip()):
        units = [paragraph] if len(paragraph) <= chunk_chars else re.split(r"(?<=[.!?])\s+", paragraph)
        for unit in units:
            if not unit:
                continue
            if current and len(current) + len(unit) + 2 > chunk_chars:
                chunks.append(current)
                current = ""
            current = (current + "\n\n" + unit).strip()
    if current:
        chunks.append(current)
    return chunks


def quote_matches(quote, chunk):
    def clean(value):
        value = re.sub('["\'„“”«»‘’]', '', clean_markdown(value))
        return " ".join(value.split())
    return bool(clean(quote)) and clean(quote) in clean(chunk)


def parse_answer(text, key="relations"):
    """Return (objects, unreadable). Salvage only complete array members, never nested fragments."""
    if not isinstance(text, str):
        return [], True
    decoder = json.JSONDecoder()
    for match in re.finditer(r"\{", text):
        try:
            obj, _ = decoder.raw_decode(text[match.start():])
        except ValueError:
            continue
        if isinstance(obj, dict) and isinstance(obj.get(key), list):
            return obj[key], False
    start = re.search(r'"' + re.escape(key) + r'"\s*:\s*\[', text)
    objects = []
    if start:
        pos = start.end()
        while pos < len(text):
            whitespace = re.match(r"[\s,]*", text[pos:]).end()
            pos += whitespace
            try:
                obj, end = decoder.raw_decode(text, pos)
            except ValueError:
                break
            if isinstance(obj, dict):
                objects.append(obj)
            pos = end
    return objects, True


def _supported_by_text(name, forms):
    """Every word of ``name`` also occurs (allowing a Polish ending) in a form found in the document."""
    seen = [word for form in forms for word in re.findall(r"\w+", normalized(form))]

    def found(word):
        stem = word[:max(2, len(word) - 2)]
        return any(other.startswith(stem) or word.startswith(other) and len(other) >= 3 for other in seen)

    return all(found(word) for word in re.findall(r"\w+", normalized(name)))


class Names:
    def __init__(self, entities):
        self.entries = []
        if isinstance(entities, dict):
            entities = [dict(row, entity_type=kind) for kind, rows in entities.items()
                        if kind in ("persName", "orgName") for row in rows]
        for entity in entities:
            kind = entity.get("entity_type", entity.get("type"))
            kind = {"persName": "osoba", "orgName": "organizacja"}.get(kind, kind)
            name = entity.get("canonical_name") or entity.get("name") or entity.get("text")
            if kind in ("osoba", "organizacja", "kraj") and isinstance(name, str):
                forms = [v for v in [entity.get("text"), *(entity.get("variants") or [])]
                         if isinstance(v, str) and v.strip()]
                # A registry may link a person to the wrong namesake: never put a name into a
                # relation that the document itself does not contain.
                if kind == "osoba" and forms and not _supported_by_text(name, forms):
                    name = entity.get("text") or forms[0]
                self.entries.append((kind, name, [name] + forms))

    def resolve(self, name, kind):
        exact = {canonical for typ, canonical, variants in self.entries if typ == kind
                 and any(normalized(name) == normalized(v) for v in variants)}
        if len(exact) == 1:
            return exact.pop()
        if not exact and kind == "organizacja" and normalize_name(name):
            loose = {canonical for typ, canonical, variants in self.entries if typ == kind
                     and any(normalize_name(name) == normalize_name(v) for v in variants)}
            if len(loose) == 1:
                return loose.pop()
        return name.strip()

    def in_chunk(self, chunk):
        from library.country_gazetteer import detect_countries
        countries = {normalized(c.name_pl) for c in detect_countries(chunk)}
        return [{"name": name, "type": kind, "variants": variants}
                for kind, name, variants in self.entries
                if any(re.search(r"(?<!\w)" + re.escape(normalized(v)) + r"(?!\w)", normalized(chunk))
                       for v in variants) or kind == "kraj" and normalized(name) in countries]


def response_schema(verify=False):
    fields = ({"id": {"type": "integer"}, "verdict": {"enum": ["potwierdza", "przeczy", "nie_wynika"]},
               "relation": {"enum": sorted(ROLES)}, "claim": {"enum": sorted(CLAIMS)},
               "direction_ok": {"type": "boolean"}} if verify else
              {key: {"type": "string"} for key in
               ("subject", "subject_type", "relation", "object", "object_type", "claim", "quote")})
    if not verify:
        fields["date"] = {"type": ["string", "null"]}
        fields["title"] = {"type": ["string", "null"]}
        fields["valid_from"] = {"type": ["string", "null"]}
        fields["valid_to"] = {"type": ["string", "null"]}
        fields["relation"] = {"type": "string", "enum": sorted(ROLES)}
        fields["claim"] = {"type": "string", "enum": sorted(CLAIMS)}
        for key in ("subject_type", "object_type"):
            fields[key] = {"type": "string", "enum": ["osoba", "organizacja"] + (["kraj"] if key == "object_type" else [])}
    key = "verdicts" if verify else "relations"
    return {"type": "json_schema", "json_schema": {"name": key, "strict": True, "schema": {
        "type": "object", "additionalProperties": False, "required": [key], "properties": {
            key: {"type": "array", "items": {"type": "object", "properties": fields,
                  "required": list(fields), "additionalProperties": False}}}}}}


def split_indirect_ownership(relations):
    """Set aside "A holds shares in C" when A holds shares in B and B holds shares in C.

    Only for a person A: such a pair is almost always the same holding counted twice. The rows are not
    discarded - the caller gets them separately, for a human to decide.
    """
    holds = {(normalized(r["subject"]), normalized(r["object"])) for r in relations
             if r["relation"] in ("udzialowiec", "byly_udzialowiec")}
    direct, indirect = [], []
    for row in relations:
        a, c = normalized(row["subject"]), normalized(row["object"])
        through = row["relation"] == "udzialowiec" and row["subject_type"] == "osoba" and any(
            first == a and middle != c and (middle, c) in holds for first, middle in holds)
        (indirect if through else direct).append(row)
    return direct, indirect


def load_relation_prompts(verify):
    tasks = (EXTRACTION_TASK, VERIFICATION_TASK) if verify else (EXTRACTION_TASK,)
    return {task: load_active_prompt(task, task) for task in tasks}


def extract_relations(text, entities, model, *, ask, chunk_chars=3500, verify=True,
                      document_id=None, system_supported=True, structured_output=False, max_tokens=4096,
                      known_relations=None, templates=None):
    """No persistence or capability lookup here; even the model call is injected."""
    started = time.monotonic()
    names, rejected, usages, proposals = Names(entities), Counter(), [], []
    unreadable, failures = 0, 0
    templates = templates if templates is not None else load_relation_prompts(verify)
    versions = {task: set() for task in templates}

    def call(chunk, payload, verification=False):
        nonlocal unreadable, failures
        task = VERIFICATION_TASK if verification else EXTRACTION_TASK
        prompt = resolve_document_analysis_prompt(
            task, templates[task], payload=json.dumps({"text": chunk, **payload}, ensure_ascii=False),
        )
        versions[task].add(prompt.label)
        query = prompt.user
        kwargs = {"operation": "relation_extraction", "document_id": document_id,
                  "temperature": 0, "max_token_count": max_tokens, "prompt_version": prompt.label}
        if system_supported:
            kwargs["system_prompt"] = prompt.system
        else:
            query = prompt.system + "\nDANE JSON:\n" + query
        if structured_output:
            kwargs["response_format"] = response_schema(verification)
        try:
            response = ask(query, model, **kwargs)
        except Exception:
            usages.append(usage_report(None).as_dict())
            failures += 1
            return [], prompt.label
        usage = usage_report(getattr(response, "usage", None)).as_dict()
        if usage["llm_tokens"] is None:
            usage["llm_tokens"] = getattr(response, "total_tokens", None)
        usages.append(usage)
        rows, bad = parse_answer(response if isinstance(response, str) else getattr(response, "response_text", None),
                                 "verdicts" if verification else "relations")
        unreadable += int(bad)
        return rows, prompt.label

    for chunk in chunk_text(text, chunk_chars):
        candidates = []
        present = names.in_chunk(chunk)
        present_names = {normalized(v) for e in present for v in e["variants"]}
        known = [{k: r.get(k) for k in ("subject", "relation", "object", "title", "status")}
                 for r in known_relations or [] if normalized(r.get("subject", "")) in present_names
                 or re.search(r"(?<!\w)" + re.escape(normalized(r.get("subject", ""))) + r"(?!\w)",
                              normalized(chunk))][:100]
        extracted, extraction_version = call(chunk, {"known_entities": present, "known_relations": known})
        for row in extracted:
            fields = ("subject", "object", "subject_type", "object_type", "relation", "claim", "quote")
            if not isinstance(row, dict) or any(not isinstance(row.get(k), str) or not row[k].strip() for k in fields):
                rejected["invalid_fields"] += 1
                continue
            row = {k: row[k] for k in fields} | {"date": row.get("date"), "title": row.get("title"),
                                               "valid_from": row.get("valid_from"), "valid_to": row.get("valid_to"),
                                               "unverified": True}
            if row["subject_type"] not in ("osoba", "organizacja") or row["object_type"] not in ("osoba", "organizacja", "kraj"):
                rejected["invalid_type"] += 1
                continue
            if row["claim"] not in CLAIMS:
                rejected["invalid_claim"] += 1
                continue
            if not quote_matches(row["quote"], chunk):
                rejected["quote_not_found"] += 1
                continue
            if row["relation"] not in ROLES:
                row["original_relation"], row["relation"] = row["relation"], "inna"
            for end in ("subject", "object"):
                row[end] = names.resolve(row[end], row[end + "_type"])
            if normalized(row["subject"]) == normalized(row["object"]):
                rejected["self_relation"] += 1
                continue
            candidates.append(row)
        verification_version = None
        if verify and candidates:
            verdicts, verification_version = call(chunk, {"proposals": [dict(p, id=i)
                                                                        for i, p in enumerate(candidates)]}, True)
            by_id = {}
            for verdict in verdicts:
                if isinstance(verdict, dict) and type(verdict.get("id")) is int:
                    by_id.setdefault(verdict["id"], []).append(verdict)
            kept = []
            for i, row in enumerate(candidates):
                values = by_id.get(i, [])
                v = values[0] if len(values) == 1 else {}
                if v.get("verdict") in ("przeczy", "nie_wynika"):
                    rejected[v["verdict"]] += 1
                    continue
                if (v.get("verdict") == "potwierdza" and isinstance(v.get("relation"), str)
                        and v["relation"] in ROLES and isinstance(v.get("claim"), str)
                        and v["claim"] in CLAIMS and type(v.get("direction_ok")) is bool):
                    row.update(relation=v["relation"], claim=v["claim"], unverified=False)
                    if not v["direction_ok"]:
                        row["subject"], row["object"] = row["object"], row["subject"]
                        row["subject_type"], row["object_type"] = row["object_type"], row["subject_type"]
                kept.append(row)
            candidates = kept
        for row in candidates:
            row.update(prompt_version=extraction_version, verification_prompt_version=verification_version)
        proposals.extend(candidates)
    deduped = {}
    for row in proposals:
        if not allowed(row["relation"], PIPELINE_TYPES[row["subject_type"]], PIPELINE_TYPES[row["object_type"]]):
            rejected["invalid_pair"] += 1
            continue
        if row.get("title") is not None and (not isinstance(row["title"], str) or len(row["title"]) > 200):
            rejected["invalid_title"] += 1
            continue
        ends = (normalized(row["subject"]), normalized(row["object"]))
        if row["relation"] in SYMMETRIC:
            ends = tuple(sorted(ends))
        key = (ends, row["relation"], str(row.get("valid_from")), str(row.get("valid_to")))
        evidence = {k: row[k] for k in ("quote", "claim", "date", "unverified", "prompt_version", "verification_prompt_version")}
        if "original_relation" in row:
            evidence["original_relation"] = row["original_relation"]
        if key not in deduped:
            deduped[key] = dict(row, quotes=[], evidence=[])
        target = deduped[key]
        if row["quote"] not in target["quotes"]:
            target["quotes"].append(row["quote"])
        target["evidence"].append(evidence)
        target["unverified"] = target["unverified"] or row["unverified"]
    relations, indirect = split_indirect_ownership(list(deduped.values()))
    if indirect:
        rejected["possibly_indirect"] += len(indirect)
    report = combine_usage_reports(usages)
    report.update(calls=len(usages), unreadable_answers=unreadable, failed_calls=failures,
                  rejected=dict(rejected), elapsed_seconds=time.monotonic() - started,
                  system_prompt_mode="system" if system_supported else "user_instructions",
                  structured_output=structured_output)
    used = {task: sorted(labels) for task, labels in versions.items()}
    extraction_labels = used[EXTRACTION_TASK]
    return {"relations": relations, "possibly_indirect": indirect, "report": report,
            "prompt_version": extraction_labels[0] if len(extraction_labels) == 1 else None,
            "prompt_versions": used}
