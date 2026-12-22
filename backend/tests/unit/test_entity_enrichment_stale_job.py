"""A job queued for an older text must not block verification of the new one (doc #11326)."""

from unittest.mock import MagicMock, patch

from library import entity_enrichment_service as service


def _ensure(existing_digest):
    document = MagicMock(id=7, text="nowy tekst", text_md=None, chapter_types=None)
    existing = MagicMock(parameters={"document_id": 7, "text_digest": existing_digest or service._text_digest(document)})
    session = MagicMock()
    session.scalars.return_value.first.return_value = existing
    with patch.object(service, "enqueue", return_value="new job") as enqueue:
        return service.ensure_entity_enrichment_job(session, document), existing, enqueue


def test_active_job_for_the_current_text_is_reused():
    job, existing, enqueue = _ensure(None)
    assert job is existing
    enqueue.assert_not_called()


def test_active_job_for_an_older_text_is_replaced():
    job, _, enqueue = _ensure("stary")
    assert job == "new job"
    assert enqueue.call_args.args[2]["text_digest"] != "stary"
