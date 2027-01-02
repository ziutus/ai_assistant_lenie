"""Run the four LLM analyses of a NER chapter with one request per text fragment."""

import json
import logging

from library import geopolitics_detect as geo
from library import chapter_analysis_model, llm_model_registry
from library import office_mentions_service, prompt_templates, time_periods, timeline_events, tones
from library.ai import ai_ask
from library.analysis_progress import record_combined_checks, record_offices_check
from library.chapter_fragments import chapter_fragments
from library.geopolitics_service import normalize_text
from library.transcript_chapter_boundaries import resolve_chapter_types

logger = logging.getLogger(__name__)

_SHARED_TEXT = "(wspólny fragment zamieszczony na końcu)"
_STAGES = {"tone": "tones", "periods": "time_periods", "events": "events", "geopolitics": "geopolitics"}
_TASK = prompt_templates.TASK_COMBINED_CHAPTER_ANALYSIS


def _object(**fields):
    return {
        "type": "object", "properties": fields, "required": list(fields), "additionalProperties": False,
    }


def _array(items):
    return {"type": "array", "items": items}


_TEXT = {"type": "string"}
_DATE = {"type": ["string", "null"]}
_YEAR = {"type": ["integer", "null"]}
_TONE = _object(
    emocja={"type": "string", "enum": list(tones.EMOTIONS)},
    emocje_dodatkowe=_array({"type": "string", "enum": list(tones.EMOTIONS)}),
    nacechowanie={"type": "string", "enum": list(tones.SENTIMENTS)},
    intensywnosc={"type": "string", "enum": list(tones.INTENSITIES)},
    rejestry=_array({"type": "string", "enum": list(tones.REGISTERS)}),
    uzasadnienie=_TEXT,
)
_RESPONSE_FORMAT = {
    "type": "json_schema",
    "json_schema": {
        "name": "combined_chapter_analysis",
        "strict": True,
        "schema": _object(
            tone=_TONE,
            periods=_array(_object(
                subject_period_label=_TEXT, subject_period_start_year=_YEAR, subject_period_end_year=_YEAR,
                confidence={"type": "string", "enum": ["high", "medium", "low"]}, evidence=_TEXT,
            )),
            events=_array(_object(
                type={"type": "string", "enum": ["event", "source"]},
                date_text=_TEXT, relative_to=_TEXT, description=_TEXT, quote=_TEXT,
            )),
            geopolitics=_array(_object(
                title=_TEXT, description=_TEXT, date=_DATE, date_text=_DATE, quote=_TEXT,
                participants=_array(_object(country=_TEXT, role={"type": "string", "enum": sorted(geo.ROLES)})),
                relation={"anyOf": [
                    {"type": "null"},
                    _object(**{
                        "from": _TEXT, "to": _TEXT, "axis": {"type": "string", "enum": sorted(geo.AXES)},
                        "score": {"type": "integer", "enum": [-2, -1, 0, 1, 2]},
                        "confidence": {"type": "number"}, "rationale": _TEXT,
                    }),
                ]},
            )),
        ),
    },
}


def render_geopolitics(countries, reference, template):
    """Render the shared geopolitics template as part of the combined user message."""
    reference_text = reference.isoformat() if reference else None
    user = geo.build_prompt(_SHARED_TEXT, countries, reference_text, template)
    if template.system:
        variables = geo.prompt_variables(_SHARED_TEXT, countries, reference_text)
        return prompt_templates.render(template.system, **variables) + "\n\n" + user
    return user


def prompt_variables(fragment, hints, publication, reference, geopolitics):
    return {
        "fragment": fragment,
        "temporal_hints": [hint["raw_text"] for hint in hints],
        "publication_date": publication.isoformat() if publication else "",
        "publication_year": publication.year if publication else None,
        "reference_date": reference.isoformat() if reference else "",
        "geopolitics": geopolitics,
        "schema": json.dumps(_RESPONSE_FORMAT["json_schema"]["schema"], ensure_ascii=False),
    }


def _geopolitics_version(combined_label, geopolitics_label):
    # Keep the existing combined namespace. Both suffixes fit VARCHAR(40) even at the maximum SQL INTEGER version.
    combined_revision = combined_label.removeprefix(f"{_TASK}-")
    geopolitics_revision = geopolitics_label.removeprefix(f"{geo.VARIANT}-")
    return f"combined-v2/{combined_revision}/{geopolitics_revision}"


