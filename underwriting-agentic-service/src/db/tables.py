"""The database schema, as SQLAlchemy Core tables. One definition for SQLite (local, tests) and Postgres (production).

Postgres gets its schema from the Alembic migrations in migrations/ (generated from this module);
SQLite creates it directly with metadata.create_all.

Choices worth knowing:
  - Timestamps are epoch seconds in a double (as before), so the code and API are unchanged.
  - JSON columns are jsonb on Postgres. Nothing queries inside them: they hold the customer's answers.
  - No foreign keys to `sessions`: the intake tables are keyed by session id and also used on their own
    (tests, tools). Deleting a session deletes its rows in code (IntakeStore.delete).
  - Rows that need an order (fields, problems, messages) have an autoincrement id, so insertion order is kept
    without relying on SQLite's rowid.
"""
import json

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB


class JsonText(sa.types.TypeDecorator):
    """JSON kept as exact text. On SQLite a column declared JSON gets *numeric* affinity, which silently turns
    '7.0' into the integer 7; plain TEXT does not, so a value reads back exactly as it was written."""
    impl = sa.Text
    cache_ok = True

    def process_bind_param(self, value, dialect):
        return None if value is None else json.dumps(value)

    def process_result_value(self, value, dialect):
        return None if value is None else json.loads(value)


metadata = sa.MetaData()

# autoincrement works as a SQLite rowid alias only for INTEGER primary keys
_ID = sa.BigInteger().with_variant(sa.Integer(), "sqlite")
_JSON = JsonText().with_variant(JSONB(), "postgresql")     # jsonb on Postgres, exact text on SQLite
_EPOCH = sa.Float(53)

sessions = sa.Table(
    "sessions", metadata,
    sa.Column("session_id", sa.Text, primary_key=True),
    sa.Column("owner_id", sa.Text, nullable=False),
    sa.Column("created_at", _EPOCH, nullable=False),
    sa.Index("ix_sessions_owner_created", "owner_id", "created_at"),     # the conversation list
)

intake_fields = sa.Table(
    "intake_fields", metadata,
    sa.Column("id", _ID, primary_key=True, autoincrement=True),
    sa.Column("session_id", sa.Text, nullable=False),
    sa.Column("field", sa.Text, nullable=False),
    sa.Column("value", _JSON, nullable=False),
    sa.Column("source", sa.Text, nullable=False),            # user | dvla | document
    sa.Column("status", sa.Text, nullable=False),            # confirmed | pending
    sa.Column("confirmed_by", sa.Text),
    sa.Column("confirmed_at", _EPOCH),
    sa.Column("updated_at", _EPOCH, nullable=False),
    sa.UniqueConstraint("session_id", "field", name="uq_intake_fields_session_field"),
)

intake_state = sa.Table(
    "intake_state", metadata,
    sa.Column("session_id", sa.Text, primary_key=True),
    sa.Column("complete", sa.Boolean, nullable=False, server_default=sa.false()),
    sa.Column("retries", _JSON, nullable=False, server_default=sa.text("'{}'")),
)

customer_messages = sa.Table(
    "customer_messages", metadata,
    sa.Column("id", _ID, primary_key=True, autoincrement=True),
    sa.Column("session_id", sa.Text, nullable=False),
    sa.Column("text", sa.Text, nullable=False),
    sa.Column("created_at", _EPOCH, nullable=False),
    # false = sent by the app for the customer (a button press), not their own words
    sa.Column("evidence", sa.Boolean, nullable=False, server_default=sa.true()),
    sa.Index("ix_customer_messages_session", "session_id", "id"),
)

assistant_messages = sa.Table(
    "assistant_messages", metadata,
    sa.Column("id", _ID, primary_key=True, autoincrement=True),
    sa.Column("session_id", sa.Text, nullable=False),
    sa.Column("text", sa.Text, nullable=False),
    sa.Column("created_at", _EPOCH, nullable=False),
    sa.Index("ix_assistant_messages_session", "session_id", "id"),
)

intake_problems = sa.Table(
    "intake_problems", metadata,
    sa.Column("id", _ID, primary_key=True, autoincrement=True),
    sa.Column("session_id", sa.Text, nullable=False),
    sa.Column("field", sa.Text, nullable=False),
    sa.Column("kind", sa.Text, nullable=False),
    sa.Column("reason", sa.Text, nullable=False),
    sa.Column("value", _JSON, nullable=False),
    sa.UniqueConstraint("session_id", "field", name="uq_intake_problems_session_field"),
)

policy_documents = sa.Table(
    "policy_documents", metadata,
    sa.Column("session_id", sa.Text, primary_key=True),
    sa.Column("markdown", sa.Text, nullable=False),
    sa.Column("generated_at", _EPOCH, nullable=False),
    sa.Column("policy_type", sa.Text, nullable=False),
    sa.Column("intake_hash", sa.Text, nullable=False),
)
