"""Session-scoped intake store, on Postgres in production and SQLite locally and in tests.

Keyed only by the server-side session id. Each field records where it came from
(source: user | dvla | document) and whether it is confirmed. Values from DVLA or an
uploaded document are `pending` until the customer confirms them through the API;
nothing the LLM can call changes `source` or confirms anything.

Every operation is one transaction. Anything that reads then writes (confirm, retries, saving a field)
first takes a per-session lock: an advisory lock on Postgres, the write lock SQLite takes when the
transaction begins (see src/db/engine.py). Two requests for the same session can't interleave.
"""
import hashlib
import json
import time
from typing import Any, Dict, Iterable, List, Optional, Tuple

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

from src.db import engine as db
from src.db.tables import (
    assistant_messages, customer_messages, intake_fields, intake_problems, intake_state, policy_documents,
)


class VersionMismatch(Exception):
    """The pending set changed since the customer saw it."""


class NotPending(Exception):
    def __init__(self, fields: List[str]):
        super().__init__(f"not pending: {fields}")
        self.fields = fields


class PendingField(Exception):
    """A user-typed value would overwrite a pending DVLA/document value."""


def _version(pending: Dict[str, Dict[str, Any]]) -> str:
    items = sorted((f, json.dumps(r["value"], sort_keys=True), r["source"]) for f, r in pending.items())
    return hashlib.sha256(json.dumps(items).encode()).hexdigest()[:16]


def _plain(value: Any) -> Any:
    """A JSON-safe copy of whatever the model sent back, so storing it can't fail."""
    return json.loads(json.dumps(value, default=str))


def _upsert(conn, table, values: Dict[str, Any], conflict: List[str], update: List[str]) -> None:
    """INSERT ... ON CONFLICT DO UPDATE, the same statement on SQLite and Postgres."""
    insert = pg_insert if db.is_postgres(conn) else sqlite_insert
    stmt = insert(table).values(**values)
    conn.execute(stmt.on_conflict_do_update(
        index_elements=conflict, set_={c: stmt.excluded[c] for c in update}))


