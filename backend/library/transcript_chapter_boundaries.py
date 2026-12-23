"""Lossless H2 transcript sections and sentence-based chapter boundary edits."""

import re
from dataclasses import dataclass

_HEADING = re.compile(r"^## [^\r\n]*", re.MULTILINE)
_END = re.compile(r"[.!?…]+(?=\s|$)")
_ABBREVIATION = re.compile(
    r"(?:\b(?:np|itp|itd|tj|tzn|dr|prof|mgr|inż|ul|al|nr|pkt|ust|art|godz|ok|r|im|ds)"
    r"|\bm\.in|\btzw)\.$", re.IGNORECASE,
)
_ABBREVIATION_WINDOW = 8  # > longest abbreviation + a preceding char so \b sees a real neighbour


@dataclass(frozen=True)
class Section:
    """Raw heading (empty for preamble) and body, including all whitespace."""

    heading: str
    body: str


def parse_sections(text: str) -> list[Section]:
    matches = list(_HEADING.finditer(text))
    sections = []
    first = matches[0].start() if matches else len(text)
    if first or not matches:
        sections.append(Section("", text[:first]))
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        sections.append(Section(match.group(), text[match.end():end]))
    return sections


def render_sections(sections: list[Section]) -> str:
    return "".join(section.heading + section.body for section in sections)


def _sentence_spans(body: str) -> list[tuple[int, int]]:
    """Offsets retain paragraphs; decimals and dotted abbreviations stay whole."""
    spans = []
    start = 0
    for match in _END.finditer(body):
        # Only the last few characters can hold an abbreviation (longest match is 5 chars); slicing
        # the whole prefix made this quadratic on long transcripts.
        if match.group() == "." and _ABBREVIATION.search(body[max(0, match.end() - _ABBREVIATION_WINDOW):match.end()]):
            continue
        if body[start:match.end()].strip():
            spans.append((start, match.end()))
        start = match.end()
    if body[start:].strip():
        spans.append((start, len(body)))
    return spans


_PARAGRAPH_GAP = re.compile(r"\n[ \t\r]*\n")


def _sentence_items(body: str) -> list[dict]:
    """Numbered sentences; ``paragraph_start`` (only when true) marks a blank line before the sentence."""
    items = []
    for index, (start, end) in enumerate(_sentence_spans(body), 1):
        raw = body[start:end]
        item = {"index": index, "text": raw.strip()}
        if index > 1 and _PARAGRAPH_GAP.search(raw[:len(raw) - len(raw.lstrip())]):
            item["paragraph_start"] = True
        items.append(item)
    return items


def describe_sections(text: str, *, with_sentences: bool = False, stored_types=None, stored_notes=None) -> list[dict]:
    """Describe H2 chapters, with position 0 reserved for an optional preamble."""
    types = resolve_chapter_types(text, stored_types)
    notes = resolve_chapter_notes(text, stored_notes)
    result = []
    position = 0
    for section in parse_sections(text):
        if section.heading:
            position += 1
        elif not section.body:
            continue
        sentences = [section.body[start:end].strip() for start, end in _sentence_spans(section.body)]
        result.append({
            "position": position,
            "note": notes[position - 1] if section.heading else "",
            "type": types[position - 1] if section.heading else "TEMAT",
            "title": section.heading[3:].strip() if section.heading else "",
            "is_preamble": not bool(section.heading),
            "sentence_count": len(sentences),
            "char_length": len(section.body),
            "first_sentences": sentences[:2],
            "last_sentences": sentences[-2:],
            **({"sentences": _sentence_items(section.body)} if with_sentences else {}),
        })
    return result


def _content(sections: list[Section]) -> str:
    return re.sub(r"\s", "", "".join(section.body for section in sections))


