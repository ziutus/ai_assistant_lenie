"""LLM-based chunk analysis: rewrite (transcript correction) + summarize.

Extracted from the YouTube batch analysis CLI (now imports/youtube_batch_analyze.py)
for use by Flask API endpoints.
Supports Sherlock (Bielik) and ArkLabs models.
"""

import json
import logging
import re
from difflib import SequenceMatcher

from library import llm_model_store, prompt_templates
from library.default_models import BIELIK_MODEL, BIELIK_PREVIOUS_MODEL

logger = logging.getLogger(__name__)

REWRITE_MAX_TOKENS = 2_500
REWRITE_MIN_RATIO = 0.80
SUMMARY_MAX_TOKENS = 400

SECTION_HEADER_RE = re.compile(r"^### (REKLAMA|TEMAT|ZRODLA|SZUM): ?(.+)$", re.MULTILINE)

_ARKLABS_PREFIX = "arklabs/"
_SHERLOCK_MODELS = {BIELIK_MODEL, BIELIK_PREVIOUS_MODEL}

# Sherlock supports strict JSON Schema.  Keeping the corrected transcript in
# this object means a malformed header cannot be mistaken for transcript text.
_COMBINED_TRANSCRIPT_RESPONSE_SCHEMA = {
    "type": "json_schema",
    "json_schema": {
        "name": "transcript_chunk_analysis",
        "strict": True,
        "schema": {
            "type": "object",
            "properties": {
                "type": {"type": "string", "enum": ["TEMAT", "REKLAMA"]},
                "topic": {"type": "string"},
                "summary": {"type": "string"},
                "corrected_text": {"type": "string"},
            },
            "required": ["type", "topic", "summary", "corrected_text"],
            "additionalProperties": False,
        },
    },
}

_PROMPT_LEAK_MARKERS = (
    "wykonaj dwie rzeczy",
    "fragment do przepisania",
    "koniec fragmentu",
    "[kontekst",
)

# Filler patterns: unambiguous hesitation sounds in Polish STT output
_FILLER_SOUND_RE = re.compile(
    r"\b(y{2,}|e{2,}|m{3,}|a{3,})\b",  # yyy, eee, mmm, aaaa
    re.IGNORECASE,
)
_STANDALONE_Y_RE = re.compile(r"(?<!\w)y(?!\w)", re.IGNORECASE)
_WORD_REPEAT_RE = re.compile(r"\b(\w+)\s+\1\b", re.IGNORECASE)


def extract_speaker_info(intro_text: str, model: str) -> list[dict]:
    """Ask LLM to identify speakers from the transcript introduction.

    Returns list of dicts: [{"name": "...", "role": "...", "description": "..."}]
    Returns [] if extraction fails or no speakers found.
    """
    prompt = f"""Z poniższego fragmentu transkrypcji podcastu wyekstrahuj informacje o rozmówcach.
Zwróć TYLKO tablicę JSON bez żadnego dodatkowego tekstu, w formacie:
[{{"name": "Imię Nazwisko", "role": "prowadzący", "description": "krótki opis stanowiska/roli"}}]

Jeśli nie możesz zidentyfikować rozmówców, zwróć pustą tablicę: []

Fragment transkrypcji:
{intro_text}"""

    logger.info("extract_speaker_info: len=%d", len(intro_text))
    response_text, _ = call_model(prompt, model, max_tokens=300, operation="speaker_extraction")
    try:
        match = re.search(r'\[.*\]', response_text, re.DOTALL)
        if match:
            result = json.loads(match.group())
            if result and isinstance(result[0], list):
                result = result[0]
            return [sp for sp in result if isinstance(sp, dict)]
    except Exception:
        logger.warning("extract_speaker_info: failed to parse JSON response")
    return []


MONOLOGUE_ROLE = "autor"


def monologue_speaker_from_byline(byline: str | None, name: str | None = None) -> list[dict]:
    """Single-speaker list for a monologue: the author (first byline entry unless `name` is given).

    Returns [] when neither a name nor a byline is available.
    """
    chosen = (name or "").strip() or (byline or "").split(",")[0].strip()
    if not chosen:
        return []
    return [{"name": chosen, "role": MONOLOGUE_ROLE, "description": "monolog"}]


