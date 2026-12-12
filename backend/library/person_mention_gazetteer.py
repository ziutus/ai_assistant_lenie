"""Closed, case-sensitive supplement for Xi Jinping mentions missed by spaCy."""

import re
from collections import Counter

NAME = "Xi Jinping"
MENTION = re.compile(r"(?<!\w)Xi\s+Jinping(?:a|owi|iem|u)?(?!\w)")
FRAGMENT = re.compile(r"Jinping(?:a|owi|iem|u)?")


def merge_person_mentions(groups: dict[tuple[str, str], dict], text: str, raw: list[dict]) -> None:
    """Count full names once, retaining standalone NER mentions under the full name."""
    matches = list(MENTION.finditer(text))
    surfaces = Counter(match.group() for match in matches)
    if not surfaces:
        return
    # A surface budget works for older NER payloads without character offsets too:
    # identical standalone/overlapping fragments contribute the same final total.
    reported = Counter()
    overlaps = Counter()
    for entity in raw:
        if entity.get("label") != "persName":
            continue
        surface = entity.get("text", "")
        start, end = entity.get("start"), entity.get("end")
        if isinstance(start, int) and isinstance(end, int) and 0 <= start < end <= len(text):
            if any(match.start() <= start and end <= match.end() for match in matches):
                overlaps[surface] += 1
        else:
            reported[surface] += 1
    for surface, count in reported.items():
        if not surface:
            continue
        pattern = re.compile(rf"(?<!\w){re.escape(surface)}(?!\w)")
        available = sum(n * len(pattern.findall(form)) for form, n in surfaces.items()) - overlaps[surface]
        overlaps[surface] += min(count, max(0, available))

    target = {"count": sum(surfaces.values()), "variants": list(surfaces), "raw_lemmas": list(surfaces)}
    for key, group in list(groups.items()):
        if key[0] != "persName":
            continue
        forms = {key[1], *group.get("variants", [])}
        absorbed = 0
        for surface in overlaps:
            if " ".join(surface.split()) in forms:
                taken = min(overlaps[surface], group["count"] - absorbed)
                absorbed += taken
                overlaps[surface] -= taken
        remainder = group["count"] - absorbed
        if key[1] == NAME or FRAGMENT.fullmatch(key[1]):
            target["count"] += remainder
            for field in ("variants", "raw_lemmas"):
                for form in group.get(field, []):
                    if form not in target[field]:
                        target[field].append(form)
            del groups[key]
        elif absorbed:
            if remainder:
                group["count"] = remainder
            else:
                del groups[key]
    groups[("persName", NAME)] = target
