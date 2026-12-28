import json
from pathlib import Path

import pytest

from library.search.interpretation_need import needs_interpretation


@pytest.mark.parametrize("query", [
    "problemy politykow z deep fake",
    "dlaczego Chińczycy chcą grać na czas",
    "Jasionka",
    "jak bardzo Polska i Włochy zależą od katarskiego gazu",
])
def test_plain_topic_skips_the_model(query):
    assert not needs_interpretation(query)


@pytest.mark.parametrize("query", [
    "inflacja w 2022 roku",
    "artykuły o Ukrainie z ostatniego miesiąca",
    "co pisał Wojczal o Chinach",
    "niewolnictwo po II wojnie światowej",
    "filmy o AI",
    "teksty od Jacka o gazie",
    "bezpieczeństwo z sekuraka",
    "znajdź coś o DSA",
    "najnowsze o Iranie",
    "po angielsku o kryzysie",
])
def test_filter_cue_calls_the_model(query):
    assert needs_interpretation(query)


def test_most_descriptive_control_queries_skip_the_model():
    fixture = Path(__file__).parents[1] / "fixtures" / "search_quality_queries.json"
    data = json.loads(fixture.read_text(encoding="utf-8"))
    queries = [row["query"] for row in (data if isinstance(data, list) else data["queries"])]

    assert sum(needs_interpretation(query) for query in queries) <= len(queries) // 4