def move_boundary(text: str, position: int, sentences: int) -> str:
    """Move one H2 heading, retaining transcript order and internal paragraphs."""
    sections = parse_sections(text)
    chapters = [index for index, section in enumerate(sections) if section.heading]
    if type(position) is not int or not 2 <= position <= len(chapters):
        raise ValueError("Wybierz granicę od drugiego do ostatniego rozdziału.")
    if type(sentences) is not int or sentences == 0:
        raise ValueError("Liczba zdań musi być niezerową liczbą całkowitą.")
    index = chapters[position - 1]
    previous, current = sections[index - 1:index + 1]
    left = _sentence_spans(previous.body)
    right = _sentence_spans(current.body)
    if not left or not right or (sentences > 0 and sentences >= len(right)) or (
        sentences < 0 and -sentences >= len(left)
    ):
        raise ValueError("Przesunięcie nie może pozostawić rozdziału bez zdań.")

    # Keep a paragraph at the old heading, without accumulating blank lines on repeated edits.
    newline = "\r\n" if "\r\n" in current.body else "\n"
    prefix = previous.body.rstrip() + newline * 2
    body = current.body.lstrip()
    merged = prefix + body
    boundary = (len(prefix) + _sentence_spans(body)[sentences - 1][1] if sentences > 0
                else left[len(left) + sentences - 1][1])
    updated = sections.copy()
    updated[index - 1] = Section(previous.heading, merged[:boundary].rstrip() + newline * 2)
    updated[index] = Section(current.heading, newline * 2 + merged[boundary:].lstrip())
    result = render_sections(updated)
    reparsed = parse_sections(result)
    assert _content(sections) == _content(reparsed), "Transcript content changed"
    assert [s.heading for s in sections if s.heading] == [s.heading for s in reparsed if s.heading]
    return result


def _section_index(sections: list[Section], position: int, *, allow_preamble: bool = False) -> int:
    chapters = [index for index, section in enumerate(sections) if section.heading]
    if type(position) is int:
        if allow_preamble and position == 0 and sections and not sections[0].heading and sections[0].body:
            return 0
        if 1 <= position <= len(chapters):
            return chapters[position - 1]
    raise ValueError("Nie ma rozdziału o podanym numerze.")


def chapter_sentences(text: str, position: int) -> dict:
    """Return sentence text for one chapter only (position 0 denotes the preamble)."""
    sections = parse_sections(text)
    section = sections[_section_index(sections, position, allow_preamble=True)]
    return {
        "position": position,
        "title": section.heading[3:].strip() if section.heading else "",
        "sentences": _sentence_items(section.body),
    }


def _render_edit(original: list[Section], updated: list[Section]) -> str:
    result = render_sections(updated)
    reparsed = parse_sections(result)
    assert _content(original) == _content(reparsed), "Transcript content changed"
    assert [s.heading for s in updated if s.heading] == [s.heading for s in reparsed if s.heading]
    return result


def _validate_title(title: str) -> str:
    if not isinstance(title, str) or re.search(r"[\r\n\v\f\x85\u2028\u2029]", title):
        raise ValueError("Tytuł musi być tekstem w jednym wierszu.")
    title = title.strip()
    if not title or title.startswith("#") or len(title) > 200:
        raise ValueError("Podaj tytuł o długości 1–200 znaków, bez znaku # na początku.")
    return title


def rename_chapter(text: str, position: int, title: str) -> str:
    """Replace only the selected H2 line, preserving every body byte."""
    sections = parse_sections(text)
    index = _section_index(sections, position)
    updated = sections.copy()
    updated[index] = Section("## " + _validate_title(title), sections[index].body)
    return _render_edit(sections, updated)


def rename_chapter_list(chapter_list: str | None, old_title: str, title: str) -> tuple[str | None, bool]:
    """Update a unique timestamped title without changing surrounding bytes."""
    if not chapter_list:
        return chapter_list, False
    pattern = re.compile(r"^(?:[0-9]+:)?[0-9]+:[0-9]{2}[ \t]+([^\r\n]*)", re.MULTILINE)
    matches = [match for match in pattern.finditer(chapter_list) if match[1] == old_title]
    if len(matches) != 1:
        return chapter_list, False
    match = matches[0]
    return chapter_list[:match.start(1)] + title + chapter_list[match.end(1):], True


def split_chapter(text: str, position: int, sentence_index: int, title: str) -> str:
    """Insert an H2 before a sentence, without rewriting either half."""
    sections = parse_sections(text)
    index = _section_index(sections, position)
    section = sections[index]
    spans = _sentence_spans(section.body)
    if type(sentence_index) is not int or not 2 <= sentence_index <= len(spans):
        raise ValueError("Nowy rozdział musi zaczynać się od drugiego lub późniejszego zdania.")
    title = _validate_title(title)
    newline = "\r\n" if "\r\n" in section.body else "\n"
    boundary = spans[sentence_index - 2][1]
    updated = sections.copy()
    updated[index:index + 1] = [
        Section(section.heading, section.body[:boundary].rstrip() + newline * 2),
        Section("## " + title, newline * 2 + section.body[boundary:].lstrip()),
    ]
    assert [s.heading for s in updated if s.heading] == (
        [s.heading for s in sections if s.heading][:position] + ["## " + title]
        + [s.heading for s in sections if s.heading][position:]
    )
    return _render_edit(sections, updated)


