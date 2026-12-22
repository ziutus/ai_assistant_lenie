import importlib.util
import json
from pathlib import Path
from urllib.error import HTTPError

import pytest


SCRIPT_PATH = Path(__file__).resolve().parents[3] / ".agents/skills/lenie-person-review/chapter_persons.py"
SPEC = importlib.util.spec_from_file_location("chapter_persons", SCRIPT_PATH)
chapter_persons = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(chapter_persons)

ALEKS = {"id": 11, "text": "aleks prettiy", "count": 4, "chapter_variants": ["Aleksa Prettiego", "Prettiego"]}
ZOJA = {"id": 12, "text": "Zoja Żak", "count": 4, "person_id": 25, "canonical_name": "Zoja Żak"}
OLA = {"id": 13, "text": "Ola Wiśniewska", "count": 1}
PAYLOAD = {
    "status": "success",
    "doc_id": 11342,
    "has_entities": True,
    "sections": [
        {"position": 0, "type": "TEMAT", "entities": {"persName": [{"id": 10, "text": "Jacek", "count": 10}]}},
        {"position": 9, "type": "TEMAT", "entities": {"persName": [OLA, ZOJA, ALEKS]}},
        {"position": 10, "type": "TEMAT", "entities": {"orgName": []}},
    ],
}


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("11342", (11342, None)),
        ("http://192.168.200.7:3000/ner/11342/9", (11342, 9)),
        ("/ner/11342", (11342, None)),
        ("/ner/11342/0?view=entities#persons", (11342, 0)),
    ],
)
def test_parse_target(target, expected):
    assert chapter_persons.parse_target(target) == expected


def test_parse_invalid_target():
    with pytest.raises(ValueError):
        chapter_persons.parse_target("/ner/11342/nine")


def test_select_persons_from_requested_section_in_count_and_casefold_order():
    assert chapter_persons.select_persons(PAYLOAD, 9) == ("TEMAT", [ALEKS, ZOJA, OLA])
    assert PAYLOAD["sections"][1]["entities"]["persName"] == [OLA, ZOJA, ALEKS]


def test_select_persons_reports_available_positions():
    with pytest.raises(ValueError, match="Dostępne numery rozdziałów: 0, 9, 10"):
        chapter_persons.select_persons(PAYLOAD, 5)


def test_select_persons_without_pers_name():
    assert chapter_persons.select_persons(PAYLOAD, 10) == ("TEMAT", [])


def test_select_persons_without_stored_entities():
    with pytest.raises(ValueError, match="Dokument nie ma zapisanych encji"):
        chapter_persons.select_persons(dict(PAYLOAD, has_entities=False), 9)


def test_render_table_preserves_diacritics_and_marks_missing_fields():
    lines = chapter_persons.render_table(11342, 9, "TEMAT", [ALEKS, ZOJA]).splitlines()
    assert lines[0] == "Dokument 11342, rozdział 9 (TEMAT): 2 osób"
    assert lines[1] == "id | text | count | chapter_variants | person_id | canonical_name | confidence"
    assert lines[2] == "11 | aleks prettiy | 4 | Aleksa Prettiego, Prettiego | - | - | -"
    assert lines[3] == "12 | Zoja Żak | 4 | - | 25 | Zoja Żak | -"
    assert "wzmianki w tym rozdziale" in lines[4]


def test_main_prints_json_for_explicit_chapter(monkeypatch, capsys):
    monkeypatch.setenv("LENIE_API_KEY", "fake-test-key")
    monkeypatch.setenv("LENIE_BASE_URL", "https://lenie.example")

    def fake_fetch(base_url, doc_id, chapter, api_key):
        assert (base_url, doc_id, chapter, api_key) == ("https://lenie.example", 11342, 9, "fake-test-key")
        return PAYLOAD

    monkeypatch.setattr(chapter_persons, "fetch_chapter_entities", fake_fetch)

    assert chapter_persons.main(["/ner/11342/0", "9", "--json"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert "Zoja Żak" in captured.out
    assert json.loads(captured.out) == {
        "doc_id": 11342,
        "chapter": 9,
        "type": "TEMAT",
        "persons": [ALEKS, ZOJA, OLA],
    }


def test_fetch_unknown_chapter_reads_positions_without_network(monkeypatch):
    metadata = {
        "status": "success",
        "sections": [{"position": 0}, {"position": 9}],
    }
    urls = []

    def fake_get_json(url, api_key):
        urls.append(url)
        if url.endswith("/chapter_entities?position=5"):
            raise HTTPError(url, 400, "Nie ma rozdziału o podanym numerze.", {}, None)
        return metadata

    monkeypatch.setattr(chapter_persons, "_get_json", fake_get_json)
    payload = chapter_persons.fetch_chapter_entities("https://lenie.example", 11342, 5, "fake-test-key")

    assert urls == [
        "https://lenie.example/document/11342/chapter_entities?position=5",
        "https://lenie.example/document/11342/chapter_sections",
    ]
    with pytest.raises(ValueError, match="Dostępne numery rozdziałów: 0, 9"):
        chapter_persons.select_persons(payload, 5)
