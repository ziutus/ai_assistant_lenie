from types import SimpleNamespace

import pytest

from imports.migrate_webpage_html_to_storage import migrate_document
from library.storage import LocalStorage

HTML = "<html><body><p>zażółć</p></body></html>"


def _doc(text_raw, text="tekst", uuid="abc"):
    return SimpleNamespace(uuid=uuid, text_raw=text_raw, text=text)


@pytest.fixture
def storage(tmp_path):
    return LocalStorage(tmp_path)


def test_dry_run_changes_nothing(storage):
    doc = _doc(HTML)

    assert migrate_document(doc, storage, apply=False) == "html_upload"
    assert doc.text_raw == HTML
    assert not storage.exists("abc.html")


def test_html_is_uploaded_then_cleared(storage):
    doc = _doc(HTML)

    assert migrate_document(doc, storage, apply=True) == "html_upload"
    assert doc.text_raw is None
    assert storage.get_bytes("abc.html") == HTML.encode("utf-8")


def test_different_stored_file_is_kept(storage):
    storage.put_bytes("abc.html", b"<html>older</html>")
    doc = _doc(HTML)

    assert migrate_document(doc, storage, apply=True) == "html_conflict_kept"
    assert doc.text_raw == HTML
    assert storage.get_bytes("abc.html") == b"<html>older</html>"


def test_only_identical_plain_text_copy_is_cleared(storage):
    copy, original = _doc("tekst"), _doc("tekst z newsletterem")

    assert migrate_document(copy, storage, apply=True) == "text_copy"
    assert migrate_document(original, storage, apply=True) == "text_differs_kept"
    assert copy.text_raw is None
    assert original.text_raw == "tekst z newsletterem"
