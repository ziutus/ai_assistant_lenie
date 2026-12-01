"""Empty ``document_entities.scoped_mentions`` must reach the database as SQL NULL, not JSON ``null``."""

from sqlalchemy.dialects import postgresql

from library.db.models import DocumentEntity


def test_none_is_bound_as_sql_null():
    column_type = DocumentEntity.__table__.c.scoped_mentions.type
    bind = column_type.dialect_impl(postgresql.dialect()).bind_processor(postgresql.dialect())

    assert column_type.none_as_null
    assert bind(None) is None
