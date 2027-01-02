"""Extract and persist where a document's reporting/information originated."""

import json
import logging
import re
from urllib.parse import urlparse

from sqlalchemy import and_, func, or_, select

from library.db.models import (
    DocumentEntity,
    DocumentInformationSource,
    DocumentOrganization,
    InformationSource,
    InformationSourceAlias,
    Organization,
)
from library.org_generic_nouns import is_generic_group
from library.prompt_templates import load_active_prompt, resolve_document_analysis_prompt

logger = logging.getLogger(__name__)

ALLOWED_ROLES = {"original_reporting", "cited", "republication", "data_source"}
ALLOWED_RELATION_PREDICATES = {"issued_statement", "reported_by", "cited_by", "data_provided_to"}

KNOWN_REPORTING_SOURCES = (
    {
        "canonical_name": "AFP",
        "source_type": "agency",
        "domain": "afp.com",
        "aliases": ("AFP", "agencja AFP", "Agence France-Presse"),
    },
    {
        "canonical_name": "France24",
        "source_type": "broadcaster",
        "domain": "france24.com",
        "aliases": ("France24", "France 24"),
    },
    {
        "canonical_name": "The New York Times",
        "source_type": "newspaper",
        "domain": "nytimes.com",
        "aliases": ("The New York Times", "New York Times", "NYT"),
    },
)

# These verbs are deliberately conservative: a bare mention of a newspaper is
# not enough to claim that the document is based on its reporting.
REPORTING_VERBS = re.compile(
    r"\b(?:ujawni(?:ł|ła|ło)|ustali(?:ł|ła|ło)|poda(?:ł|ła|ło)|opisa(?:ł|ła|ło)|"
    r"donosi(?:ł|ła)?|informuje|poinformowa(?:ł|ła|ło)|napisa(?:ł|ła|ło))\b",
    re.IGNORECASE,
)

SOURCE_PREFIX = re.compile(
    r"(?:\bwedług|\bzdaniem|\bza\b(?!\s+czas(?:ów|u|y)\b)|\bjak\s+(?:podaje|informuje|donosi)|"
    r"\bpodają|\binformują|\bdonoszą|"
    r"\bpowołując\s+się\s+na|\bna\s+podstawie|\bdane\s+(?:od|z))\b(?=.{0,100}$)",
    re.IGNORECASE | re.DOTALL,
)
# A clause predicate such as "obwiniono" ends a preceding attribution cue:
# in "za operację obwiniono X", "za" introduces the accusation.
SOURCE_ATTRIBUTION_END = re.compile(
    r"\b(?:(?:poinformowa|poda|ujawni|ustali|opisa|napisa)(?:ł[ao]?|li|ły)|"
    r"donosi|donoszą|informuje|informują|twierdzi|twierdzą|obwiniono)\b",
    re.IGNORECASE,
)
SOURCE_SUFFIX = re.compile(
    r"^\s*(?:,?\s*)?(?:podaje|podają|informuje|informują|donosi|donoszą|"
    r"poinformował(?:a|o)?|ustalił(?:a|o)?|ujawnił(?:a|o)?)\b",
    re.IGNORECASE,
)
KNOWN_ORGANIZATION_SOURCES = {
    "bloomberg": {"canonical_name": "Bloomberg", "source_type": "agency", "domain": "bloomberg.com"},
    "kcna": {"canonical_name": "KCNA", "source_type": "agency", "domain": "kcna.kp"},
}

# "Jak ustaliła NRK", "według ustaleń stacji NRK": the outlet takes the finding on itself without saying what it
# rests on. That is original reporting, not an anonymous source. Only descriptive words written in lower case may
# stand between the phrase and the name ("norweska telewizja publiczna").
OWN_FINDINGS_PREFIX = re.compile(
    r"\b(?:jak\s+(?:nieoficjalnie\s+)?ustali(?:ł[ao]?|li|ły)|(?:według|wg|z)\s+(?:nieoficjalnych\s+)?ustaleń)"
    r"\s+(?:(?-i:[a-ząćęłńóśźż-]+)\s+){0,4}$",
    re.IGNORECASE,
)

# Titles are written as "The Telegraph" / „Bild": the quotes must not separate a name from its attribution.
QUOTE_CHARS = re.compile(r'["„”“«»]')

