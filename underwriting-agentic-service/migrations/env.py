"""Alembic environment. The schema is defined in src/db/tables.py; migrations are generated from it.

Connection: DATABASE_URL (from ../.env or the environment), or `-x url=...`. Tests pass an open
connection in config.attributes["connection"] instead.
"""
from alembic import context
from dotenv import load_dotenv

from src.db.engine import _make_engine, database_url, normalise_postgres_url
from src.db.tables import metadata

config = context.config
target_metadata = metadata


def _url() -> str:
    override = context.get_x_argument(as_dictionary=True).get("url")
    return normalise_postgres_url(override) if override else database_url()


def run_migrations_online() -> None:
    connection = config.attributes.get("connection")
    if connection is not None:
        context.configure(connection=connection, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
        return
    load_dotenv()
    engine = _make_engine(_url())
    with engine.connect() as conn:
        context.configure(connection=conn, target_metadata=target_metadata)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


def run_migrations_offline() -> None:
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