def is_monologue(speakers: list[dict] | None) -> bool:
    """True when exactly one speaker is recorded (the author talking alone)."""
    return bool(speakers) and len(speakers) == 1


def transcript_prompt_variables(task: str, text: str, position: int = 1, total: int = 1,
                                speakers: list[dict] | None = None,
                                prev_context: str = "", next_context: str = "") -> dict:
    variables = {"text": text}
    if task in (prompt_templates.TASK_CHUNK_COMBINED, prompt_templates.TASK_CHUNK_REWRITE):
        variables.update(position=position, total=total, prev_context=prev_context, next_context=next_context)
    if task != prompt_templates.TASK_CHUNK_REWRITE:
        names = ", ".join(
            f"{sp['name']}" + (f" ({sp['role']})" if sp.get("role") else "") for sp in speakers or []
        )
        variables.update(speaker_names=names if speakers else None, monologue=is_monologue(speakers))
    return variables


def _render_prompt(task: str, template: prompt_templates.ResolvedTemplate | None, **variables):
    return prompt_templates.render_with_fallback(
        task, task, template if template is not None else prompt_templates.load_active_prompt(task, task),
        lambda selected: prompt_templates.render_transcript_prompt(task, selected, **variables),
    )


def load_transcript_prompts(model: str) -> dict[str, prompt_templates.ResolvedTemplate]:
    """Pin each possible pass before processing the first chunk of a run."""
    tasks = (prompt_templates.TASK_CHUNK_REWRITE, prompt_templates.TASK_CHUNK_SUMMARY)
    if model in _SHERLOCK_MODELS or llm_model_store.provider_of(model) == "cloudferro":
        tasks += (prompt_templates.TASK_CHUNK_COMBINED,)
    return {task: prompt_templates.load_active_prompt(task, task) for task in tasks}


def head_tail_excerpt(text: str, chars: int = 1500) -> str:
    """First and last `chars` characters of text — a byline can appear at either end."""
    text = text.strip()
    if len(text) <= chars * 2:
        return text
    return text[:chars] + "\n...\n" + text[-chars:]


def extract_author_info(text: str, model: str) -> list[str] | None:
    """Ask LLM to identify the article's author(s) (byline) from a text excerpt.

    Returns the list of author names (an article can have co-authors), or
    None if extraction fails or no author found.
    """
    prompt = f"""Z poniższego fragmentu artykułu spróbuj ustalić imiona i nazwiska autorów (dziennikarzy, publicystów).
Artykuł może mieć jednego autora lub kilku współautorów — wypisz wszystkich podpisanych pod artykułem.
Zwróć TYLKO obiekt JSON bez żadnego dodatkowego tekstu, w formacie:
{{"authors": ["Imię Nazwisko", "Imię Nazwisko"]}}

Jeśli nie możesz jednoznacznie zidentyfikować żadnego autora, zwróć: {{"authors": null}}

Fragment artykułu:
{text}"""

    logger.info("extract_author_info: len=%d", len(text))
    response_text, _ = call_model(prompt, model, max_tokens=200, operation="author_extraction")
    try:
        match = re.search(r'\{.*\}', response_text, re.DOTALL)
        if match:
            result = json.loads(match.group())
            authors = result.get("authors")
            # Tolerate a model answering with the older single-author shape.
            if authors is None:
                authors = result.get("author")
            if isinstance(authors, str):
                authors = [authors]
            if isinstance(authors, list):
                cleaned = [a.strip() for a in authors if isinstance(a, str) and a.strip()]
                if cleaned:
                    return cleaned
    except Exception:
        logger.warning("extract_author_info: failed to parse JSON response")
    return None