# A media outlet's own findings. These forms are too loose for other organizations ("policja ustala
# okoliczności", "dokumenty zebrane przez policję"), so they apply to media only.
MEDIA_SOURCE_TYPES = ("newspaper", "agency", "broadcaster", "portal")
_MEDIA_NOUN = r"(?:dziennik|gazet[aę]|tygodnik|magazyn|portal|serwis|agencj[aię]|telewizj[aię]|stacj[aię])"
_FINDING_VERB = r"(?:ujawnia(?:ją)?|ujawnił(?:a|o|y)?|ustalił(?:a|o|y)?|opisuje|opisał(?:a|o|y)?)"
MEDIA_NOUN_PREFIX = re.compile(rf"\b{_MEDIA_NOUN}\s+$", re.IGNORECASE)
MEDIA_FINDINGS_PREFIX = re.compile(
    # "jak ujawnia X", "- ujawnił X", "ujawnia dziennik X"
    rf"(?:(?:\bjak|[-–—])\s+{_FINDING_VERB}\s+(?:{_MEDIA_NOUN}\s+)?"
    rf"|\b{_FINDING_VERB}\s+{_MEDIA_NOUN}\s+"
    # "dokumenty zebrane przez X", "śledztwo przeprowadzone przez X"
    r"|\b(?:ujawnion|zebran|zdobyt|uzyskan|zgromadzon|przeanalizowan|przeprowadzon)\w*\s+przez\s+"
    rf"(?:{_MEDIA_NOUN}\s+)?)$",
    re.IGNORECASE,
)
MEDIA_FINDINGS_SUFFIX = re.compile(rf"^\s*(?:,\s*)?{_FINDING_VERB}\b", re.IGNORECASE)

SPEAKER_ATTRIBUTION = re.compile(
    r"^\s+(?:powiedział|stwierdził|oświadczył|przyznał|wyjaśnił)a?"
    r"(?:\s+(?:stacji|telewizji|agencji|dziennikowi|gazecie|portalowi)\s+[^:,.!?\n]{1,100})?"
    r"\s*(?::|,\s+że\b)",
    re.IGNORECASE,
)


def publisher_domain(url: str) -> str | None:
    host = (urlparse(url or "").hostname or "").lower()
    return host.removeprefix("www.") or None


def extract_known_reporting_sources(text: str) -> list[dict]:
    """Detect well-known reporting sources using grounded, conservative rules."""
    sentences = re.split(r"(?<=[.!?])\s+|\n+", text)
    result = []
    for known in KNOWN_REPORTING_SOURCES:
        for sentence in sentences:
            mention = next((
                alias for alias in known["aliases"]
                if re.search(rf"(?<!\w){re.escape(alias)}(?!\w)", sentence, re.IGNORECASE)
            ), None)
            if mention and REPORTING_VERBS.search(sentence):
                result.append({
                    "canonical_name": known["canonical_name"],
                    "raw_mention": mention,
                    "role": "original_reporting",
                    "source_type": known["source_type"],
                    "domain": known["domain"],
                    "evidence_excerpt": sentence.strip(),
                    "confidence": 100,
                    "extraction_method": "rule",
                })
                break
    return result


def _alternation(names: list[str]) -> str:
    return "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True)) or r"(?!)"


def _without_co_authors(prefix: str, suffix: str, before_names: list[str],
                        after_names: list[str]) -> tuple[str, str, bool]:
    """Cut the co-authors of a list off a mention, so that it shares their attribution.

    "przez X i Y" reads as "przez Y", "X i Y ujawniły" as "X ujawniły". A comma continues a list only when "i" /
    "oraz" already closed it: "Jak ujawnia X, Y zaprzecza" says nothing about Y. The third value tells that an
    earlier name of the list was cut off.
    """
    names = _alternation(before_names)
    noun = rf"(?:{_MEDIA_NOUN}\s+)?"
    before = re.search(rf"(?<!\w)(?:{names})\s+(?:i|oraz)\s+{noun}$", prefix, re.IGNORECASE)
    shared = before is not None
    while before:
        prefix = prefix[:before.start()]
        before = re.search(rf"(?<!\w)(?:{names})\s*,\s*{noun}$", prefix, re.IGNORECASE)
    after = re.match(rf"\s+(?:i|oraz)\s+{noun}(?:{_alternation(after_names)})(?!\w)", suffix, re.IGNORECASE)
    if after:
        suffix = suffix[after.end():]
    return prefix, suffix, shared


