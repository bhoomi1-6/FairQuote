"""Database layer: choosing the backend, connection strings, locking, and (on a scratch Postgres) RLS and migrations."""
import threading

import pytest
import sqlalchemy as sa

from src.api.sessions import SessionStore
from src.db import engine as db
from src.db.tables import metadata
from src.intake.store import IntakeStore, NotPending, VersionMismatch


# ---- which database, and how the URL is read
@pytest.mark.parametrize("given", [
    "postgres://u:p@host:5432/postgres",
    "postgresql://u:p@host:5432/postgres",
    "postgresql+psycopg://u:p@host:5432/postgres",
])
def test_every_common_postgres_url_form_uses_the_psycopg_driver(given):
    assert db.normalise_postgres_url(given).startswith("postgresql+psycopg://u:p@host:5432/postgres")


def test_the_supabase_template_brackets_around_the_password_are_explained():
    with pytest.raises(ValueError, match="square brackets"):
        db.normalise_postgres_url("postgresql://postgres.abcd:[secret]@aws-1.pooler.supabase.com:5432/postgres")


def test_database_url_selects_postgres_and_an_explicit_path_always_wins(monkeypatch, tmp_path):
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@host:5432/postgres")
    assert db.database_url().startswith("postgresql+psycopg://")
    assert db.database_url(str(tmp_path / "x.db")).startswith("sqlite:///")           # tests and local files


@pytest.mark.parametrize("empty", ["", "   ", '""'])
def test_an_empty_database_url_means_the_local_sqlite_file(monkeypatch, empty):
    monkeypatch.setenv("DATABASE_URL", empty)
    assert db.database_url().startswith("sqlite:///")


def test_the_postgres_engine_is_built_for_a_transaction_pooler_without_connecting():
    engine = db._make_engine("postgresql+psycopg://u:p@localhost:6543/postgres")
    assert engine.pool._pre_ping is True
    assert engine.dialect.name == "postgresql" and engine.url.port == 6543


def test_engines_are_shared_per_url(tmp_path):
    path = str(tmp_path / "shared.db")
    assert db.engine_for(path) is db.engine_for(path)


# ---- the session registry
def test_session_registry_create_owner_delete_count(tmp_path):
    store = SessionStore(str(tmp_path / "s.db"))
    store.create("s1", "alice")
    store.create("s2", "bob")
    assert store.owner("s1") == "alice" and store.owner("missing") is None and store.count() == 2
    assert store.delete("s1", "mallory") is False and store.owner("s1") == "alice"      # only the owner deletes
    assert store.delete("s1", "alice") is True and store.count() == 1


def test_creating_the_same_session_twice_fails(tmp_path):
    store = SessionStore(str(tmp_path / "s.db"))
    store.create("s1", "alice")
    with pytest.raises(sa.exc.IntegrityError):
        store.create("s1", "alice")


# ---- values survive the round trip exactly, so hashes stay stable
def test_json_values_round_trip_with_their_types(tmp_path):
    store = IntakeStore(str(tmp_path / "s.db"))
    for field, value in {"insurance_grade": 7.0, "engine_size": 1.8, "annual_mileage": 8000, "age": 25,
                         "postcode": "CV1 2JU", "security": {"tracker": True}}.items():
        store.save_user_field("s1", field, value)
    got = store.confirmed_values("s1")
    assert got["insurance_grade"] == 7.0 and isinstance(got["insurance_grade"], float)
    assert got["annual_mileage"] == 8000 and isinstance(got["annual_mileage"], int)
    assert got["security"] == {"tracker": True} and got["engine_size"] == 1.8
    assert store.intake_hash("s1") == store.intake_hash("s1")


def test_insertion_order_is_kept(tmp_path):
    store = IntakeStore(str(tmp_path / "s.db"))
    for field in ["postcode", "age", "occupation"]:
        store.save_user_field("s1", field, "x")
    store.save_user_field("s1", "age", "changed")                      # updating does not move it
    assert list(store.fields("s1")) == ["postcode", "age", "occupation"]


