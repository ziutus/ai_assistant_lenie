import datetime as dt
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from library.article_metadata import extract_article_publication_date
from library.html_metadata_fill import fill_metadata_from_html, plan_metadata_from_html

URL = "https://wiadomosci.wp.pl/artykul"
HTML = """<html><head>
<meta property="article:published_time" content="2026-12-24T18:42:36.000Z">
<script>var x = {"cauthor":"oprac. Adrianna Rymaszewska"};</script>
</head><body></body></html>"""


def _doc(**values):
    return SimpleNamespace(**{"id": 1, "url": URL, "byline": None, "published_on": None,
                              "published_on_method": None, "text_raw": HTML, **values})


def test_plans_author_and_date():
    assert plan_metadata_from_html(_doc()) == {
        "authors": ["Adrianna Rymaszewska"], "published_on": dt.date(2026, 12, 24),
    }


def test_never_replaces_stored_values():
    assert plan_metadata_from_html(_doc(byline="Jan Kowalski", published_on=dt.date(2020, 1, 1))) == {}


def test_ignores_publisher_authors_and_bare_time_elements():
    html = """<html><head><meta name="author" content="Grupa Wirtualna Polska">
    <script type="application/ld+json">{"@type": "NewsArticle",
    "author": {"@type": "Organization", "name": "Dziennik Zachodni"}}</script>
    </head><body><time datetime="2020-05-05">x</time></body></html>"""
    assert plan_metadata_from_html(_doc(url="https://example.com/a", text_raw=html)) == {}


def test_newsroom_byline_is_not_a_person():
    html = '<html><script>{"cauthor":"Redakcja money.pl"}</script></html>'
    assert plan_metadata_from_html(_doc(text_raw=html)) == {}


@pytest.mark.parametrize("name", [
    "Zobacz wszystkie artykuły", "Amazon Staff", "Dziennikarze Onet Wiadomości", "Zespół CERT Orange Polska",
])
def test_labels_and_teams_are_not_persons(name):
    html = f'<html><script type="application/ld+json">{{"@type": "NewsArticle", "author": "{name}"}}</script></html>'
    assert plan_metadata_from_html(_doc(url="https://example.com/a", text_raw=html)) == {}


def test_date_is_taken_in_polish_time():
    html = '<meta property="article:published_time" content="2026-12-24T23:30:00Z"></meta>'
    assert extract_article_publication_date(html, URL) == "2026-12-25"


def test_plain_text_is_not_parsed():
    assert plan_metadata_from_html(_doc(text_raw="sam tekst artykułu")) == {}


def test_fill_writes_with_html_method():
    doc = _doc()
    with patch("library.html_metadata_fill.set_document_authors") as set_authors:
        fill_metadata_from_html(MagicMock(), doc)
    set_authors.assert_called_once()
    assert set_authors.call_args.kwargs == {"method": "html"}
    assert (doc.published_on, doc.published_on_method) == (dt.date(2026, 12, 24), "html")


def test_fill_never_raises():
    with patch("library.html_metadata_fill.set_document_authors", side_effect=RuntimeError):
        assert fill_metadata_from_html(MagicMock(), _doc()) == {}
