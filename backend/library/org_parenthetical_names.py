"""Fold explicit names in parentheses into one organization within a document."""

import re
from collections import defaultdict

from unidecode import unidecode

from library.org_descriptors import identity_variants
from library.organization_registry import ambiguous_alias_candidates_for_forms, resolve_alias

# Closed translations used when a parenthesis has no explicit language marker.
# Every content word must match, so e.g. a department named after a parent does not fold into it.
_TRANSLATION_TERMS = {
    "centrum": (r"centr(?:um|a|u|em|ach)", r"cent(?:re|er)s?"),
    "agencja": (r"agencj[aei]", r"agenc(?:y|ies)"),
    "instytut": (r"instytut(?:u|em|owie|y)?", r"institutes?"),
    "obrona": (r"obron[ayei]", r"defen[cs]es?"),
    "informacja": (r"informacyjn[a-z]+", r"information"),
    "psychologia": (r"psychologiczn[a-z]+", r"psychological"),
}
_LINK_WORDS = {"a", "an", "and", "for", "i", "of", "oraz", "the", "w", "z"}
_LANGUAGE_MARKER = r"(?:ang\.|pol\.|engl\.|po angielsku:|po polsku:)"


def _words(name):
    return re.findall(r"[^\W\d_]+", name)


def _initials(words):
    return "".join(word[0].upper() for word in words if word.casefold() not in _LINK_WORDS)


def _translation_signature(words, language):
    signature = []
    for word in words:
        word = unidecode(word).casefold()
        if word in _LINK_WORDS:
            continue
        term = next((term for term, patterns in _TRANSLATION_TERMS.items()
                     if re.fullmatch(patterns[language], word)), None)
        if term is None:
            return []
        signature.append(term)
    return sorted(signature) if len(signature) >= 2 else []


def _is_pair(left, right, marker):
    outer, inner = _words(left), _words(right)
    if len(outer) >= 2 and right.isupper() and _initials(outer) == right:
        return True
    if len(inner) >= 2 and left.isupper() and _initials(inner) == left:
        return True
    if min(len(outer), len(inner)) < 2:
        return False
    if marker:
        return True
    for language in (0, 1):
        signature = _translation_signature(outer, language)
        if signature and signature == _translation_signature(inner, 1 - language):
            return True
    return False


def merge_parenthetical_names(session, groups, text):
    """Use literal paired mentions before registry resolution, keeping names document-only."""
    forms = defaultdict(set)
    for name, group in groups.items():
        for form in {name, *identity_variants(group)}:
            if len(form) >= 2:
                forms[form.casefold()].add(name)
    if len(forms) < 2:
        return
    names = "|".join(re.escape(form) for form in sorted(forms, key=lambda form: (-len(form), form)))
    pattern = rf"(?<!\w)(?P<left>{names})[ \t]*\([ \t]*(?:(?P<marker>{_LANGUAGE_MARKER})[ \t]*)?(?P<right>[^()\n]{{2,100}})\)"
    pairs = defaultdict(list)
    for match in re.finditer(pattern, text, re.IGNORECASE):
        left, right = match["left"], match["right"].strip()
        outer, inner = forms.get(left.casefold(), set()), forms.get(right.casefold(), set())
        if len(outer) == len(inner) == 1 and outer != inner and _is_pair(left, right, match["marker"]):
            first, second = next(iter(outer)), next(iter(inner))
            if (second, first) in pairs:
                first, second = second, first
            pairs[first, second].append(match.span())
    neighbors = defaultdict(set)
    for first, second in pairs:
        neighbors[first].add(second)
        neighbors[second].add(first)
    for (first, second), spans in pairs.items():
        if len(neighbors[first]) != 1 or len(neighbors[second]) != 1:
            continue
        first_forms = [first, *identity_variants(groups[first])]
        second_forms = [second, *identity_variants(groups[second])]
        if any(ambiguous_alias_candidates_for_forms(session, forms_)[1] for forms_ in (first_forms, second_forms)):
            continue
        matches = [
            {organization.id for form in forms_ if (organization := resolve_alias(session, form)) is not None}
            for forms_ in (first_forms, second_forms)
        ]
        if len(matches[0] | matches[1]) > 1:
            continue
        anchor, alternate = (second, first) if matches[1] and not matches[0] else (first, second)
        target, source = groups[anchor], groups.pop(alternate)
        alternate_forms = [alternate, *source.get("variants", [])]
        paired_count = min(len(spans), target["count"], source["count"])
        # If either name also appears unpaired, its occurrences still count.
        target["count"] += source["count"] - paired_count
        target["variants"] = list(dict.fromkeys([*target.get("variants", []), *alternate_forms]))
        target["descriptor_variants"] = list(dict.fromkeys([*target.get("descriptor_variants", []), *alternate_forms]))
        if evidence := source.get("prompt_evidence"):
            target.setdefault("prompt_evidence", []).extend(evidence)
