"""POST /website_save must store the transcript chapter list (it used to drop it silently)."""

from unittest.mock import MagicMock, patch

import pytest

from library.document_service import DocumentService

OLD = "41:33 AfD idzie po władzę w Saksonii-A"
NEW = "41:33 AfD idzie po władzę w Saksonii-Anhalt"


def _save(document_type, chapter_list):
    doc = MagicMock(document_type=document_type, chapter_list=OLD, text="", text_md=None)
    with patch("library.document_service.Document.get_by_id", return_value=doc):
        DocumentService(MagicMock()).save_document(url="u", link_id=1, chapter_list=chapter_list)
    return doc.chapter_list


@pytest.mark.parametrize("document_type", ["youtube", "movie"])
def test_transcript_chapter_list_is_saved_with_lf_endings(document_type):
    assert _save(document_type, NEW + "\r\n50:00 Koniec") == NEW + "\n50:00 Koniec"


@pytest.mark.parametrize(("document_type", "value"), [("youtube", ""), ("youtube", None), ("webpage", NEW)])
def test_stored_chapter_list_is_not_erased(document_type, value):
    assert _save(document_type, value) == OLD
