"""Source HTML is read from the column (old documents) or from object storage (everything newer)."""

from types import SimpleNamespace

from library.raw_html import has_source_html, looks_like_html, source_html

HTML = "<!DOCTYPE html><html><body><p>zażółć</p></body></html>"


class Storage:
    def __init__(self, objects=None, broken=False):
        self.objects, self.broken, self.calls = objects or {}, broken, 0

    def exists(self, key):
        self.calls += 1
        if self.broken:
            raise OSError("down")
        return key in self.objects

    def get_bytes(self, key):
        return self.objects[key]


def doc(text_raw=None, document_type="webpage", uid="u1"):
    return SimpleNamespace(text_raw=text_raw, document_type=document_type, uuid=uid)


def test_plain_text_and_transcripts_are_not_html():
    assert not looks_like_html("zwykły tekst, 2 < 3 > 1")
    assert not looks_like_html('[{"text": "a", "start": 0}]')
    assert not looks_like_html(None)


def test_legacy_column_wins_without_touching_storage():
    storage = Storage()
    assert source_html(doc(HTML), storage) == HTML
    assert has_source_html(doc(HTML), storage)
    assert storage.calls == 0


def test_reads_from_storage_when_the_column_is_empty_or_plain():
    storage = Storage({"u1.html": HTML.encode()})
    assert source_html(doc(None), storage) == HTML
    assert source_html(doc("plain copy"), storage) == HTML
    assert has_source_html(doc(None), storage)


def test_nothing_for_other_types_missing_files_or_documents_without_uuid():
    storage = Storage({"u1.html": HTML.encode()})
    assert source_html(doc(None, "youtube"), storage) is None
    assert source_html(doc(None, uid=None), storage) is None
    assert source_html(doc(None, uid="other"), storage) is None
    assert not has_source_html(doc(None, uid="other"), storage)


def test_storage_outage_never_raises_and_never_invites_an_overwrite():
    storage = Storage(broken=True)
    assert source_html(doc(None), storage) is None
    assert has_source_html(doc(None), storage)


def test_saving_a_webpage_does_not_copy_the_text_into_text_raw():
    from library.db.models import Document

    for document_type, expected in (("webpage", None), ("text", "treść")):
        document = Document(url="https://example.test/a")
        document.set_document_type(document_type)
        document.text = "treść"
        document.analyze()
        assert document.text_raw == expected
