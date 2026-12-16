"""The session-scoped intake store: persistence, isolation, pending/confirmed, versions."""
import pytest

from src.intake.store import IntakeStore, NotPending, PendingField, VersionMismatch


@pytest.fixture
def store(tmp_path):
    return IntakeStore(str(tmp_path / "s.db"))


def test_save_and_load(store):
    store.save_user_field("s1", "age", 34)
    store.save_user_field("s1", "security", {"tracker": True})
    assert store.confirmed_values("s1") == {"age": 34, "security": {"tracker": True}}
    row = store.fields("s1")["age"]
    assert row["source"] == "user" and row["status"] == "confirmed"


def test_sessions_are_isolated(store):
    store.save_user_field("s1", "age", 34)
    store.replace_pending("s1", "dvla", {"year": 2019})
    store.set_complete("s1", True)
    assert store.fields("s2") == {} and not store.is_complete("s2") and store.pending("s2") == {}


def test_survives_reopening_the_database(tmp_path):
    path = str(tmp_path / "s.db")
    a = IntakeStore(path)
    a.save_user_field("s1", "age", 34)
    a.replace_pending("s1", "dvla", {"year": 2019})
    a.set_complete("s1", True)
    b = IntakeStore(path)
    assert b.confirmed_values("s1") == {"age": 34}
    assert b.pending("s1")["year"]["source"] == "dvla"
    assert b.pending_version("s1") == a.pending_version("s1")


def test_any_field_change_clears_intake_complete(store):
    store.set_complete("s1", True)
    store.save_user_field("s1", "age", 34)
    assert not store.is_complete("s1")
    store.set_complete("s1", True)
    store.replace_pending("s1", "dvla", {"year": 2019})
    assert not store.is_complete("s1")


def test_user_value_cannot_overwrite_a_pending_one(store):
    store.replace_pending("s1", "dvla", {"year": 2019})
    with pytest.raises(PendingField):
        store.save_user_field("s1", "year", 2020)
    assert store.pending("s1")["year"]["value"] == 2019


def test_new_lookup_replaces_the_old_one_and_drops_its_confirmation(store):
    store.replace_pending("s1", "dvla", {"year": 2019, "engine_size": 1.4})
    store.confirm("s1", store.pending_version("s1"), ["year", "engine_size"], {})
    store.save_user_field("s1", "age", 34)
    store.set_complete("s1", True)

    store.replace_pending("s1", "dvla", {"year": 2015})        # a different registration
    assert store.pending("s1")["year"]["value"] == 2015
    assert "engine_size" not in store.fields("s1")             # the old car's value is gone
    assert store.confirmed_values("s1") == {"age": 34}         # user-typed values are untouched
    assert not store.is_complete("s1")


def test_confirm_records_who_and_when(store):
    store.replace_pending("s1", "document", {"age": 40})
    store.confirm("s1", store.pending_version("s1"), ["age"], {})
    row = store.fields("s1")["age"]
    assert row["status"] == "confirmed" and row["confirmed_by"] == "user_api" and row["confirmed_at"]
    assert row["source"] == "document"


def test_confirm_with_a_correction_stores_the_correction(store):
    store.replace_pending("s1", "document", {"age": 40})
    store.confirm("s1", store.pending_version("s1"), [], {"age": 41})
    assert store.confirmed_values("s1") == {"age": 41}


def test_confirm_rejects_a_stale_version_and_changes_nothing(store):
    store.replace_pending("s1", "dvla", {"year": 2019})
    seen = store.pending_version("s1")
    store.replace_pending("s1", "dvla", {"year": 2015})
    with pytest.raises(VersionMismatch):
        store.confirm("s1", seen, ["year"], {})
    assert store.confirmed_values("s1") == {}


def test_confirm_is_all_or_nothing(store):
    store.replace_pending("s1", "dvla", {"year": 2019})
    with pytest.raises(NotPending) as e:
        store.confirm("s1", store.pending_version("s1"), ["year", "age"], {})
    assert e.value.fields == ["age"]
    assert store.confirmed_values("s1") == {}


def test_retry_counter(store):
    assert [store.bump_retry("s1", "income") for _ in range(3)] == [1, 2, 3]
    store.reset_retry("s1", "income")
    assert store.bump_retry("s1", "income") == 1


def test_delete_removes_everything_for_the_session(store):
    store.save_user_field("s1", "age", 34)
    store.save_user_field("s2", "age", 50)
    store.set_complete("s1", True)
    store.delete("s1")
    assert store.fields("s1") == {} and not store.is_complete("s1")
    assert store.confirmed_values("s2") == {"age": 50}


@pytest.mark.sqlite_only
def test_an_old_format_sqlite_file_is_set_aside_not_deleted_and_a_fresh_one_works(tmp_path):
    import glob
    import sqlite3
    path = str(tmp_path / "old.db")
    db = sqlite3.connect(path)
    # the previous schema: composite primary key, no id column, TEXT values
    db.execute("CREATE TABLE intake_fields (session_id TEXT NOT NULL, field TEXT NOT NULL, value TEXT NOT NULL,"
               " source TEXT NOT NULL, status TEXT NOT NULL, confirmed_by TEXT, confirmed_at REAL,"
               " updated_at REAL NOT NULL, PRIMARY KEY (session_id, field))")
    db.execute("INSERT INTO intake_fields VALUES ('s1', 'age', '34', 'user', 'confirmed', NULL, NULL, 1.0)")
    db.commit()
    db.close()

    from src.db import engine as db_engine
    db_engine._engines.pop(db_engine.database_url(path), None)          # a fresh process would start clean
    store = IntakeStore(path)
    store.save_user_field("s1", "age", 40)
    assert store.confirmed_values("s1") == {"age": 40}

    (aside,) = glob.glob(path + ".legacy-*")                              # the old data is still there
    kept = sqlite3.connect(aside).execute("SELECT value FROM intake_fields").fetchall()
    assert kept == [("34",)]
    IntakeStore(path)                                                    # reopening the new file is harmless
    assert not [p for p in glob.glob(path + ".legacy-*") if p != aside]


def test_messages_flagged_as_not_the_customers_words_are_kept_apart(store):
    store.add_customer_message("s1", "no claims")
    store.add_customer_message("s1", "I've confirmed my details in the app.", evidence=False)
    assert store.customer_messages("s1") == ["no claims"]
    assert store.latest_customer_message("s1") == ("I've confirmed my details in the app.", False)


def test_problems_are_stored_per_session_replaced_and_cleared(store):
    store.set_problem("s1", "age", "invalid", "age must be at least 18", 16)
    store.set_problem("s1", "age", "invalid", "age must be at most 100", 101)
    store.set_problem("s2", "age", "invalid", "other session", 1)
    assert store.problems("s1") == {"age": {"kind": "invalid", "reason": "age must be at most 100", "value": 101}}
    store.clear_problem("s1", "age")
    assert store.problems("s1") == {} and "age" in store.problems("s2")
    store.delete("s2")
    assert store.problems("s2") == {}
