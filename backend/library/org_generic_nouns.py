"""Bare common nouns that name no single organization (``trybunał``, not ``Trybunał Konstytucyjny``).

A speaker or an author says "trybunał" for the Constitutional Tribunal, the ICC, the ICJ, an arbitration
court or the Senate sitting as an impeachment court, so the bare word must never become a global registry
organization or alias (doc #11351: it became organization 1896 with no type and no country, and the
cited-source rule turned it into an alias of the International Criminal Court).  Such a mention keeps its
entity row but stays unresolved; a reviewer, or a chapter-scoped rule, picks the meaning.

Closed list: extend it only with a word that was measured to be ambiguous between organizations.
"""

from __future__ import annotations

GENERIC_ORG_NOUNS: dict[str, tuple[str, ...]] = {
    "trybunał": (
        "trybunał", "trybunału", "trybunałowi", "trybunałem", "trybunale", "trybunały",
        "trybunałów", "trybunałom", "trybunałami", "trybunałach",
    ),
}
_FORMS = frozenset(form for forms in GENERIC_ORG_NOUNS.values() for form in forms)


def is_generic_bare(name: str | None) -> bool:
    """True for one of the closed bare forms, in any letter case; a longer proper name is never bare."""
    return bool(name) and name.strip().casefold() in _FORMS


def is_generic_group(name: str, variants=()) -> bool:
    """True when the group name and every surface variant are bare forms of generic nouns."""
    return is_generic_bare(name) and all(is_generic_bare(variant) for variant in variants)
