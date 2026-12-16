"""Closed Polish ethnonym vocabulary and document-level mention extraction."""

import re

ETHNIC_GROUP_TYPE = "ethnicGroup"

_GROUP_FOR_FORM = {
    form: "Ujgurowie"
    for form in (
        "Ujgur", "Ujgura", "Ujgurowi", "Ujgurem", "Ujgurze", "Ujgurowie", "Ujgurzy",
        "Ujgurów", "Ujgurom", "Ujgurami", "Ujgurach",
        "Ujgurka", "Ujgurki", "Ujgurce", "Ujgurkę", "Ujgurką", "Ujgurko",
        "Ujgurek", "Ujgurkom", "Ujgurkami", "Ujgurkach",
    )
}
_GROUP_PATTERN = re.compile(r"(?<![\w-])(?:" + "|".join(_GROUP_FOR_FORM) + r")(?![\w-])")
_GROUP_FOR_QUERY = {form.casefold(): group for form, group in _GROUP_FOR_FORM.items()}
_COLLECTIVE_SUBJECTS = frozenset({"Koreańczycy", "Koreanki", "Ujgurowie", "Ujgurzy", "Ujgurki"})


def canonical_ethnic_group(text: str) -> str | None:
    return _GROUP_FOR_QUERY.get(text.strip().casefold())


def is_collective_subject(text: str) -> bool:
    return text in _COLLECTIVE_SUBJECTS


def annotate_ethnic_groups(entities: list[dict], text: str) -> list[dict]:
    """Supplement missed mentions and replace exact mislabels, keeping longer named spans."""
    matches = {(match.start(), match.end()): match.group() for match in _GROUP_PATTERN.finditer(text)}
    if not matches:
        return entities
    kept = [
        entity for entity in entities
        if not (
            entity.get("label") in {"persName", "geogName", "placeName", ETHNIC_GROUP_TYPE}
            and (entity.get("start"), entity.get("end")) in matches
        )
    ]
    spans = iter(sorted(
        (entity["start"], entity["end"]) for entity in kept
        if isinstance(entity.get("start"), int) and isinstance(entity.get("end"), int)
    ))
    next_span = next(spans, None)
    covered_until = 0
    for (start, end), surface in matches.items():
        while next_span is not None and next_span[0] < end:
            covered_until = max(covered_until, next_span[1])
            next_span = next(spans, None)
        if covered_until <= start:
            kept.append({
                "text": surface, "lemma": _GROUP_FOR_FORM[surface],
                "label": ETHNIC_GROUP_TYPE, "start": start, "end": end,
            })
    return kept
