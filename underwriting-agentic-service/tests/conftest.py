"""Test database setup.

1. Safety first: tests must never touch a real database. The developer's .env may hold the production
   DATABASE_URL, and `main` loads it on import, so it is blanked here BEFORE any test module is imported
   (python-dotenv never overrides a variable that is already set, even to an empty string). Everything that
   defaults to a file uses a throwaway one.

2. Optionally run the whole suite on a real Postgres to prove the SQLite/Postgres behaviour is the same:

       TEST_DATABASE_URL=postgresql+psycopg://user@localhost:5432/scratch FAIRQUOTE_TEST_DB=postgres pytest

   It creates a uniquely named schema (never `public`), builds it with the Alembic migrations, truncates the
   tables before every test, and drops the schema at the end. Use a scratch database, not production.
"""
import os
import tempfile

os.environ["DATABASE_URL"] = ""
os.environ["SESSION_DB_PATH"] = os.path.join(tempfile.mkdtemp(prefix="fairquote-tests-"), "sessions.db")
# Authentication: the existing tests use local HS256 tokens. Whatever the developer's .env says (it may well
# have AUTH_DISABLED=true or a real Supabase URL), tests start from a known, closed configuration.
os.environ.update({"AUTH_MODE": "local", "AUTH_DISABLED": "", "APP_ENV": "test",
                   "SUPABASE_URL": "", "NEXT_PUBLIC_SUPABASE_URL": ""})

import uuid  # noqa: E402

import pytest  # noqa: E402
import sqlalchemy as sa  # noqa: E402

PG_MODE = os.environ.get("FAIRQUOTE_TEST_DB") == "postgres"
_pg = {"engine": None, "schema": None, "admin": None}


def _postgres_engine():
    """One engine on a fresh schema, migrated with Alembic. Created on first use."""
    if _pg["engine"] is None:
        from alembic import command
        from alembic.config import Config

        from src.db.engine import normalise_postgres_url

        url = normalise_postgres_url(os.environ["TEST_DATABASE_URL"])
        schema = "t_" + uuid.uuid4().hex[:10]
        admin = sa.create_engine(url, isolation_level="AUTOCOMMIT")
        with admin.connect() as conn:
            conn.execute(sa.text(f'CREATE SCHEMA "{schema}"'))
        engine = sa.create_engine(url, connect_args={"options": f"-csearch_path={schema}", "prepare_threshold": None})
        config = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
        with engine.begin() as conn:
            config.attributes["connection"] = conn
            command.upgrade(config, "head")
        _pg.update(engine=engine, schema=schema, admin=admin)
    return _pg["engine"]


def pytest_sessionfinish(session, exitstatus):
    if _pg["admin"] is not None:
        _pg["engine"].dispose()
        with _pg["admin"].connect() as conn:
            conn.execute(sa.text(f'DROP SCHEMA "{_pg["schema"]}" CASCADE'))


def pytest_configure(config):
    config.addinivalue_line("markers", "sqlite_only: needs a SQLite file (skipped when running on Postgres)")
    config.addinivalue_line("markers", "postgres_only: needs TEST_DATABASE_URL (skipped otherwise)")


def pytest_collection_modifyitems(config, items):
    for item in items:
        if "sqlite_only" in item.keywords and PG_MODE:
            item.add_marker(pytest.mark.skip(reason="SQLite-specific"))
        if "postgres_only" in item.keywords and not os.environ.get("TEST_DATABASE_URL"):
            item.add_marker(pytest.mark.skip(reason="set TEST_DATABASE_URL to a scratch Postgres to run these"))


@pytest.fixture(autouse=True)
def _database_backend(monkeypatch):
    """In Postgres mode every store, whatever path a test gives it, uses the shared migrated schema."""
    if not PG_MODE:
        yield
        return
    from src.db import engine as db
    from src.db.tables import metadata

    engine = _postgres_engine()
    with engine.begin() as conn:
        names = ", ".join(f'"{t.name}"' for t in metadata.sorted_tables)
        conn.execute(sa.text(f"TRUNCATE {names} RESTART IDENTITY"))
    monkeypatch.setattr(db, "engine_for", lambda path=None: engine)
    yield


@pytest.fixture
def pg_engine(monkeypatch):
    """The migrated scratch-Postgres engine (needs TEST_DATABASE_URL), emptied, with every store pointed at it."""
    from src.db import engine as db
    from src.db.tables import metadata

    engine = _postgres_engine()
    with engine.begin() as conn:
        conn.execute(sa.text("TRUNCATE " + ", ".join(f'"{t.name}"' for t in metadata.sorted_tables) + " RESTART IDENTITY"))
    monkeypatch.setattr(db, "engine_for", lambda path=None: engine)
    return engine