def _lock_session(conn, session_id: str) -> None:
    """Serialise writers for one session until the transaction ends (SQLite already holds its write lock)."""
    if db.is_postgres(conn):
        conn.execute(sa.text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": session_id})


def _fields(conn, session_id: str) -> Dict[str, Dict[str, Any]]:
    rows = conn.execute(
        sa.select(intake_fields).where(intake_fields.c.session_id == session_id).order_by(intake_fields.c.id)
    ).mappings().all()
    return {
        r["field"]: {"value": r["value"], "source": r["source"], "status": r["status"],
                     "confirmed_by": r["confirmed_by"], "confirmed_at": r["confirmed_at"]}
        for r in rows
    }


def _save_field(conn, session_id, field, value, source, status, confirmed_by, confirmed_at) -> None:
    _upsert(conn, intake_fields, dict(
        session_id=session_id, field=field, value=value, source=source, status=status,
        confirmed_by=confirmed_by, confirmed_at=confirmed_at, updated_at=time.time()),
        ["session_id", "field"],
        ["value", "source", "status", "confirmed_by", "confirmed_at", "updated_at"])


def _clear_complete(conn, session_id: str) -> None:
    _upsert(conn, intake_state, dict(session_id=session_id, complete=False), ["session_id"], ["complete"])


class IntakeStore:
    def __init__(self, path: Optional[str] = None):
        """path: a SQLite file (tests, local). Without it, DATABASE_URL (Postgres) or the default local file."""
        self.engine = db.engine_for(path)
        db.ensure_schema(self.engine)

    # ---- reads
    def fields(self, session_id: str) -> Dict[str, Dict[str, Any]]:
        with self.engine.begin() as conn:
            return _fields(conn, session_id)

    def confirmed_values(self, session_id: str) -> Dict[str, Any]:
        return {f: r["value"] for f, r in self.fields(session_id).items() if r["status"] == "confirmed"}

    def pending(self, session_id: str) -> Dict[str, Dict[str, Any]]:
        return {f: r for f, r in self.fields(session_id).items() if r["status"] == "pending"}

    def pending_version(self, session_id: str) -> str:
        return _version(self.pending(session_id))

    def customer_messages(self, session_id: str) -> List[str]:
        """What the customer actually typed in this session (never document text, model output, or the
        message the app sends when they press Confirm)."""
        with self.engine.begin() as conn:
            rows = conn.execute(
                sa.select(customer_messages.c.text)
                .where(customer_messages.c.session_id == session_id, customer_messages.c.evidence.is_(True))
                .order_by(customer_messages.c.id)).all()
        return [r[0] for r in rows]

    def latest_customer_message(self, session_id: str) -> Optional[Tuple[str, bool]]:
        """(text, is_their_own_words) for the most recent message, app confirmations included."""
        with self.engine.begin() as conn:
            row = conn.execute(
                sa.select(customer_messages.c.text, customer_messages.c.evidence)
                .where(customer_messages.c.session_id == session_id)
                .order_by(customer_messages.c.id.desc()).limit(1)).first()
        return (row[0], bool(row[1])) if row else None

    def add_customer_message(self, session_id: str, text: str, evidence: bool = True) -> None:
        """Record what the customer typed. A new message also clears every field's format-retry count:
        restating a value is a fresh attempt, so no earlier failure can keep a field locked.

        evidence=False is for the app's own "I've confirmed my details" message: it is shown to the agent
        but can never be quoted as the customer's words for a value."""
        with self.engine.begin() as conn:
            _lock_session(conn, session_id)
            conn.execute(sa.insert(customer_messages).values(
                session_id=session_id, text=text, created_at=time.time(), evidence=evidence))
            _upsert(conn, intake_state, dict(session_id=session_id, retries={}), ["session_id"], ["retries"])

    # ---- answers the customer gave that we could not accept; shown at the top of the next reply
    def set_problem(self, session_id: str, field: str, kind: str, reason: str, value: Any) -> None:
        with self.engine.begin() as conn:
            _upsert(conn, intake_problems, dict(session_id=session_id, field=field, kind=kind, reason=reason,
                                                value=_plain(value)),
                    ["session_id", "field"], ["kind", "reason", "value"])

    def clear_problem(self, session_id: str, field: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(sa.delete(intake_problems).where(
                intake_problems.c.session_id == session_id, intake_problems.c.field == field))

    def problems(self, session_id: str) -> Dict[str, Dict[str, Any]]:
        with self.engine.begin() as conn:
            rows = conn.execute(sa.select(intake_problems).where(intake_problems.c.session_id == session_id)
                                .order_by(intake_problems.c.id)).mappings().all()
        return {r["field"]: {"kind": r["kind"], "reason": r["reason"], "value": r["value"]} for r in rows}

    def add_assistant_message(self, session_id: str, text: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(sa.insert(assistant_messages).values(
                session_id=session_id, text=text, created_at=time.time()))

    def last_assistant_message(self, session_id: str) -> Optional[str]:
        with self.engine.begin() as conn:
            row = conn.execute(
                sa.select(assistant_messages.c.text).where(assistant_messages.c.session_id == session_id)
                .order_by(assistant_messages.c.id.desc()).limit(1)).first()
        return row[0] if row else None

    def intake_hash(self, session_id: str) -> str:
        """Fingerprint of the confirmed intake record. A policy document is stale when this changes."""
        values = self.confirmed_values(session_id)
        return hashlib.sha256(json.dumps(values, sort_keys=True).encode()).hexdigest()[:16]

    def save_policy_document(self, session_id: str, markdown: str, policy_type: str, intake_hash: str) -> float:
        now = time.time()
        with self.engine.begin() as conn:
            _upsert(conn, policy_documents, dict(
                session_id=session_id, markdown=markdown, generated_at=now, policy_type=policy_type,
                intake_hash=intake_hash),
                ["session_id"], ["markdown", "generated_at", "policy_type", "intake_hash"])
        return now

    def policy_document(self, session_id: str) -> Optional[Dict[str, Any]]:
        with self.engine.begin() as conn:
            row = conn.execute(sa.select(policy_documents).where(
                policy_documents.c.session_id == session_id)).mappings().first()
        if not row:
            return None
        return {"markdown": row["markdown"], "generated_at": row["generated_at"],
                "policy_type": row["policy_type"], "intake_hash": row["intake_hash"]}

    def is_complete(self, session_id: str) -> bool:
        with self.engine.begin() as conn:
            row = conn.execute(sa.select(intake_state.c.complete).where(
                intake_state.c.session_id == session_id)).first()
        return bool(row and row[0])

    # ---- writes (every change to a field clears intake_complete)
    def save_user_field(self, session_id: str, field: str, value: Any) -> None:
        with self.engine.begin() as conn:
            _lock_session(conn, session_id)
            status = conn.execute(sa.select(intake_fields.c.status).where(
                intake_fields.c.session_id == session_id, intake_fields.c.field == field)).scalar()
            if status == "pending":
                raise PendingField(field)
            _save_field(conn, session_id, field, value, "user", "confirmed", None, None)
            _clear_complete(conn, session_id)

    def replace_pending(self, session_id: str, source: str, values: Dict[str, Any]) -> None:
        """A new lookup/upload replaces everything that source gave before, unconfirmed."""
        with self.engine.begin() as conn:
            _lock_session(conn, session_id)
            conn.execute(sa.delete(intake_fields).where(
                intake_fields.c.session_id == session_id, intake_fields.c.source == source))
            for field, value in values.items():
                _save_field(conn, session_id, field, value, source, "pending", None, None)
            _clear_complete(conn, session_id)

    def confirm(self, session_id: str, version: str, confirm: Iterable[str],
                corrections: Dict[str, Any]) -> List[str]:
        """Confirm pending fields (corrections are already validated). All or nothing."""
        with self.engine.begin() as conn:
            _lock_session(conn, session_id)
            pending = {f: r for f, r in _fields(conn, session_id).items() if r["status"] == "pending"}
            if _version(pending) != version:
                raise VersionMismatch()
            wanted = list(dict.fromkeys([*confirm, *corrections]))
            not_pending = [f for f in wanted if f not in pending]
            if not_pending:
                raise NotPending(not_pending)
            now = time.time()
            for f in wanted:
                value = corrections.get(f, pending[f]["value"])
                _save_field(conn, session_id, f, value, pending[f]["source"], "confirmed", "user_api", now)
            _clear_complete(conn, session_id)
            return wanted

    def set_complete(self, session_id: str, complete: bool) -> None:
        with self.engine.begin() as conn:
            _upsert(conn, intake_state, dict(session_id=session_id, complete=bool(complete)),
                    ["session_id"], ["complete"])

    def _retries(self, conn, session_id: str) -> Dict[str, int]:
        row = conn.execute(sa.select(intake_state.c.retries).where(intake_state.c.session_id == session_id)).first()
        return dict(row[0]) if row and row[0] else {}

    def bump_retry(self, session_id: str, field: str) -> int:
        with self.engine.begin() as conn:
            _lock_session(conn, session_id)
            retries = self._retries(conn, session_id)
            retries[field] = retries.get(field, 0) + 1
            _upsert(conn, intake_state, dict(session_id=session_id, retries=retries), ["session_id"], ["retries"])
            return retries[field]

    def reset_retry(self, session_id: str, field: str) -> None:
        with self.engine.begin() as conn:
            _lock_session(conn, session_id)
            retries = self._retries(conn, session_id)
            if field in retries:
                retries.pop(field)
                _upsert(conn, intake_state, dict(session_id=session_id, retries=retries), ["session_id"], ["retries"])

    def delete(self, session_id: str) -> None:
        with self.engine.begin() as conn:
            for table in (intake_fields, intake_state, customer_messages, assistant_messages,
                          intake_problems, policy_documents):
                conn.execute(sa.delete(table).where(table.c.session_id == session_id))