def extract_publication_date_info(text: str, model: str) -> str | None:
    """Ask LLM to identify the article's publication date from a text excerpt.

    Returns an ISO date string (YYYY-MM-DD), or None if extraction fails,
    the date is ambiguous, or no date is found. The caller is responsible
    for validating the returned string is a real calendar date.
    """
    prompt = f"""Z poniższego fragmentu artykułu spróbuj ustalić datę jego publikacji.
Zwróć TYLKO obiekt JSON bez żadnego dodatkowego tekstu, w formacie:
{{"date": "RRRR-MM-DD"}}

Jeśli nie możesz jednoznacznie ustalić daty publikacji (np. widzisz tylko datę wydarzenia
opisywanego w artykule, a nie datę jego napisania/publikacji), zwróć: {{"date": null}}

Fragment artykułu:
{text}"""

    logger.info("extract_publication_date_info: len=%d", len(text))
    response_text, _ = call_model(prompt, model, max_tokens=100, operation="publication_date_extraction")
    try:
        match = re.search(r'\{.*\}', response_text, re.DOTALL)
        if match:
            result = json.loads(match.group())
            date_str = result.get("date")
            if isinstance(date_str, str) and date_str.strip():
                return date_str.strip()
    except Exception:
        logger.warning("extract_publication_date_info: failed to parse JSON response")
    return None


def assign_speakers(text: str, speaker1: str, speaker2: str) -> str:
    """Parse >> speaker-change markers from YouTube auto-transcript and label each turn.

    YouTube inserts >> when it detects a speaker change. The first segment belongs to
    speaker1 (the host / first voice), then speakers alternate.
    Short segments (< 10 chars) that are just acknowledgments are still labeled.
    """
    segments = re.split(r"\s*>>\s*", text)
    speakers = [speaker1, speaker2]
    labeled = []
    for i, seg in enumerate(segments):
        seg = seg.strip()
        if not seg:
            continue
        label = speakers[i % 2]
        labeled.append(f"[{label}]: {seg}")
    return "\n\n".join(labeled)


def remove_speech_fillers(text: str) -> str:
    """Remove hesitation sounds and word repetitions from Polish STT transcript.

    Handles: yyy/eee/mmm (unambiguous sounds), standalone 'y', doubled words.
    Does NOT touch meaningful words — cheaper and more reliable than asking the LLM.
    """
    text = _FILLER_SOUND_RE.sub("", text)
    text = _STANDALONE_Y_RE.sub("", text)
    text = _WORD_REPEAT_RE.sub(r"\1", text)
    # Collapse multiple spaces left after removal
    text = re.sub(r" {2,}", " ", text)
    text = re.sub(r" ([,.\?!])", r"\1", text)  # fix space before punctuation
    return text.strip()


def call_model(prompt: str, model: str, max_tokens: int, *, operation: str = "document_analysis",
               system_prompt: str | None = None, response_format: dict | None = None,
               prompt_version: str | None = None) -> tuple[str, int]:
    """Call the audited LLM gateway and return (response_text, token_count)."""
    from library.ai import ai_ask

    result = ai_ask(
        prompt, model=model, max_token_count=max_tokens, temperature=0.2, operation=operation,
        system_prompt=system_prompt, response_format=response_format,
        **({"prompt_version": prompt_version} if prompt_version is not None else {}),
    )
    tokens = getattr(result, "total_tokens", 0) or 0
    return result.response_text, tokens


def _combined_result_is_safe(payload: object, source_text: str) -> tuple[bool, str | None]:
    """Reject only unsafe outputs; return a review warning for softer quality signals."""
    if not isinstance(payload, dict):
        return False, None
    if set(payload) != {"type", "topic", "summary", "corrected_text"}:
        return False, None
    if payload["type"] not in {"TEMAT", "REKLAMA"}:
        return False, None
    if not all(isinstance(payload[key], str) for key in ("topic", "summary", "corrected_text")):
        return False, None

    corrected = payload["corrected_text"].strip()
    if not corrected:
        return False, None
    corrected_lower = corrected.casefold()
    if any(marker in corrected_lower for marker in _PROMPT_LEAK_MARKERS):
        return False, None

    ratio = len(corrected) / max(len(source_text), 1)
    if ratio < REWRITE_MIN_RATIO:
        return False, None

    # Word-level similarity tolerates punctuation and obvious STT corrections,
    # but STT repairs can legitimately alter enough tokens to fall below it.
    source_words = re.findall(r"\w+", source_text.casefold())
    corrected_words = re.findall(r"\w+", corrected_lower)
    minimum_similarity = 0.75 if len(source_words) < 50 else 0.90
    similarity = SequenceMatcher(a=source_words, b=corrected_words, autojunk=False).ratio()
    if ratio > 1.15 or similarity < minimum_similarity:
        return True, f"ratio={ratio:.2f}, similarity={similarity:.2f}"
    return True, None


