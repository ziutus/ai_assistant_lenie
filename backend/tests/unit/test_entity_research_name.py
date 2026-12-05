"""Name proposed from a pasted Google overview about Mariam Baszkirowa."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest

from library.entity_research import draft_person_name

SOURCE = "Hasło odnosi się przede wszystkim do Mariam Aleksandrowny Baszkirowej – rzeczniczki prasowej gubernatora."


@pytest.mark.parametrize("mention,answer,expected", [
    ("Baszkirowa", "Mariam Baszkirowa", "Mariam Baszkirowa"),
    ("Baszkirowej", "Mariam Baszkirowa", "Mariam Baszkirowa"),
    ("Baszkirowa", "Aleksiej Biesprozwannych", None),
    ("Baszkirowa", "BRAK", None),
])
def test_proposed_name_must_fit_the_mention(mention, answer, expected):
    with patch("library.ai.ai_ask", return_value=SimpleNamespace(response_text=answer)),             patch("library.article_tagging._tagging_model", return_value="model"):
        assert draft_person_name(mention, SOURCE) == expected