def merge_chapter(text: str, position: int) -> str:
    """Remove one H2 and join its body to the preceding chapter as a paragraph."""
    sections = parse_sections(text)
    index = _section_index(sections, position)
    if position < 2:
        raise ValueError("Pierwszego rozdziału nie można scalić z poprzednim.")
    previous, current = sections[index - 1:index + 1]
    newline = "\r\n" if "\r\n" in current.body or "\r\n" in previous.body else "\n"
    updated = sections.copy()
    updated[index - 1:index + 1] = [
        Section(previous.heading, previous.body.rstrip() + newline * 2 + current.body.lstrip()),
    ]
    headings = [s.heading for s in sections if s.heading]
    assert [s.heading for s in updated if s.heading] == headings[:position - 1] + headings[position:]
    return _render_edit(sections, updated)


CHAPTER_TYPES = frozenset({"TEMAT", "REKLAMA", "SZUM", "ZRODLA"})


def resolve_chapter_types(text: str, stored) -> list[str]:
    """Never infer alignment when the stored list does not match the H2 count."""
    count = sum(bool(section.heading) for section in parse_sections(text))
    if not isinstance(stored, list) or len(stored) != count:
        return ["TEMAT"] * count
    return [value if isinstance(value, str) and value in CHAPTER_TYPES else "TEMAT" for value in stored]


def edit_chapter_types(text: str, stored, operation: str, position: int, chapter_type=None,
                       new_chapter_type=None) -> tuple[list[str], dict]:
    """Maintain positional types alongside a validated text edit, without mutating stored JSON."""
    types = resolve_chapter_types(text, stored)
    if type(position) is not int or not 1 <= position <= len(types):
        raise ValueError("Nie ma rozdziału o podanym numerze.")
    conflict = {}
    if operation == "split_chapter":
        if new_chapter_type is not None and (
            not isinstance(new_chapter_type, str) or new_chapter_type not in CHAPTER_TYPES
        ):
            raise ValueError("Typ rozdziału musi być jednym z: TEMAT, REKLAMA, SZUM, ZRODLA.")
        types.insert(position, new_chapter_type if new_chapter_type is not None else types[position - 1])
    elif operation == "merge_chapter":
        if position < 2:
            raise ValueError("Pierwszego rozdziału nie można scalić z poprzednim.")
        kept, dropped = types[position - 2:position]
        if kept != dropped:
            conflict = {"kept": kept, "dropped": dropped}
        del types[position - 1]
    elif operation == "chapter_type":
        if not isinstance(chapter_type, str) or chapter_type not in CHAPTER_TYPES:
            raise ValueError("Typ rozdziału musi być jednym z: TEMAT, REKLAMA, SZUM, ZRODLA.")
        types[position - 1] = chapter_type
    elif operation not in ("move_boundary", "rename_chapter"):
        raise ValueError("Nieznana operacja na rozdziałach.")
    return types, conflict


def resolve_chapter_notes(text: str, stored) -> list[str]:
    count = sum(bool(section.heading) for section in parse_sections(text))
    if not isinstance(stored, list) or len(stored) != count:
        return [""] * count
    return [value if isinstance(value, str) else "" for value in stored]


def edit_chapter_notes(text: str, stored, operation: str, position: int, note=None) -> list[str]:
    notes = resolve_chapter_notes(text, stored)
    if type(position) is not int or not 1 <= position <= len(notes):
        raise ValueError("Nie ma rozdziału o podanym numerze.")
    if operation == "split_chapter":
        notes.insert(position, "")
    elif operation == "merge_chapter":
        if position < 2:
            raise ValueError("Pierwszego rozdziału nie można scalić z poprzednim.")
        merged = "\n\n".join(value for value in notes[position - 2:position] if value.strip())
        if len(merged) > 2000:
            raise ValueError("Połączona notatka przekracza 2000 znaków. Skróć notatki przed scaleniem.")
        notes[position - 2:position] = [merged]
    elif operation == "chapter_note":
        if not isinstance(note, str) or len(note) > 2000:
            raise ValueError("Notatka musi być tekstem o długości do 2000 znaków.")
        notes[position - 1] = note
    return notes
