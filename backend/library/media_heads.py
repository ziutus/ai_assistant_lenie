"""The generic word before a name belongs to the highlighted mention: 'Gazecie "The Telegraph"'.

Only the entity row's surface variants are extended (the reader and /ner highlight the longest one,
so nothing is counted twice). The registry name and its aliases stay without the generic word. The
word must stand right before the name, with nothing but an opening quote in between:
"w telewizji, CNN podała" is not such a mention.
"""

import re

_HEADS = (
    "gazeta gazety gazecie gazetę gazetą gazeto gazet "
    "telewizja telewizji telewizję telewizją "
    "stacja stacji stację stacją "
    "portal portalu portalowi portalem "
    "serwis serwisu serwisowi serwisem serwisie "
    "dziennik dziennika dziennikowi dziennikiem dzienniku "
    "tygodnik tygodnika tygodnikowi tygodnikiem tygodniku "
    "miesięcznik miesięcznika miesięcznikowi miesięcznikiem miesięczniku "
    "magazyn magazynu magazynowi magazynem magazynie "
    "agencja agencji agencję agencją "
    "radio radia radiu radiem "
    "rozgłośnia rozgłośni rozgłośnię rozgłośnią "
    "redakcja redakcji redakcję redakcją "
    "kanał kanału kanałowi kanałem kanale"
).split()
_HEAD = "(?i:" + "|".join(sorted(_HEADS, key=len, reverse=True)) + ")"
_QUOTES = {'"': '"', "„": "”\"“", "“": "”\"", "«": "»", "'": "'"}
_OPENING = "[" + re.escape("".join(_QUOTES)) + "]?"


def add_media_head_variants(groups: dict[tuple[str, str], dict], text: str) -> None:
    """Add "<generic word> <name>" surfaces found in ``text`` to the orgName groups."""
    for (entity_type, name), group in groups.items():
        if entity_type != "orgName":
            continue
        forms = [form for form in dict.fromkeys([name, *group.get("variants", [])]) if form[:1].isupper()]
        if not forms:
            continue
        names = "|".join(re.escape(form) for form in sorted(forms, key=len, reverse=True))
        pattern = re.compile(
            rf"(?<!\w){_HEAD}[ \u00a0]+(?P<open>{_OPENING})(?:{names})(?!\w)"
        )
        surfaces = []
        for match in pattern.finditer(text):
            end = match.end()
            closing = _QUOTES.get(match["open"], "")
            if closing and end < len(text) and text[end] in closing:
                end += 1
            surfaces.append(text[match.start():end])
        if surfaces:
            group["variants"] = list(dict.fromkeys([*group.get("variants", []), *surfaces]))
