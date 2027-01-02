"""Does a natural-language query carry anything the LLM parser could turn into a filter or a command?

The parser takes several seconds and, for a plain topic, returns the question unchanged. The cue list
is deliberately generous: a false positive costs only time, a false negative loses a filter.
"""

import re

from library.search.temporal import HISTORICAL_ANCHORS

_CUES = [
    # dates and periods
    r"\b(1\d|20)\d\d\b", r"\b\d{1,2}[./-]\d{1,2}\b", r"\b(wczoraj|dzis|dzisiaj|przedwczoraj)\b",
    r"\b(ostatni|zeszl|ubiegl|poprzedni|minion|biezac)\w*", r"\b(tydzien|tygodni\w*|miesiac\w*|miesiec\w*)\b",
    r"\b(rok|roku|lat|lata|latach|wiek|wieku|okres\w*|dekad\w*|er[ay])\b",
    r"\b(styczni|lutym|lutego|marc[au]|kwietni|maju|maja|czerwc|lipc|sierpni|wrzesni|pazdziernik|listopad|grudni)\w*",
    r"\b(prl|zsrr|sredniowiecz\w*)\b", r"\b(wojn\w* swiatow|zimn\w* wojn|powstani\w* (warszawsk|styczniow|listopadow))\w*",
    # who and where from
    r"\b(autor\w*|napisal\w*|pisal\w*|pisze|kanal\w*|portal\w*|serwis\w*|wydawc\w*|zrodl\w*|newsletter\w*|stron\w*)\b",
    r"\b(onet\w*|interi\w*|money|bankier\w*|wyborcz\w*|tvn\w*|niebezpiecznik\w*|sekurak\w*|unknow\w*)\b",
    r"\b\w+\.(pl|com|news|org|net|io|eu)\b", r"\bod (znajom|koleg|przyjaci)\w*",
    # kind, language, collection
    r"\b(artykul\w*|notatk\w*|film\w*|nagrani\w*|youtube|link\w*|ksiazk\w*|przepis\w*|mail\w*|email\w*|post\w*|"
    r"transkrypcj\w*|obsidian\w*|wiadomosc\w*)\b",
    r"\b(po (polsku|angielsku|niemiecku|rosyjsku|ukrainsku)|angielsk\w*|jezyk\w*|kolekcj\w*|tag\w*|projektu)\b",
    r"\b(etnicz\w*|narodowosc\w*|embedding\w*)\b",
    # commands and ordering
    r"\b(znajdz|pokaz|wyszukaj|szukam|wypisz|lista)\b",
    r"\b(najnowsz\w*|najstarsz\w*|sortuj\w*|chronolog\w*|dodan\w*|dodal\w*|opublikowa\w*|zapisa\w*)\b",
]
_CUE = re.compile("|".join(f"(?:{cue})" for cue in _CUES))
# "od Jacka", "u Wojczala": a person or channel named as the source.
_SOURCE_NAME = re.compile(r"\b([Oo]d|[Uu]) [A-ZĄĆĘŁŃÓŚŹŻ]")
_FOLD = str.maketrans("ąćęłńóśźż", "acelnoszz")


def needs_interpretation(query: str) -> bool:
    if _SOURCE_NAME.search(query):
        return True
    folded = query.casefold().translate(_FOLD)
    return bool(_CUE.search(folded)) or any(anchor in folded for anchor in HISTORICAL_ANCHORS)
