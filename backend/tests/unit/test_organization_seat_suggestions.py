"""Headquarters evidence available after the first NER analysis."""

import pytest

pytest.importorskip("sqlalchemy")

from library.organization_seat_suggestions import seat_evidence  # noqa: E402


@pytest.mark.parametrize(("text", "org", "country"), [
    ("dyrektor generalny szwedzkiej Agencji Obrony Psychologicznej", "Agencji Obrony Psychologicznej", "Szwecja"),
    ("Wielka Brytania właśnie tworzy swoje Centrum Obrony Informacyjnej", "Centrum Obrony Informacyjnej", "Wielka Brytania"),
    ("Instytut ma siedzibę w Polsce", "Instytut", "Polska"),
    ("Szwecja stała się celem dla Al-Kaidy", "Al-Kaidy", None),
    ("Agencja Obrony Psychologicznej działa w Szwecji", "Agencja Obrony Psychologicznej", None),
    ("szwedzkiej i norweskiej Agencji Obrony Psychologicznej", "Agencji Obrony Psychologicznej", None),
])
def test_suggests_only_with_local_evidence(text, org, country):
    matches = list(seat_evidence(text, [org]))
    if country is None:
        assert matches == []
    else:
        assert len(matches) == 1
        assert matches[0][0] == country
        assert matches[0][1] in text and org in matches[0][1]