def analyze_combined_transcript_chunk(original_text: str, model: str, position: int = 1, total: int = 1,
                                      speakers: list[dict] | None = None,
                                      prev_context: str = "", next_context: str = "", *,
                                      template: prompt_templates.ResolvedTemplate | None = None) -> dict:
    """Correct, classify, title and summarize one transcript chunk in one Sherlock call."""
    source_text = remove_speech_fillers(original_text)
    task = prompt_templates.TASK_CHUNK_COMBINED
    prompt = _render_prompt(task, template, **transcript_prompt_variables(
        task, source_text, position, total, speakers, prev_context, next_context,
    ))

    for attempt in range(1, 3):
        logger.info("combined transcript chunk %d/%d, attempt %d, len=%d", position, total, attempt, len(source_text))
        raw, _ = call_model(
            prompt.user, model, REWRITE_MAX_TOKENS, operation=task,
            system_prompt=prompt.system, prompt_version=prompt.label,
            response_format=_COMBINED_TRANSCRIPT_RESPONSE_SCHEMA,
        )
        try:
            payload = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            logger.warning("combined transcript chunk %d returned invalid JSON", position)
            continue
        valid, review_warning = _combined_result_is_safe(payload, source_text)
        if valid:
            corrected = payload["corrected_text"].strip()
            section_type = payload["type"]
            if review_warning:
                logger.warning("combined transcript chunk %d accepted but needs review: %s", position, review_warning)
            return {
                "type": section_type,
                "topic": payload["topic"].strip(),
                "corrected_text": corrected,
                "summary": payload["summary"].strip() if section_type == "TEMAT" else None,
                "rewrite_ratio": round(len(corrected) / max(len(source_text), 1) * 100),
                "prompt_versions": dict.fromkeys(("type", "topic", "corrected_text", "rewrite_ratio", "summary"),
                                                 prompt.label),
            }
        logger.warning("combined transcript chunk %d failed fidelity validation", position)
    raise ValueError(f"combined transcript analysis failed validation for chunk {position}")


def rewrite_chunk_text(text: str, model: str, position: int = 1, total: int = 1,
                       prev_context: str = "", next_context: str = "", *,
                       template: prompt_templates.ResolvedTemplate | None = None) -> tuple[str, int, str]:
    """Pass 1: label section + correct transcript verbatim.

    Applies remove_speech_fillers() before sending to LLM — faster and cheaper than
    asking the model to do it.
    prev_context / next_context: boundary sentences from adjacent chunks — shown to the
    model as read-only context to improve coherence at chunk boundaries, not reproduced.
    Returns (best_response_text, rewrite_ratio_pct, prompt_version).
    Retries once if output < REWRITE_MIN_RATIO of input length, keeps the longer result.
    """
    text = remove_speech_fillers(text)
    task = prompt_templates.TASK_CHUNK_REWRITE
    prompt = _render_prompt(task, template, **transcript_prompt_variables(
        task, text, position, total, prev_context=prev_context, next_context=next_context,
    ))

    best = ""
    for attempt in range(1, 3):
        logger.info("rewrite chunk %d/%d, attempt %d, len=%d", position, total, attempt, len(text))
        response_text, tokens = call_model(
            prompt.user, model, REWRITE_MAX_TOKENS, operation=task, prompt_version=prompt.label,
        )
        logger.info("rewrite done: %d chars, %d tokens", len(response_text), tokens)
        if len(response_text) > len(best):
            best = response_text
        if len(response_text) >= len(text) * REWRITE_MIN_RATIO:
            break
        ratio_pct = round(len(response_text) / max(len(text), 1) * 100)
        logger.warning("rewrite too short (%d%% < %d%%), retrying", ratio_pct, round(REWRITE_MIN_RATIO * 100))

    ratio_pct = round(len(best) / max(len(text), 1) * 100)
    return best, ratio_pct, prompt.label