# ---- concurrency: the lock that replaces SQLite's BEGIN IMMEDIATE
def run_in_threads(count, work):
    barrier, results = threading.Barrier(count), []

    def runner(i):
        barrier.wait()
        try:
            results.append(("ok", work(i)))
        except Exception as e:                                           # noqa: BLE001
            results.append(("error", e))
    threads = [threading.Thread(target=runner, args=(i,)) for i in range(count)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    return results


def test_concurrent_retry_bumps_are_not_lost(tmp_path):
    store = IntakeStore(str(tmp_path / "s.db"))
    results = run_in_threads(12, lambda i: store.bump_retry("s1", "income"))
    assert [kind for kind, _ in results] == ["ok"] * 12
    assert sorted(value for _, value in results) == list(range(1, 13))   # every bump saw the previous one


def test_two_simultaneous_confirms_of_the_same_version_cannot_both_win(tmp_path):
    store = IntakeStore(str(tmp_path / "s.db"))
    wins = 0
    for round_number in range(5):
        sid = f"s{round_number}"
        store.replace_pending(sid, "dvla", {"year": 2020, "insurance_grade": 7})
        version = store.pending_version(sid)
        results = run_in_threads(2, lambda i: store.confirm(sid, version, ["year", "insurance_grade"], {}))
        outcomes = sorted(kind for kind, _ in results)
        assert outcomes == ["error", "ok"], results
        (error,) = [value for kind, value in results if kind == "error"]
        assert isinstance(error, (VersionMismatch, NotPending))
        wins += 1
    assert wins == 5


def test_a_failed_confirm_changes_nothing(tmp_path):
    store = IntakeStore(str(tmp_path / "s.db"))
    store.replace_pending("s1", "dvla", {"year": 2020})
    with pytest.raises(NotPending):
        store.confirm("s1", store.pending_version("s1"), ["year", "age"], {})
    assert store.confirmed_values("s1") == {} and "year" in store.pending("s1")


# ---- Postgres only (set TEST_DATABASE_URL to a scratch database)
@pytest.mark.postgres_only
def test_jsonb_keeps_numeric_types_and_hashes_match(pg_engine):
    store = IntakeStore()
    store.save_user_field("s1", "insurance_grade", 7.0)
    store.save_user_field("s1", "annual_mileage", 8000)
    with pg_engine.connect() as conn:
        kinds = dict(conn.execute(sa.text("select field, jsonb_typeof(value) from intake_fields")).all())
    assert kinds == {"insurance_grade": "number", "annual_mileage": "number"}
    got = store.confirmed_values("s1")
    assert isinstance(got["insurance_grade"], float) and isinstance(got["annual_mileage"], int)


@pytest.mark.postgres_only
def test_a_missing_schema_is_reported_with_the_fix(pg_engine):
    with pg_engine.begin() as conn:
        conn.execute(sa.text("create schema empty_schema"))
    engine = sa.create_engine(pg_engine.url, connect_args={"options": "-csearch_path=empty_schema"})
    try:
        with pytest.raises(RuntimeError, match="alembic upgrade head"):
            db.ensure_schema(engine)
    finally:
        engine.dispose()
        with pg_engine.begin() as conn:
            conn.execute(sa.text("drop schema empty_schema cascade"))


@pytest.mark.postgres_only
def test_the_migrations_and_the_table_definitions_agree(pg_engine):
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext
    with pg_engine.connect() as conn:
        diff = compare_metadata(MigrationContext.configure(conn), metadata)
    assert diff == [], f"tables.py and the migrations have drifted: {diff}"


@pytest.mark.postgres_only
def test_every_table_has_row_level_security_and_the_public_api_roles_see_nothing(pg_engine):
    names = [t.name for t in metadata.sorted_tables]
    with pg_engine.begin() as conn:
        enabled = dict(conn.execute(sa.text(
            "select c.relname, c.relrowsecurity from pg_class c where c.relnamespace = current_schema()::regnamespace "
            "and c.relkind = 'r'")).all())
        assert all(enabled[name] for name in names + ["alembic_version"]), enabled

        IntakeStore().save_user_field("s1", "age", 25)
        conn.execute(sa.text("drop role if exists api_probe"))
        conn.execute(sa.text("create role api_probe nologin"))                 # stands in for Supabase's `anon`
        conn.execute(sa.text("grant usage on schema " + conn.execute(sa.text("select current_schema()")).scalar()
                             + " to api_probe"))
        conn.execute(sa.text("grant select, insert, update, delete on all tables in schema "
                             + conn.execute(sa.text("select current_schema()")).scalar() + " to api_probe"))
    with pg_engine.connect() as conn:
        conn.execute(sa.text("set role api_probe"))
        assert conn.execute(sa.text("select count(*) from intake_fields")).scalar() == 0     # rows exist, none visible
        with pytest.raises(sa.exc.DBAPIError):
            conn.execute(sa.text("insert into sessions (session_id, owner_id, created_at) values ('x','y',1)"))
        conn.rollback()
        conn.execute(sa.text("reset role"))
    with pg_engine.begin() as conn:
        conn.execute(sa.text("drop owned by api_probe"))
        conn.execute(sa.text("drop role api_probe"))
    assert IntakeStore().confirmed_values("s1") == {"age": 25}                  # the owner role still sees its data


@pytest.mark.postgres_only
def test_the_migrations_can_be_undone_and_redone(pg_engine):
    from alembic import command
    from alembic.config import Config
    import os
    config = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    with pg_engine.begin() as conn:
        config.attributes["connection"] = conn
        command.downgrade(config, "base")
        assert set(sa.inspect(conn).get_table_names()) - {"alembic_version"} == set()      # Alembic keeps its own
        command.upgrade(config, "head")
        assert {"sessions", "intake_fields", "policy_documents"} <= set(sa.inspect(conn).get_table_names())