def _own_findings(
    sentences: list[str], variants: list[str], is_media: bool, outlets: list[str], organization_names: list[str],
) -> tuple[int, str] | None:
    """The first ``(sentence index, mention)`` that presents the named organization's own findings."""
    for index, sentence in enumerate(sentences):
        for variant in variants:
            for match in re.finditer(rf"(?<!\w){re.escape(variant)}(?!\w)", sentence, re.IGNORECASE):
                # Anyone shares an outlet's attribution; an outlet also reads past any co-author listed after it.
                prefix, suffix, shared = _without_co_authors(
                    sentence[:match.start()], sentence[match.end():], outlets,
                    organization_names if is_media else outlets,
                )
                if OWN_FINDINGS_PREFIX.search(prefix):
                    return index, match.group(0)
                media = is_media or shared or MEDIA_NOUN_PREFIX.search(prefix)
                if media and (MEDIA_FINDINGS_PREFIX.search(prefix) or MEDIA_FINDINGS_SUFFIX.search(suffix)):
                    return index, match.group(0)
    return None


def _with_media_flags(session, organizations: list[dict] | list[str]) -> list[dict] | list[str]:
    """Mark the registry organizations that are media outlets (by their type or their information source)."""
    ids = [
        item["organization_id"] for item in organizations
        if isinstance(item, dict) and item.get("organization_id") is not None
    ]
    if not ids:
        return organizations
    media = set(session.scalars(select(Organization.id).where(
        Organization.id.in_(ids), Organization.organization_type == "media",
    )).all())
    media.update(session.scalars(select(InformationSource.organization_id).where(
        InformationSource.organization_id.in_(ids), InformationSource.source_type.in_(MEDIA_SOURCE_TYPES),
    )).all())
    return [
        {**item, "is_media": item.get("organization_id") in media} if isinstance(item, dict) else item
        for item in organizations
    ]


def extract_ner_cited_sources(text: str, organizations: list[dict] | list[str]) -> list[dict]:
    """Classify NER organizations as cited sources using grounded attribution phrases."""
    originals = [part.strip() for part in re.split(r"(?<=[.!?])\s+|\n+", text) if part.strip()]
    # Matching runs without quotation marks; the stored evidence keeps them.
    sentences = [QUOTE_CHARS.sub("", part) for part in originals]
    result: list[dict] = []
    seen: set[str] = set()
    # A co-author listed next to a media outlet of this document shares its attribution.
    organization_names: list[str] = []
    outlets: list[str] = []
    for item in organizations:
        if isinstance(item, str):
            values, media = [item], False
        else:
            values = [item.get("text") or item.get("canonical_name"), *(item.get("variants") or [])]
            media = bool(item.get("is_media"))
        names = [plain for value in values if (plain := QUOTE_CHARS.sub("", str(value or "")).strip())]
        organization_names.extend(names)
        if media:
            outlets.extend(names)
    for organization in organizations:
        if isinstance(organization, str):
            canonical_name, variants, organization_id = organization, [organization], None
        else:
            canonical_name = str(organization.get("text") or organization.get("canonical_name") or "").strip()
            variants = [
                str(value).strip()
                for value in [canonical_name, *(organization.get("variants") or [])]
                if str(value).strip()
            ]
            organization_id = organization.get("organization_id")
        if not canonical_name:
            continue
        is_media = isinstance(organization, dict) and bool(organization.get("is_media"))
        variants = [plain for value in variants if (plain := QUOTE_CHARS.sub("", value).strip())]
        if organization_id is None and is_generic_group(canonical_name, variants):
            # "trybunał" alone is no source: it would become a global alias of whichever tribunal came first.
            continue
        findings = _own_findings(sentences, variants, is_media, outlets, organization_names)
        for index in [findings[0]] if findings else range(len(sentences)):
            sentence = sentences[index]
            match = next((
                match
                for variant in variants
                if (match := re.search(rf"(?<!\w){re.escape(variant)}(?!\w)", sentence, re.IGNORECASE))
            ), None)
            if match is None:
                continue
            prefix_clause = re.split(r"[,;:]", sentence[:match.start()])[-1]
            suffix = sentence[match.end():]
            # "EDF poinformował ... — podają AFP" must not turn EDF into a
            # reporting outlet.  The later attribution belongs to the outlets
            # after "podają", which SOURCE_PREFIX will match when their own
            # mentions are visited below.  Keep the suffix form for ordinary
            # "AFP poinformowała", where no later attribution redirects it.
            later_reporting_attribution = re.search(
                r"(?:[-–—]\s*)?podaj(?:e|ą)\s+", suffix, re.IGNORECASE,
            )
            prefix_attribution = any(
                not SOURCE_ATTRIBUTION_END.search(prefix_clause[cue.end():])
                for cue in SOURCE_PREFIX.finditer(prefix_clause)
            )
            if not (findings
                    or prefix_attribution
                    or re.search(
                        r"\b(?:donosi(?:ła?)?|informowała?|podawała?|pisała?)\s+"
                        r"(?:\w+\s+){0,2}(?:portal|serwis|dziennik|gazeta|agencja|telewizja|stacja|tygodnik)\s+$",
                        prefix_clause, re.IGNORECASE,
                    )
                    or re.search(
                        r"^\s*,\s*(?:[^,.;:!?\n]{1,40},\s*){0,2}"
                        r"(?:(?:zresztą|również|także|też)\s+){0,2}powołując\s+się\s+na\b",
                        suffix, re.IGNORECASE,
                    )
                    or (SOURCE_SUFFIX.search(suffix) and not later_reporting_attribution)):
                continue
            known = KNOWN_ORGANIZATION_SOURCES.get(canonical_name.casefold(), {})
            normalized_name = known.get("canonical_name", canonical_name)
            key = normalized_name.casefold()
            if key in seen:
                break
            seen.add(key)
            result.append({
                "canonical_name": normalized_name,
                "raw_mention": findings[1] if findings else match.group(0),
                "role": "original_reporting" if findings else "cited",
                "source_type": known.get("source_type", "organization"),
                "domain": known.get("domain"),
                "evidence_excerpt": originals[index][:1000],
                "confidence": 90,
                "extraction_method": "ner_context_rule",
                "organization_id": organization_id,
            })
            break
    return result


