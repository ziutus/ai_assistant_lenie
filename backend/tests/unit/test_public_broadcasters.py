from types import SimpleNamespace

from library.entity_service import filter_entities_to_text
from library.public_broadcasters import apply_public_broadcasters

TEXT = (
    "Jak podaje norweska telewizja publiczna NRK, policja usunęła zapisy.\n\n"
    "W marcowej rozmowie z norweską telewizją publiczną przyznała, że żałuje."
)


def _row(name="NRK", **extra):
    return SimpleNamespace(entity_type="orgName", entity_text=name, variants=[], scoped_mentions=None,
                           source="ner", **extra)


def test_phrase_is_a_mention_of_the_named_broadcaster():
    row = _row()
    apply_public_broadcasters([row], TEXT)
    apply_public_broadcasters([row], TEXT)  # a refresh does not duplicate anything

    assert row.variants == ["norweska telewizja publiczna NRK"]
    assert [m["form"] for m in row.scoped_mentions] == ["norweską telewizją publiczną"]
    item = {"text": "NRK", "variants": row.variants, "scoped_mentions": row.scoped_mentions, "count": 2}
    [kept] = filter_entities_to_text({"orgName": [item]}, TEXT)["orgName"]
    assert kept["count"] == 2
    assert kept["chapter_variants"] == ["norweska telewizja publiczna NRK", "norweską telewizją publiczną"]


def test_phrase_without_a_binding_name_is_ignored():
    row = _row()
    apply_public_broadcasters([row], "NRK podała. Rozmawiała z norweską telewizją publiczną.")
    apply_public_broadcasters([row], "Szwedzka telewizja publiczna SVT. Telewizja publiczna NRK.")

    assert row.variants == []
    assert row.scoped_mentions is None


def test_other_country_and_other_station_are_not_attached():
    row = _row()
    apply_public_broadcasters([row], TEXT + " Duńska telewizja publiczna milczy, a norweska telewizja publiczna TVX też.")

    assert [m["form"] for m in row.scoped_mentions] == ["norweską telewizją publiczną"]


def test_a_later_section_uses_the_only_broadcaster_the_document_names():
    lead = "Norweska telewizja publiczna NRK podała.\n\n## Kontakty\n\nW rozmowie z norweską telewizją publiczną."
    row = _row()
    apply_public_broadcasters([row], lead)
    assert [m["form"] for m in row.scoped_mentions] == ["norweską telewizją publiczną"]

    rows = [_row(), _row("TVX")]  # two stations of one country: nothing to choose from
    apply_public_broadcasters(rows, "Norweska telewizja publiczna TVX. " + lead)
    assert [r.scoped_mentions for r in rows] == [None, None]
