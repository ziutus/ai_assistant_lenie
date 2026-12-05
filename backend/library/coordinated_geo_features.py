"""Deterministic, quote-scoped elliptical geographic names; never global aliases."""

import re

from library.geo_feature_gazetteer import canonical_geo_feature_name
from library.transcript_chapter_boundaries import parse_sections

_HEAD = (r"(?:morz[aeu]?|morzem|mórz|morzom|morzami|morzach|zatok[aięąo]|zatok|"
         r"zatokom|zatokami|zatokach|zatoce|ocean\w*|cieśnin\w*|kanał\w*)")
_WORD = r"[A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż]+"
_START = re.compile(r"(?<!\w)(?P<head>(?i:" + _HEAD + r"))\s+(?P<adjective>" + _WORD + r")(?!\w)")
_NEXT = re.compile(r"(?:\s*,\s*(?:(?:i|oraz|a|czy)\s+)?|\s+(?:i|oraz|a|czy)\s+)(" + _WORD + r")(?!\w)")


def _ending_class(adjective):
    for endings in (("ego",), ("ym", "im"), ("e",), ("ej",), ("ą",)):
        if adjective.endswith(endings):
            return endings
    return None


def find_mentions(text):
    """Map canonical names to further adjectives and chapter-local 30-character quotes."""
    found = {}
    for section in parse_sections(text):
        body = section.body
        for start in _START.finditer(body):
            head = start["head"]
            if canonical_geo_feature_name(head + " " + start["adjective"]) is None:
                continue
            ending = _ending_class(start["adjective"])
            if ending is None:
                continue
            offset = start.end()
            while match := _NEXT.match(body, offset):
                if (_ending_class(match[1]) != ending
                        or re.match(r"\s+[A-ZĄĆĘŁŃÓŚŹŻ]", body[match.end():])):
                    break
                name = canonical_geo_feature_name(head + " " + match[1])
                if name is None:
                    break
                left, right = match.span(1)
                found.setdefault(name, []).append({
                    "form": match[1],
                    "quote": " ".join(body[max(0, left - 30):right + 30].split()),
                })
                offset = match.end()
    return found


def refresh_mentions(rows, text, document_id, exclusions=(), author=None):
    """Replace place evidence and return new rows, before manual decision replay.

    Match manual survivors by full names/variants so renamed or merged identities
    retain fresh evidence without creating a duplicate source on every refresh.
    Bare adjectives are deliberately never used as identity or exclusion keys.
    """
    from library.db.models import DocumentEntity
    from library.entity_service import PLACE_TYPES, is_excluded

    places = [row for row in rows if row.entity_type in PLACE_TYPES]
    for row in places:
        row.scoped_mentions = None
    added = []
    for name, mentions in find_mentions(text).items():
        if is_excluded(exclusions, "placeName", name, author, document_id=document_id):
            continue
        matches = [row for row in places if name.casefold() in {
            value.casefold() for value in (row.entity_text, *(row.variants or []))
        }]
        target = next((row for row in matches if row.source == "manual"), next(iter(matches), None))
        if target is None:
            target = DocumentEntity(document_id=document_id, entity_type="placeName", entity_text=name,
                                    mention_count=0, variants=[], source="ner")
            places.append(target)
            added.append(target)
        if target.place_verification_status == "rejected" or is_excluded(
            exclusions, target.entity_type, target.entity_text, author,
            raw_terms=target.variants or [], document_id=document_id,
        ):
            continue
        target.scoped_mentions = [*(target.scoped_mentions or []), *mentions]
    return added


def mention_count_expression():
    """SQL total for place registry counts and enrichment thresholds."""
    from sqlalchemy import func
    from library.db.models import DocumentEntity

    return DocumentEntity.mention_count + func.coalesce(func.jsonb_array_length(DocumentEntity.scoped_mentions), 0)