def extract_ner_cited_people(text: str, people: list[str]) -> list[dict]:
    """Find a named subject of an explicit speech attribution."""
    from library.source_attribution import split_sentences

    # Match the canonical form in subject position. Oblique NER variants
    # can instead name the addressee of the statement.
    names = {name.casefold(): name for name in people if len(name.split()) >= 2}
    if not names:
        return []
    alternatives = "|".join(re.escape(name) for name in sorted(names, key=len, reverse=True))
    speaker = re.compile(rf"^(?:(?:gen|adm|prof|dr|mjr|płk)\.?\s+)?({alternatives})(?!\w)", re.IGNORECASE)
    result = []
    for sentence in split_sentences(text):
        match = speaker.match(sentence)
        if match is None or not SPEAKER_ATTRIBUTION.match(sentence[match.end():]):
            continue
        mention = match[1]
        name = names.pop(mention.casefold(), None)
        if name is not None:
            result.append({
                "canonical_name": name,
                "raw_mention": mention,
                "role": "cited",
                "source_type": "person",
                "evidence_excerpt": sentence[:1000],
                "confidence": 90,
                "extraction_method": "ner_context_rule",
            })
    return result


def _normalize_known_source(item: dict) -> dict:
    """Map LLM spelling variants onto the same canonical source record."""
    names = {
        str(item.get("canonical_name") or "").strip().lower(),
        str(item.get("raw_mention") or "").strip().lower(),
    }
    for known in KNOWN_REPORTING_SOURCES:
        if names & {alias.lower() for alias in known["aliases"]}:
            return {
                **item,
                "canonical_name": known["canonical_name"],
                "source_type": known["source_type"],
                "domain": known["domain"],
            }
    return item


def _json_array(raw: str) -> list[dict]:
    match = re.search(r"\[", raw)
    try:
        # raw_decode intentionally accepts harmless prose after the first JSON
        # value. Some providers append a short explanation despite the prompt.
        value, _ = json.JSONDecoder().raw_decode(raw[match.start():]) if match else (None, 0)
    except json.JSONDecodeError:
        value = None
    if value is None:
        # Odpowiedź bywa ucięta limitem tokenów — odzyskaj kompletne obiekty
        # z prefiksu tablicy (ten sam mechanizm co przy wydarzeniach).
        from library.timeline_events import _complete_array_prefix

        repaired = _complete_array_prefix(raw)
        if repaired is None:
            raise ValueError("LLM response contains no recoverable JSON array")
        value = json.loads(repaired)
    if not isinstance(value, list):
        raise ValueError("LLM response is not a JSON array")
    return [item for item in value if isinstance(item, dict)]