def _object_list(payload, key):
    value = payload.get(key)
    return value if isinstance(value, list) and all(isinstance(item, dict) for item in value) else None


_MAX_REJECTED_SAMPLES = 5


def _rejected_events(candidates, fragment, position, reference, reference_source=timeline_events.REFERENCE_PUBLISHED):
    """Why the validator dropped each candidate, so a failed chapter can be diagnosed without the raw answer."""
    rejected = []
    for candidate in candidates:
        _, report = timeline_events.validate_fragment_events(
            [candidate], fragment, position, reference_date=reference, reference_source=reference_source,
        )
        if report["rejected_without_quote"]:
            why = "cytatu nie ma w tekście lub brak opisu"
        elif report["rejected_without_date"]:
            why = "nierozpoznana data"
        else:
            continue
        rejected.append({
            "why": why,
            "date_text": str(candidate.get("date_text") or "")[:100],
            "quote": str(candidate.get("quote") or "")[:200],
        })
    return rejected


def analyse_chapter(session, doc, position: int, model: str, *, user_id: int | None = None) -> dict:
    chapter = timeline_events._editor_chapter(doc, position)
    types = resolve_chapter_types(doc.text or doc.text_md or "", doc.chapter_types)
    if position and types[position - 1] != "TEMAT":
        raise ValueError("Rozdział jest oznaczony jako reklama, szum lub źródło.")
    fragments, skipped = chapter_fragments(chapter["text"], tones.MAX_FRAGMENT_CHARS)
    _, countries = geo.analysis_input(session, doc)
    hints = timeline_events.load_temporal_candidates(session, doc)
    reference = timeline_events.event_reference_date(doc)
    reference_source = timeline_events.event_reference_source(doc)
    template = prompt_templates.load_active_prompt(_TASK, _TASK)
    tone_model = chapter_analysis_model.default_model(session, "tone") or model
    geo_template = (
        prompt_templates.load_active_prompt(prompt_templates.TASK_GEOPOLITICS, geo.VARIANT)
        if countries and fragments else None
    )
    component = render_geopolitics(countries, reference, geo_template) if geo_template is not None else None
    prompts = prompt_templates.render_chapter_prompts(_TASK, template, [
        prompt_variables(fragment, timeline_events.fragment_temporal_hints(fragment, hints),
                         doc.published_on, reference, component)
        for fragment in fragments
    ])
    label = prompts[0].label if prompts else template.label
    geography = geo.detection_summary(
        doc.id, model, _geopolitics_version(label, geo_template.label) if geo_template is not None else label,
    )
    incomplete = set()
    issues = []
    event_rejections = []

    def issue(section, reason, number, usage_log_id, rejected=()):
        return {
            "section": section, "reason": reason, "fragment": number, "usage_log_id": usage_log_id,
            "rejected_count": len(rejected), "rejected": list(rejected)[:_MAX_REJECTED_SAMPLES],
        }

    weighted_tones = []
    weighted_periods = []
    timeline = {"events": [], "publication_sources": []}
    geopolitical_fragments = []
    model_info = llm_model_registry.model_details(model, chapter_analysis_model.TASK) or {}
    response_format = _RESPONSE_FORMAT if model_info.get("supports_structured_outputs") else None

    for number, (fragment, prompt) in enumerate(zip(fragments, prompts, strict=True), 1):
        response = ai_ask(
            prompt.user,
            model=model, temperature=0.1, max_token_count=6000,
            operation=_TASK, document_id=doc.id, response_format=response_format, prompt_version=label,
        )
        payload = tones.parse_tone_response(response.response_text) or {}
        usage_log_id = getattr(getattr(response, "usage", None), "usage_log_id", None)
        unreadable = "odpowiedź modelu nie jest obiektem JSON" if not payload else None

        def broken(section, field):
            incomplete.add(section)
            issues.append(issue(
                section, unreadable or f"pole „{field}” jest puste, brakujące lub ma zły format", number, usage_log_id,
            ))
        raw_tone = payload.get("tone")
        tone = tones.normalize_tone(raw_tone) if isinstance(raw_tone, dict) else None
        if tone is None:
            broken("tone", "tone")
        else:
            weighted_tones.append((tone, len(fragment)))

        raw_periods = _object_list(payload, "periods")
        periods, _ = time_periods.normalize_periods(raw_periods or [])
        if raw_periods is None or (raw_periods and not periods):
            broken("periods", "periods")
        else:
            weighted_periods.append((periods, len(fragment)))

        raw_events = _object_list(payload, "events")
        if raw_events is None:
            broken("events", "events")
        else:
            events, report = timeline_events.validate_fragment_events(
                raw_events, fragment, position, reference_date=reference, reference_source=reference_source,
            )
            rejected = _rejected_events(raw_events, fragment, position, reference, reference_source)
            if rejected:
                event_rejections.append((number, usage_log_id, rejected))
            for item in events + report["sources"]:
                item["prompt_version"] = label
            timeline["events"].extend(events)
            timeline["publication_sources"].extend(report["sources"])

        if countries:
            candidates = _object_list(payload, "geopolitics")
            if candidates is None:
                broken("geopolitics", "geopolitics")
            else:
                geopolitical_fragments.append((fragment, candidates))

    # Rejected entries fail the chapter only when nothing at all is left of it: one fragment's unusable dates must
    # not throw away the events read from the other fragments.
    if event_rejections and not timeline["events"] and not timeline["publication_sources"]:
        incomplete.add("events")
        issues.extend(
            issue("events", "wszystkie zaproponowane wydarzenia odrzucone przez walidację", number, log_id, rejected)
            for number, log_id, rejected in event_rejections
        )
    if skipped or not fragments:
        reason = f"pominięte fragmenty tekstu: {skipped}" if skipped else "rozdział bez tekstu do analizy"
        issues.extend(issue(section, reason, None, None) for section in _STAGES)
        incomplete.update(("tone", "periods", "events", "geopolitics"))
    tone_calls = 0
    if tone_model != model:
        # The tone has a model of its own: the answer of the common request is dropped and the tone asked again.
        incomplete.discard("tone")
        issues = [item for item in issues if item["section"] != "tone"]
        try:
            tone_result = tones.refresh_document_tones(
                session, doc, tone_model, chapter_position=position, keep_previous_on_failure=True,
                editor_numbering=True,
            )
            failed = bool(tone_result.get("kept_previous"))
            tone_calls = len(fragments)
        except Exception:
            logger.exception("tone of document %s chapter %s failed with %s", doc.id, position, tone_model)
            failed = True
        if failed:
            incomplete.add("tone")
            issues.append(issue("tone", f"model tonu ({tone_model}) nie dał wyniku", None, None))
    elif "tone" not in incomplete:
        tone = tones.merge_tones(weighted_tones)
        tones.store_document_tones(session, doc, {
            "tones": [{"chapter_position": position, **tone, "prompt_version": label}],
        }, chapter_position=position)
    if "periods" not in incomplete:
        periods = time_periods.merge_periods(weighted_periods)
        time_periods.store_document_periods(session, doc, {
            "periods": [
                {"chapter_position": position, "position": index, **period, "prompt_version": label}
                for index, period in enumerate(periods)
            ],
        }, chapter_position=position)
    if "events" not in incomplete:
        timeline_events.store_document_events(session, doc, timeline, chapter_position=position)

    for fragment, candidates in geopolitical_fragments:
        geo.store_fragment_candidates(
            session, candidates, normalize_text(fragment).casefold(), geography,
            reference=reference, user_id=user_id, reference_source=reference_source, allowed_countries=countries,
        )
    warnings = office_mentions_service.detect(session, doc, position, editor_period=True)
    # A chapter that failed already lists its rejections in ``issues``; here the others must not disappear silently.
    dropped = [entry for _, _, rejected in event_rejections for entry in rejected]
    if dropped and "events" not in incomplete:
        details = "; ".join(f"{entry['why']}: „{entry['date_text']}”" for entry in dropped[:_MAX_REJECTED_SAMPLES])
        warnings = [*warnings, f"Rozdział {position}. Odrzucone wydarzenia: {len(dropped)} ({details})."]
    record_offices_check(doc, position)
    record_combined_checks(doc, position, {stage: key not in incomplete for key, stage in _STAGES.items()})
    return {
        "model": model,
        "llm_calls": len(fragments) + tone_calls,
        "fragments_skipped": skipped,
        "incomplete": sorted(incomplete),
        "issues": [item for item in issues if item["section"] in incomplete],
        "events_found": len(timeline["events"]) if "events" not in incomplete else 0,
        "geopolitics_proposed": geography["assessments_proposed"],
        "warnings": warnings,
    }
