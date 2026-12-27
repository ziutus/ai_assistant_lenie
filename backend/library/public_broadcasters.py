"""“norweska telewizja publiczna” as a mention of the broadcaster the chapter names (doc #11355).

Document-local, never a registry alias: in a Polish text a bare "telewizja publiczna" is usually TVP.
A country adjective is required, and an organization named right after the phrase ("norweska telewizja
publiczna NRK") binds it: in the same section first, else anywhere in the document when exactly one
organization is bound to that country (a lead introduces the station, later headings drop the name). The combined wording becomes
a row variant (one mention with the name); the phrase standing alone becomes a quoted scoped mention.
"""

import re

from library.country_adjectives import country_from_adjective
from library.org_bare_heads import _snippet
from library.transcript_chapter_boundaries import parse_sections

SOURCE = "public_broadcaster"
_TV = r"telewizj(?:a|i|ę|ą|o)"
_PUBLIC = r"publiczn(?:a|ej|ą|o)"
_PHRASE = re.compile(rf"(?<![\w-])([^\W\d_]+)\s+(?:{_TV}\s+{_PUBLIC}|{_PUBLIC}\s+{_TV})(?![\w-])", re.IGNORECASE)


def _named_after(body, end, rows):
    """(row, end of the name) for an organization written right after the phrase."""
    gap = re.compile(r"[ \t\r\n]+[*_„\"]*").match(body, end)
    if not gap:
        return None
    found = None
    for row in rows:
        for name in [row.entity_text, *(row.variants or [])]:
            match = re.compile(re.escape(name) + r"(?![\w-])").match(body, gap.end())
            if match and name[:1].isupper() and (found is None or match.end() > found[1]):
                found = row, match.end()
    return found


def find_mentions(rows, text):
    """(row index → combined forms, row index → standalone mentions) for the whole text."""
    organizations = [row for row in rows if row.entity_type == "orgName"]
    combined, scoped = {}, {}
    in_document, sections = {}, []
    for section in parse_sections(text):
        body = section.body
        bound, alone = {}, []
        sections.append((body, bound, alone))
        for match in _PHRASE.finditer(body):
            country = country_from_adjective(match[1])
            if not country:
                continue
            named = _named_after(body, match.end(), organizations)
            if named:
                row, end = named
                index = rows.index(row)
                bound.setdefault(country, set()).add(index)
                in_document.setdefault(country, set()).add(index)
                form = " ".join(body[match.start():end].split())
                if form not in combined.setdefault(index, []):
                    combined[index].append(form)
            # A capitalized word right after names another, unrecognised station.
            elif not re.match(r"[ \t\r\n]+[A-ZĄĆĘŁŃÓŚŹŻ]", body[match.end():]):
                alone.append((country, match))
    for body, bound, alone in sections:
        for country, match in alone:
            indexes = bound.get(country) or in_document.get(country, set())
            if len(indexes) == 1:
                scoped.setdefault(next(iter(indexes)), []).append({
                    "form": " ".join(match[0].split()), "quote": _snippet(body, *match.span(), 30), "source": SOURCE,
                })
    return combined, scoped


def apply_public_broadcasters(rows, text):
    """Attach the mentions to the NER rows, replacing the ones of the previous run."""
    combined, scoped = find_mentions(rows, text)
    for index, row in enumerate(rows):
        if row.entity_type != "orgName":
            continue
        kept = [m for m in (row.scoped_mentions or []) if m.get("source") != SOURCE]
        updated = kept + scoped.get(index, []) or None
        if updated != row.scoped_mentions:
            row.scoped_mentions = updated
        added = [form for form in combined.get(index, []) if form not in (row.variants or [])]
        if added and row.source != "manual":
            row.variants = [*(row.variants or []), *added]