def extract_information_sources(text: str, title: str, model: str) -> list[dict]:
    """Use the LLM to classify explicitly attributed sources in an article."""
    from library.chunk_llm_analysis import call_model

    prompt = resolve_document_analysis_prompt("information_provenance", title=title, text=text)
    # 1200 tokenów nie starczało na artykuły z długą listą źródeł — odpowiedź
    # była ucinana w połowie obiektu JSON.
    raw, _ = call_model(prompt.user, model, max_tokens=2400, operation="information_provenance",
                        prompt_version=prompt.label)
    candidates = _json_array(raw)
    result = []
    for item in candidates:
        name = str(item.get("canonical_name") or "").strip()
        mention = str(item.get("raw_mention") or "").strip()
        evidence = str(item.get("evidence_excerpt") or "").strip()
        role = item.get("role")
        try:
            confidence = max(0, min(100, int(item.get("confidence", 0))))
        except (TypeError, ValueError):
            confidence = 0
        # Grounding guard: never persist an invented quote/name.
        if (not name or not mention or role not in ALLOWED_ROLES or confidence < 60
                or mention.lower() not in text.lower() or evidence not in text):
            continue
        result.append({
            "canonical_name": name,
            "raw_mention": mention,
            "role": role,
            "source_type": str(item.get("source_type") or "other")[:30],
            "domain": (str(item.get("domain")).strip() if item.get("domain") else None),
            "evidence_excerpt": evidence,
            "confidence": confidence,
            "prompt_version": prompt.label,
        })
    return result


def analyze_source_relationships(quote: str, model: str, candidates: list[str]) -> list[dict]:
    """Suggest grounded source-chain relations for one reviewer-selected quote.

    Suggestions remain transient: an LLM result must never alter the graph
    until a reviewer gets an explicit accept/reject action.
    """
    # Keep matching strict while tolerating presentation-only differences such
    # as "France 24" vs "France24" or markdown emphasis.
    def compact(value: str) -> str:
        return re.sub(r"[^\w]+", "", value.casefold(), flags=re.UNICODE)

    quote_compact = compact(quote)
    candidates_by_compact = {compact(candidate): candidate for candidate in candidates if compact(candidate)}
    # Try deterministic patterns before spending an LLM call.  Both endpoints
    # must already be known document entities and occur verbatim in the quote.
    reporting_match = re.search(r"(?:[-–—]\s*)?podaj(?:ą|e)\s+(.+)", quote, re.IGNORECASE | re.DOTALL)
    if reporting_match:
        before_reporting = quote[:reporting_match.start()]
        after_reporting = reporting_match.group(1)
        reporters = [
            canonical for compact_name, canonical in candidates_by_compact.items()
            if compact_name in compact(after_reporting)
        ]
        deterministic_result = []
        for compact_name, canonical in candidates_by_compact.items():
            if compact_name not in compact(before_reporting):
                continue
            escaped = re.escape(canonical)
            if not re.search(
                rf"(?:w\s+komunikacie\s+)?{escaped}\s+(?:poinformował|poinformowała|poinformowali|oświadczył|oświadczyła)",
                before_reporting,
                re.IGNORECASE,
            ):
                continue
            deterministic_result.extend({
                "subject": canonical,
                "predicate": "issued_statement",
                "object": reporter,
                "evidence_excerpt": quote,
                "confidence": 95,
            } for reporter in reporters if reporter != canonical)
        if deterministic_result:
            return deterministic_result

    from library.chunk_llm_analysis import call_model
    candidate_list = "\n".join(f"- {candidate}" for candidate in candidates)
    prompt = resolve_document_analysis_prompt("source_relationship_analysis", candidate_list=candidate_list, quote=quote)
    raw, _ = call_model(prompt.user, model, max_tokens=900, operation="source_relationship_analysis",
                        prompt_version=prompt.label)
    result = []
    for item in _json_array(raw):
        subject = str(item.get("subject") or "").strip()
        predicate = str(item.get("predicate") or "").strip()
        object_name = str(item.get("object") or "").strip()
        evidence = str(item.get("evidence_excerpt") or "").strip()
        try:
            confidence = max(0, min(100, int(item.get("confidence", 0))))
        except (TypeError, ValueError):
            confidence = 0
        if (predicate not in ALLOWED_RELATION_PREDICATES or confidence < 60
                or not subject or not object_name or not evidence
                or compact(subject) not in quote_compact or compact(object_name) not in quote_compact
                or compact(subject) not in candidates_by_compact or compact(object_name) not in candidates_by_compact
                or compact(evidence) not in quote_compact):
            continue
        result.append({
            "subject": candidates_by_compact[compact(subject)], "predicate": predicate,
            "object": candidates_by_compact[compact(object_name)],
            "evidence_excerpt": evidence, "confidence": confidence, "prompt_version": prompt.label,
        })
    return result


