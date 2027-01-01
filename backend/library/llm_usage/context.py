"""Request-independent context attached to LLM usage rows."""

from contextlib import contextmanager
from contextvars import ContextVar

_document_id: ContextVar[int | None] = ContextVar("llm_document_id", default=None)
_analysis_job_id: ContextVar[str | None] = ContextVar("llm_analysis_job_id", default=None)
_analysis_run_id: ContextVar[int | None] = ContextVar("llm_analysis_run_id", default=None)
queue_job_id: ContextVar[str | None] = ContextVar("llm_queue_job_id", default=None)


def current_usage_context() -> tuple[int | None, str | None, int | None]:
    return _document_id.get(), _analysis_job_id.get(), _analysis_run_id.get()


@contextmanager
def queue_job_usage(job_id: str):
    token = queue_job_id.set(job_id)
    try:
        yield
    finally:
        queue_job_id.reset(token)


@contextmanager
def llm_usage_context(*, document_id: int | None = None, analysis_job_id: str | None = None,
                      analysis_run_id: int | None = None):
    document_token = _document_id.set(document_id)
    job_token = _analysis_job_id.set(analysis_job_id)
    run_token = _analysis_run_id.set(analysis_run_id)
    try:
        yield
    finally:
        _analysis_run_id.reset(run_token)
        _analysis_job_id.reset(job_token)
        _document_id.reset(document_token)


@contextmanager
def document_usage_context(document_id: int | None):
    """Attach a document while preserving the enclosing analysis job and run."""
    current_document_id, job_id, run_id = current_usage_context()
    if document_id is None or document_id == current_document_id:
        yield
        return
    with llm_usage_context(document_id=document_id, analysis_job_id=job_id, analysis_run_id=run_id):
        yield
