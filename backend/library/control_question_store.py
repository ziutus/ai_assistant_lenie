"""Coordinate writes to the shared control-question bank."""

from sqlalchemy import text


def lock_question_bank(session) -> None:
    # Serialize position allocation and the import's check-then-insert.
    # Readers can still select candidates while a write is in progress.
    if session.get_bind().dialect.name == "postgresql":
        session.execute(text("LOCK TABLE control_questions IN SHARE ROW EXCLUSIVE MODE"))