def summarize_chunk_text(corrected_text: str, model: str,
                         speakers: list[dict] | None = None, *,
                         template: prompt_templates.ResolvedTemplate | None = None) -> tuple[str, str]:
    """Pass 2: summarize already-corrected text in 2-3 sentences.

    If speakers list is provided, the prompt includes participant names so the
    summary can use real names instead of generic 'Rozmówca'.
    """
    task = prompt_templates.TASK_CHUNK_SUMMARY
    prompt = _render_prompt(task, template, **transcript_prompt_variables(task, corrected_text, speakers=speakers))

    logger.info("summarize chunk, len=%d, speakers=%d", len(corrected_text), len(speakers or []))
    response_text, tokens = call_model(
        prompt.user, model, SUMMARY_MAX_TOKENS, operation=task, prompt_version=prompt.label,
    )
    logger.info("summarize done: %d tokens", tokens)
    return response_text.strip(), prompt.label


def parse_rewritten_chunk(raw: str) -> tuple[str, str, str]:
    """Extract (section_type, topic, corrected_text) from rewrite LLM output."""
    header_match = SECTION_HEADER_RE.search(raw)
    section_type = header_match.group(1) if header_match else "TEMAT"
    topic = header_match.group(2).strip() if header_match else ""
    text = raw[header_match.end():].strip() if header_match else raw.strip()
    return section_type, topic, text


def analyze_chunk_semantic(corrected_text: str, model: str,
                           speakers: list[dict] | None = None) -> dict:
    """Semantic-only re-analysis: classify + summarize already-corrected text.

    Skips the verbatim rewrite step. Use when corrected_text is already good
    and only type/topic/summary need to be refreshed.
    Returns dict with corrected_text unchanged.
    """
    task = prompt_templates.TASK_CHUNK_SEMANTIC
    prompt = _render_prompt(task, None, **transcript_prompt_variables(task, corrected_text, speakers=speakers))

    logger.info("semantic analysis, len=%d, speakers=%d", len(corrected_text), len(speakers or []))
    raw, tokens = call_model(
        prompt.user, model, SUMMARY_MAX_TOKENS, operation=task, prompt_version=prompt.label,
    )
    logger.info("semantic done: %d tokens", tokens)

    section_type, topic, summary_text = parse_rewritten_chunk(raw)
    return {
        "type": section_type,
        "topic": topic,
        "corrected_text": corrected_text,
        "summary": summary_text.strip() if section_type == "TEMAT" and summary_text.strip() else None,
        "rewrite_ratio": None,
        "prompt_versions": dict.fromkeys(("type", "topic", "summary"), prompt.label),
    }