def _find_source(session, canonical_name: str) -> InformationSource | None:
    lowered = canonical_name.lower()
    source = session.scalar(select(InformationSource).where(
        func.lower(InformationSource.canonical_name) == lowered
    ))
    if source is not None:
        return source
    alias = session.scalar(select(InformationSourceAlias).where(
        func.lower(InformationSourceAlias.alias) == lowered
    ))
    return alias.source if alias is not None else None


def _find_source_by_organization(session, organization_id: int) -> InformationSource | None:
    return session.scalar(select(InformationSource).where(InformationSource.organization_id == organization_id))


def _get_or_create_source(session, item: dict) -> InformationSource:
    organization_id = item.get("organization_id")
    if organization_id is not None:
        # This source IS an organization already resolved via the
        # organizations registry (library/organization_registry.py) — resolve
        # by that FK, not by name, and don't maintain a second, independent
        # alias set: name variants already live in organization_aliases.
        # See docs/adr/adr-038-organization-registry-global-aliases.md, decision 6.
        source = _find_source_by_organization(session, organization_id)
        if source is None:
            # A source may have been created before the organization registry
            # existed.  Reuse that canonical-name row and attach its missing FK
            # instead of attempting an INSERT that violates canonical_name's
            # global uniqueness (e.g. an existing legacy "MSZ" source).
            source = _find_source(session, item["canonical_name"])
        if source is None:
            source = InformationSource(
                canonical_name=item["canonical_name"],
                source_type=item.get("source_type"),
                domain=item.get("domain"),
                organization_id=organization_id,
            )
            session.add(source)
            session.flush()
        else:
            if source.organization_id is None:
                source.organization_id = organization_id
            if not source.domain and item.get("domain"):
                source.domain = item["domain"]
        return source

    source = _find_source(session, item["canonical_name"])
    if source is None:
        source = InformationSource(
            canonical_name=item["canonical_name"],
            source_type=item.get("source_type"),
            domain=item.get("domain"),
        )
        session.add(source)
        session.flush()
    elif not source.domain and item.get("domain"):
        source.domain = item["domain"]
    mention = item.get("raw_mention", "").strip()
    known = {a.alias.lower() for a in source.aliases}
    if mention and mention.lower() != source.canonical_name.lower() and mention.lower() not in known:
        session.add(InformationSourceAlias(source=source, alias=mention))
    return source


def _source_names(session, doc_id: int, link: DocumentInformationSource) -> list[str]:
    """Every spelling under which the document may name a source: registry name, mention, aliases, NER variants."""
    source = link.source
    names = [source.canonical_name, link.raw_mention, *(alias.alias for alias in source.aliases)]
    if source.organization_id is not None:
        rows = session.execute(
            select(DocumentEntity).join(
                DocumentOrganization, DocumentOrganization.document_entity_id == DocumentEntity.id,
            ).where(
                DocumentOrganization.document_id == doc_id,
                DocumentOrganization.organization_id == source.organization_id,
            )
        ).scalars().all()
        for row in rows:
            names.extend([row.entity_text, *(row.variants or [])])
    return list(dict.fromkeys(name.strip() for name in names if name and name.strip()))


def clear_source_prompt_versions(session, source_id):
    """Clear document link provenance when the shared source identity is edited."""
    links = session.scalars(select(DocumentInformationSource).where(
        DocumentInformationSource.source_id == source_id,
    )).all()
    for link in links:
        link.prompt_version = link.attribution_prompt_version = None


def apply_source_attribution(session, doc, text: str, model: str | None = None) -> dict:
    """Set how the text attributes each cited source of the document (anonymous / official / leaked / unspecified).

    Rules always run; ``model`` adds one LLM call per source for the sentences the rules could not decide. A value
    a reviewer set (``attribution_method == "manual"``) is left alone. Returns ``{"updated": [...]}``.
    """
    from library.source_attribution import ATTRIBUTABLE_ROLES, compute_attribution

    session.flush()
    links = session.execute(select(DocumentInformationSource).where(
        DocumentInformationSource.document_id == doc.id,
        DocumentInformationSource.role.in_(ATTRIBUTABLE_ROLES),
        DocumentInformationSource.review_status != "rejected",
    )).scalars().all()
    template = load_active_prompt("source_attribution", "source_attribution") if model else None
    updated = []
    for link in links:
        if link.attribution_method == "manual":
            continue
        result = compute_attribution(text, _source_names(session, doc.id, link), model, template=template)
        link.attribution = result["attribution"]
        link.attribution_counts = result["counts"]
        link.attribution_method = result["method"]
        link.attribution_prompt_version = result.get("prompt_version")
        updated.append({"source": link.source.canonical_name, **result})
    return {"updated": updated}


