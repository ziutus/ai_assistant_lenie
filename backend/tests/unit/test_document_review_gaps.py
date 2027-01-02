import importlib.util
from pathlib import Path

import pytest


SCRIPT_PATH = Path(__file__).resolve().parents[3] / ".agents/skills/lenie-document-review/document_gaps.py"
SPEC = importlib.util.spec_from_file_location("document_gaps", SCRIPT_PATH)
document_gaps = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(document_gaps)


@pytest.mark.parametrize(
    ("target", "expected"),
    [
        ("11443", (11443, None)),
        ("http://192.168.200.7:3000/ner/11443", (11443, None)),
        ("/ner/11443/0", (11443, 0)),
        ("/read/11443", (11443, None)),
    ],
)
def test_parse_target(target, expected):
    assert document_gaps.parse_target(target) == expected


@pytest.mark.parametrize("target", ["/read/11443/2", "/ner/abc", "x"])
def test_parse_target_rejects(target):
    with pytest.raises(ValueError):
        document_gaps.parse_target(target)


RESPONSES = {
    "/website_get?id=5": {"title": "T", "byline": None, "is_private": False},
    "/website_entities?id=5": {
        "entities": {
            "persName": [
                {"id": 1, "text": "Anna Nowak", "person_id": 7, "person_description": "opis"},
                {"id": 2, "text": "Kowalski"},
            ],
            "orgName": [
                {
                    "id": 3,
                    "text": "NATO",
                    "organization_id": 9,
                    "organization_description": "d",
                    "organization_type": "international_org",
                },
                {
                    "id": 4,
                    "text": "Zachód",
                    "organization_id": 10,
                    "organization_description": "d",
                    "organization_type": "state_bloc",
                },
                {"id": 5, "text": "Polska", "is_country": True},
            ],
            "placeName": [
                {"id": 6, "text": "Polska", "is_country": True},
                {"id": 7, "text": "Lipsk", "lat": 51.3},
                {"id": 8, "text": "Kijoew", "verified": False},
            ],
            "productName": [{"id": 9, "text": "Patriot PAC-3"}],
        }
    },
    "/document/5/offices": {"items": [{"id": 1, "status": "confirmed", "person_id": 7}, {"id": 2, "status": "proposed"}]},
    "/document/5/events": {"events": [{"id": 1, "world_events": [{"id": 3}]}, {"id": 2, "world_events": []}]},
    "/organizations/9/countries": {"countries": []},
    "/entity_product?name=Patriot%20PAC-3": {"description": None},
}


def test_collect_lists_only_gaps():
    report = document_gaps.collect(5, None, RESPONSES.__getitem__)

    assert [row["id"] for row in report["persons"]] == [2]
    assert [(row["id"], row["problems"]) for row in report["organizations"]] == [(3, ["brak państwa"])]
    assert [row["id"] for row in report["places"]] == [8]
    assert [row["id"] for row in report["offices"]] == [2]
    assert [row["id"] for row in report["products"]] == [9]
    assert [row["id"] for row in report["timeline"]] == [2]
    assert report["errors"] == []


def test_failed_read_is_reported_not_hidden():
    def get(path):
        if path.startswith("/organizations/") or path.endswith("/offices"):
            raise RuntimeError(f"HTTP 500 dla GET {path}")
        return RESPONSES[path]

    report = document_gaps.collect(5, None, get)

    assert len(report["errors"]) == 2
    assert report["organizations"][0]["problems"] == ["państwo: nie sprawdzono"]
    assert "lista braków jest niepełna" in document_gaps.render(report)


def test_similar_organizations():
    rows = [
        {"text": "Centrum Studiów Geopolityki i Bezpieczeństwa"},
        {"text": "Centrum Studiów Geopolitycznych i Bezpieczeństwa w Wilnie"},
        {"text": "Uniwersytetu Wileńskiego"},
    ]
    assert document_gaps.similar_organizations(rows) == [[rows[0]["text"], rows[1]["text"]]]


@pytest.mark.parametrize(("document", "expected"), [
    ({"document_type": "webpage", "is_private": False}, ["brak analizy działań PR (/lenie-pr-analysis 5)"]),
    ({"document_type": "webpage", "is_private": True}, []),
    ({"document_type": "email", "is_private": False}, []),
])
def test_missing_text_analyses_are_listed_for_public_documents(document, expected):
    responses = {
        "/document/5/persuasion_analysis": {"input": {"characters": 900}, "latest_analysis": {"id": 1}},
        "/document/5/pr_analysis": {"input": {"characters": 900}, "latest_analysis": None},
    }

    assert document_gaps.analysis_gaps(5, document, responses.__getitem__, []) == expected