def analyze_article_chunk(original_text: str, model: str,
                          position: int = 1, total: int = 1) -> dict:
    """Analyze a chunk of a clean article/document — no verbatim rewrite.

    Article text is already clean (no STT artifacts), so a single LLM call
    classifies the chunk and summarizes it. Returns the same dict shape as
    analyze_chunk(), with corrected_text=None and rewrite_ratio=None.
    """
    prompt = f"""Fragment {position}/{total} artykułu lub dokumentu.

Sklasyfikuj poniższy fragment i jeśli to TEMAT — napisz streszczenie.

W PIERWSZEJ LINII wpisz etykietę (tylko jedną z czterech opcji):
   ### TEMAT: <temat>        (merytoryczna treść dokumentu)
   ### ZRODLA: <opis>        (bibliografia lub lista cytowanych źródeł dotyczących dokumentu)
   ### REKLAMA: <opis>       (treść reklamowa lub sponsorska)
   ### SZUM: <opis>          (szum techniczny strony: nawigacja portalu, menu, stopka,
                              cookie/zgody, listy linków "przeczytaj też", przyciski udostępniania,
                              podpisy zdjęć i credity fotografów, np. "zdjęcie ilustracyjne")
W miejsce <temat>/<opis> wpisz KONKRETNY temat tego fragmentu w 3-5 słowach —
nie przepisuj dosłownie tekstu "<temat>" ani nazwy etykiety.
Jeśli fragment miesza szum z treścią merytoryczną — wybierz TEMAT.

Jeśli TEMAT: w kolejnych liniach napisz streszczenie w 2-3 zdaniach po polsku,
skupiając się na głównych tezach i wnioskach.
Jeśli ZRODLA, REKLAMA lub SZUM: nie dodawaj nic więcej.

--- TEKST ---
{original_text}
--- KONIEC ---"""

    logger.info("article analysis chunk %d/%d, len=%d", position, total, len(original_text))
    raw, tokens = call_model(prompt, model, SUMMARY_MAX_TOKENS, operation="article_chunk_analysis")
    logger.info("article analysis done: %d tokens", tokens)

    section_type, topic, summary_text = parse_rewritten_chunk(raw)
    # Bielik tends to prefix the summary with a literal "Streszczenie:" label
    summary_text = re.sub(r'^\s*Streszczenie:?\s*', '', summary_text, flags=re.IGNORECASE)
    return {
        "type": section_type,
        "topic": topic,
        "corrected_text": None,
        "summary": summary_text.strip() if section_type == "TEMAT" and summary_text.strip() else None,
        "rewrite_ratio": None,
    }


def analyze_chunk(original_text: str, model: str,
                  position: int = 1, total: int = 1,
                  speakers: list[dict] | None = None,
                  prev_context: str = "", next_context: str = "", *,
                  templates: dict[str, prompt_templates.ResolvedTemplate] | None = None) -> dict:
    """Run full analysis pipeline on a single chunk.

    Returns dict:
        type          — "TEMAT" | "REKLAMA"
        topic         — short topic label from LLM
        corrected_text — rewritten transcript
        summary        — 2-3 sentence summary (None for REKLAMA)
        rewrite_ratio  — % of corrected vs original length
    """
    # CloudFerro Sherlock can enforce the JSON Schema, so it can safely return
    # all four fields in one call.  A transcript correction still has a
    # stronger fidelity requirement than the schema can express, therefore an
    # exhausted combined retry falls back per chunk to the proven two-pass
    # path instead of aborting a whole document analysis.
    if templates is None:
        templates = load_transcript_prompts(model)
    if combined := templates.get(prompt_templates.TASK_CHUNK_COMBINED):
        try:
            return analyze_combined_transcript_chunk(
                original_text, model, position, total, speakers=speakers,
                prev_context=prev_context, next_context=next_context, template=combined,
            )
        except ValueError as exc:
            logger.warning(
                "combined transcript chunk %d/%d failed validation; falling back to two-pass analysis: %s",
                position, total, exc,
            )

    raw_rewrite, ratio, rewrite_version = rewrite_chunk_text(
        original_text, model, position, total, prev_context=prev_context, next_context=next_context,
        template=templates[prompt_templates.TASK_CHUNK_REWRITE],
    )
    section_type, topic, corrected_text = parse_rewritten_chunk(raw_rewrite)

    versions = dict.fromkeys(("type", "topic", "corrected_text", "rewrite_ratio"), rewrite_version)
    summary = None
    if section_type == "TEMAT":
        summary, versions["summary"] = summarize_chunk_text(
            corrected_text or original_text, model, speakers=speakers,
            template=templates[prompt_templates.TASK_CHUNK_SUMMARY],
        )

    return {
        "type": section_type,
        "topic": topic,
        "corrected_text": corrected_text,
        "summary": summary,
        "rewrite_ratio": ratio,
        "prompt_versions": versions,
    }
