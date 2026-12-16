"""Engines for the database: Postgres in production (DATABASE_URL), a SQLite file locally and in tests.

Rules:
  - A store given an explicit file path always uses SQLite there (tests rely on this).
  - Otherwise DATABASE_URL, if it is set and not empty, selects Postgres.
  - Otherwise a local SQLite file (SESSION_DB_PATH, default data/sessions.db).
Engines are cached per URL, so every store in the process shares one connection pool.
"""
import logging
import os
import re
import threading
import time
from typing import Dict, Optional

import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.engine import Engine

from src.db.tables import metadata

logger = logging.getLogger("fairquote.db")

DEFAULT_SQLITE_PATH = "data/sessions.db"
_engines: Dict[str, Engine] = {}
_lock = threading.Lock()

# Supabase's "Connect" page shows  postgresql://user:[YOUR-PASSWORD]@host...  The brackets mark where the
# password goes; they are not part of it.
_BRACKETED_PASSWORD = re.compile(r"^[a-z+]+://[^:@/]+:\[")


def normalise_postgres_url(url: str) -> str:
    """Accept what Supabase and most hosts hand out ('postgres://' or 'postgresql://') for the psycopg 3 driver."""
    if _BRACKETED_PASSWORD.match(url):
        raise ValueError(
            "DATABASE_URL has the password wrapped in square brackets [ ]. Remove the brackets: they only "
            "mark where the password goes in the template."
        )
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


def database_url(path: Optional[str] = None) -> str:
    if path:
        return f"sqlite:///{os.path.abspath(path)}"
    env = (os.getenv("DATABASE_URL") or "").strip().strip('"').strip("'")
    if env:
        return normalise_postgres_url(env)
    return f"sqlite:///{os.path.abspath(os.getenv('SESSION_DB_PATH', DEFAULT_SQLITE_PATH))}"


def is_postgres(engine_or_conn) -> bool:
    return engine_or_conn.dialect.name == "postgresql"


def _make_engine(url: str) -> Engine:
    if url.startswith("sqlite"):
        directory = os.path.dirname(url.replace("sqlite:///", "", 1))
        if directory:
            os.makedirs(directory, exist_ok=True)
        engine = sa.create_engine(url, connect_args={"check_same_thread": False, "timeout": 5})

        # SQLite: take the write lock when a transaction starts, so a read-then-write (confirm, retries)
        # can't interleave with another writer. Postgres uses an advisory lock instead (see store.py).
        @event.listens_for(engine, "connect")
        def _no_implicit_begin(dbapi_conn, _record):
            dbapi_conn.isolation_level = None

        @event.listens_for(engine, "begin")
        def _begin_immediate(conn):
            conn.exec_driver_sql("BEGIN IMMEDIATE")

        return engine

    # Postgres. The Supabase pooler runs in transaction mode, which does not support prepared statements.
    return sa.create_engine(
        url,
        pool_pre_ping=True,                 # survive connections the pooler/host closed while idle
        pool_size=int(os.getenv("DB_POOL_SIZE", "5")),
        max_overflow=int(os.getenv("DB_MAX_OVERFLOW", "5")),
        pool_recycle=1800,
        connect_args={"prepare_threshold": None, "connect_timeout": 10},
    )


def engine_for(path: Optional[str] = None) -> Engine:
    """The shared engine for this path/URL (see the rules at the top of the module)."""
    url = database_url(path)
    with _lock:
        if url not in _engines:
            _engines[url] = _make_engine(url)
        return _engines[url]


# ---- schema
def _legacy_sqlite(engine: Engine) -> bool:
    """True if the file has tables from the old schema (different columns), which create_all would not fix."""
    inspector = sa.inspect(engine)
    for table in metadata.sorted_tables:
        if inspector.has_table(table.name):
            if {c["name"] for c in inspector.get_columns(table.name)} != {c.name for c in table.columns}:
                return True
    return False


def ensure_schema(engine: Engine) -> None:
    """SQLite: create the tables (setting a legacy file aside, never deleting it).
    Postgres: only check they exist; the schema comes from `alembic upgrade head`."""
    if is_postgres(engine):
        if not sa.inspect(engine).has_table("sessions"):
            raise RuntimeError("The database has no FairQuote tables yet. Run: alembic upgrade head")
        return
    path = engine.url.database
    if path and os.path.exists(path) and _legacy_sqlite(engine):
        engine.dispose()
        aside = f"{path}.legacy-{int(time.time())}"
        os.replace(path, aside)
        logger.warning("Old-format session database moved to %s; starting a fresh one", aside)
    metadata.create_all(engine)