def refresh_document_information_sources(session, doc, text: str, model: str) -> dict:
    """Refresh automatic provenance links without deleting human review decisions."""
    from library.relationship_audit import audit_removals

    # Publications the timeline extractor found are not derived by this refresh, so it must not wipe them.
    removable = session.execute(select(DocumentInformationSource).where(
        DocumentInformationSource.document_id == doc.id,
        DocumentInformationSource.review_status.notin_(("approved", "rejected")),
        DocumentInformationSource.extraction_method != "timeline_publication",
    )).scalars().all()
    audit_removals(session, doc.id, "information_source", "llm_refresh", removable, lambda row: {
        "source_id": row.source_id, "role": row.role, "raw_mention": row.raw_mention,
        "review_status": row.review_status, "extraction_method": row.extraction_method,
    })
    for row in removable:
        session.delete(row)

    surviving_links = session.execute(select(DocumentInformationSource).where(
        DocumentInformationSource.document_id == doc.id,
    )).scalars().all()
    seen = {(link.source_id, link.role) for link in surviving_links}
    created = []
    domain = publisher_domain(doc.url)
    if domain:
        publisher_item = {
            "canonical_name": domain,
            "raw_mention": domain,
            "source_type": "portal",
            "domain": domain,
        }
        publisher = _get_or_create_source(session, publisher_item)
        if (publisher.id, "publisher") not in seen:
            session.add(DocumentInformationSource(
                document_id=doc.id,
                source_id=publisher.id,
                role="publisher",
                raw_mention=domain,
                source_url=doc.url,
                evidence_excerpt=None,
                confidence=100,
                extraction_method="url",
                review_status="auto_accepted",
            ))
            seen.add((publisher.id, "publisher"))
            created.append((publisher.canonical_name, "publisher"))

    entity_rows = session.execute(select(DocumentEntity).where(
        DocumentEntity.document_id == doc.id,
        DocumentEntity.entity_type.in_(("orgName", "persName")),
    )).scalars().all()
    organization_ids_by_entity = {
        link.document_entity_id: link.organization_id
        for link in session.execute(select(DocumentOrganization).where(
            DocumentOrganization.document_id == doc.id,
        )).scalars().all()
    }
    candidates = extract_ner_cited_sources(text, _with_media_flags(session, [
        {
            "text": row.entity_text,
            "variants": row.variants or [],
            "organization_id": organization_ids_by_entity.get(row.id),
        }
        for row in entity_rows if row.entity_type == "orgName"
    ]))
    candidates.extend(extract_ner_cited_people(text, [
        row.entity_text for row in entity_rows if row.entity_type == "persName"
    ]))
    candidates.extend(extract_known_reporting_sources(text))
    try:
        llm_candidates = extract_information_sources(text, doc.title or "", model)
    except Exception:
        logger.exception("information-source LLM extraction failed for document %s", doc.id)
        llm_candidates = []
    candidates.extend(_normalize_known_source(item) for item in llm_candidates)

    for item in candidates:
        source = _get_or_create_source(session, item)
        key = (source.id, item["role"])
        if key in seen or (item["role"] == "cited" and (source.id, "original_reporting") in seen):
            continue
        seen.add(key)
        session.add(DocumentInformationSource(
            document_id=doc.id,
            source_id=source.id,
            role=item["role"],
            raw_mention=item["raw_mention"],
            source_url=None,
            evidence_excerpt=item["evidence_excerpt"],
            confidence=item["confidence"],
            extraction_method=item.get("extraction_method", "llm"),
            prompt_version=item.get("prompt_version"),
            review_status="auto_accepted" if item["confidence"] >= 80 else "needs_review",
        ))
        created.append((source.canonical_name, item["role"]))
    apply_source_attribution(session, doc, text, model)
    return {"sources": created}


