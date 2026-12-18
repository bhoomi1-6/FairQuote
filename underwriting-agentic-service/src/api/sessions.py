"""Persistent session registry and memory-id derivation.

The registry (Postgres, or SQLite locally) records which customer owns which API session, so
ownership survives restarts. Conversation content lives in AgentCore Memory;
because the memory ids below are a pure function of (owner, session_id), a
restarted server rebuilds the agent and re-attaches to the same memory.
"""
import hashlib
import time
import uuid
from typing import Optional, Tuple

import sqlalchemy as sa

from src.db import engine as db
from src.db.tables import customer_messages, sessions


def is_valid_session_id(session_id: str) -> bool:
    try:
        return str(uuid.UUID(session_id)) == session_id.lower()
    except (ValueError, AttributeError, TypeError):
        return False


def memory_ids(session_id: str, owner_id: str) -> Tuple[str, str]:
    """Return (actor_id, memory_session_id) for AgentCore Memory.

    The owner is hashed (ids may only contain [A-Za-z0-9_-]); the session id is
    already a UUID. Different owners can therefore never share an actor id, and
    two sessions never share a memory session id.
    """
    actor_id = "u-" + hashlib.sha256(owner_id.encode("utf-8")).hexdigest()[:32]
    return actor_id, f"s-{session_id.lower()}"


class SessionStore:
    """Which customer owns which API session. Postgres in production, SQLite locally (see src/db/engine.py)."""

    def __init__(self, path: Optional[str] = None):
        self.engine = db.engine_for(path)
        db.ensure_schema(self.engine)

    def list_for_owner(self, owner_id: str, preview_chars: int = 120) -> list:
        """This user's conversations, newest first: id, start time, and the first thing they typed (None if nothing yet)."""
        first_message = (
            sa.select(customer_messages.c.text)
            .where(customer_messages.c.session_id == sessions.c.session_id)
            .order_by(customer_messages.c.id).limit(1).scalar_subquery()
        )
        with self.engine.begin() as conn:
            rows = conn.execute(
                sa.select(sessions.c.session_id, sessions.c.created_at, first_message.label("preview"))
                .where(sessions.c.owner_id == owner_id)
                .order_by(sessions.c.created_at.desc(), sessions.c.session_id)
            ).all()
        out = []
        for session_id, created_at, preview in rows:
            text = " ".join((preview or "").split())
            out.append({"session_id": session_id, "created_at": created_at,
                        "preview": (text[:preview_chars].rstrip() + "…") if len(text) > preview_chars else (text or None)})
        return out

    def create(self, session_id: str, owner_id: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(sa.insert(sessions).values(session_id=session_id, owner_id=owner_id,
                                                    created_at=time.time()))

    def owner(self, session_id: str) -> Optional[str]:
        with self.engine.begin() as conn:
            return conn.execute(sa.select(sessions.c.owner_id).where(sessions.c.session_id == session_id)).scalar()

    def delete(self, session_id: str, owner_id: str) -> bool:
        with self.engine.begin() as conn:
            result = conn.execute(sa.delete(sessions).where(
                sessions.c.session_id == session_id, sessions.c.owner_id == owner_id))
        return result.rowcount > 0

    def messages_since(self, owner_id: str, since: float) -> int:
        """How many messages this user has sent since `since` (epoch seconds), across their conversations."""
        with self.engine.begin() as conn:
            return conn.execute(
                sa.select(sa.func.count()).select_from(customer_messages.join(
                    sessions, sessions.c.session_id == customer_messages.c.session_id))
                .where(sessions.c.owner_id == owner_id, customer_messages.c.created_at >= since)).scalar() or 0

    def all_ids(self) -> list:
        with self.engine.begin() as conn:
            return [row[0] for row in conn.execute(sa.select(sessions.c.session_id))]

    def count(self) -> int:
        with self.engine.begin() as conn:
            return conn.execute(sa.select(sa.func.count()).select_from(sessions)).scalar()
