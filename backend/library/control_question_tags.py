"""Tag catalog and header matching rules for control questions."""

# Mapping: tag → substrings to match in ## / # section headers (case-insensitive)
TAG_TO_HEADERS: dict[str, list[str]] = {
    "wojsko": [
        "jaką ma armię",
        "w razie ataku może oddać",
        "agresywne czy pasywne",
        "prowadzi konflikty",
    ],
    "gospodarka": [
        "stan finansów",
        "model ekonomiczny",
        "gospodarka internetowa",
    ],
    "geopolityka": [
        "poziom ważności",
        "rolę pełni w systemie",
        "strefy buforowe",
        "dystrybucja prestiżu",
        "powiązane jest państwo",
        "aspiracje",
        "cele strategiczne",
        "jakie nianie dominują",
    ],
    "ideologia": [
        "jaka panuje ideologia",
        "aspiracje",
        "cele strategiczne",
    ],
    "religia": [
        "rola religii",
    ],
    "demografia": [
        "demografia",
    ],
    "etniczne": [
        "podziały etniczne",
    ],
    "soft-power-religijny": [
        "podmiotem lub obiektem religijnego",
    ],
    "ustroj": [
        "faktyczny ustrój polityczny",
        "bliski rewolucji",
        "politykę da się ukryć",
        "status państwa",
        "rząd centralny kontroluje",
        "bloku politycznego",
        "bloku mentalnych",
        "regionalnym hegemonem",
    ],
    "sluzby-specjalne": [
        "służby specjalne kontrolują",
    ],
    "technologia": [
        "czyjej technologii używa",
    ],
    "internet": [
        "internet i gospodarka internetowa",
    ],
    "finanse-publiczne": [
        "stan finansów",
    ],
    "sojusze": [
        "bloku politycznego",
        "bloku mentalnych",
        "rolę pełni w systemie",
        "jakie ma sojusze",
    ],
}