def refresh_rule_based_sources(session, doc, items: list[dict]) -> dict:
    """Persist deterministic (non-LLM) source links detected during article
    cleanup — e.g. Interia's recurring "bliżej świata" foreign-source
    attribution paragraph (`library/article_cleaner.py`), which is stripped
    from the article text at cleanup time, before `refresh_document_information_sources()`
    (the LLM step) ever runs over it. Additive/idempotent: only replaces rows
    from this same extraction method, leaving publisher/LLM/NER links intact.
    """
    from library.relationship_audit import audit_removals
    removable = session.execute(select(DocumentInformationSource).where(
        DocumentInformationSource.document_id == doc.id,
        DocumentInformationSource.extraction_method == "rule",
        DocumentInformationSource.review_status.notin_(("approved", "rejected")),
    )).scalars().all()
    audit_removals(session, doc.id, "information_source", "rule_refresh", removable, lambda row: {
        "source_id": row.source_id, "role": row.role, "raw_mention": row.raw_mention,
        "review_status": row.review_status, "extraction_method": row.extraction_method,
    })
    for row in removable:
        session.delete(row)
    surviving_links = session.execute(select(DocumentInformationSource).where(
        DocumentInformationSource.document_id == doc.id,
    )).scalars().all()
    seen = {(link.source_id, link.role) for link in surviving_links}
    created = []
    for item in items:
        source = _get_or_create_source(session, item)
        key = (source.id, item["role"])
        if key in seen:
            continue
        seen.add(key)
        session.add(DocumentInformationSource(
            document_id=doc.id,
            source_id=source.id,
            role=item["role"],
            raw_mention=item["raw_mention"],
            source_url=None,
            evidence_excerpt=item.get("evidence_excerpt"),
            confidence=item["confidence"],
            extraction_method="rule",
            review_status="auto_accepted",
        ))
        created.append((source.canonical_name, item["role"]))
    return {"sources": created}


def removable_ner_source_link():
    """SQL predicate for a source link with no human review or attribution."""
    return and_(
        DocumentInformationSource.extraction_method == "ner_context_rule",
        DocumentInformationSource.review_status.notin_(("approved", "rejected")),
        or_(DocumentInformationSource.attribution_method.is_(None),
            DocumentInformationSource.attribution_method != "manual"),
    )


def remove_ner_source_links(session, links, *, reason: str) -> None:
    """Audit and queue deletion of links already selected by the caller."""
    from library.relationship_audit import audit_removals

    for link in links:
        audit_removals(session, link.document_id, "information_source", reason, [link], lambda row: {
            "source_id": row.source_id, "role": row.role, "raw_mention": row.raw_mention,
            "review_status": row.review_status, "extraction_method": row.extraction_method,
        })
        session.delete(link)


def remove_organization_ner_source_links(session, document_id: int, organization_id: int) -> None:
    """Remove only the unreviewed NER provenance for this organization in this document."""
    links = session.execute(select(DocumentInformationSource).join(InformationSource).where(
        DocumentInformationSource.document_id == document_id,
        InformationSource.organization_id == organization_id,
        removable_ner_source_link(),
    ).with_for_update(of=DocumentInformationSource)).scalars().all()
    remove_ner_source_links(session, links, reason="organization_entity_correction")


def refresh_ner_cited_sources(
    session, doc, text: str, organizations: list[dict], *, people: list[str] | None = None,
) -> dict:
    """Refresh only cheap NER/context source links, preserving URL and LLM provenance."""
    removable = session.execute(select(DocumentInformationSource).where(
        DocumentInformationSource.document_id == doc.id,
        removable_ner_source_link(),
    ).with_for_update()).scalars().all()
    remove_ner_source_links(session, removable, reason="ner_refresh")
    created = []
    candidates = extract_ner_cited_sources(text, _with_media_flags(session, organizations))
    candidates.extend(extract_ner_cited_people(text, people or []))
    for item in candidates:
        source = _get_or_create_source(session, item)
        existing = session.scalar(select(DocumentInformationSource).where(
            DocumentInformationSource.document_id == doc.id,
            DocumentInformationSource.source_id == source.id,
            DocumentInformationSource.role.in_(("cited", "original_reporting")),
        ))
        if existing is not None:
            continue
        session.add(DocumentInformationSource(
            document_id=doc.id,
            source_id=source.id,
            role=item["role"],
            raw_mention=item["raw_mention"],
            source_url=None,
            evidence_excerpt=item["evidence_excerpt"],
            confidence=item["confidence"],
            extraction_method="ner_context_rule",
            review_status="auto_accepted",
        ))
        created.append(source.canonical_name)
    # The cheap path: rules only, no model (a row found earlier by another extractor gets its attribution too).
    apply_source_attribution(session, doc, text)
    return {"sources": created}
