"""Print a session's stored intake record: every field with its source and confirmation state.

Usage: python scripts/show_intake.py [session_id]     (no id: list sessions that have intake data)
Uses the same database as the app: DATABASE_URL (Postgres) from ../.env or the environment, else the local
SQLite file. Read-only.
"""
import os
import sys
import time

import sqlalchemy as sa
from dotenv import load_dotenv

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "..", ".env"))

from src.db.engine import engine_for  # noqa: E402
from src.db.tables import intake_fields, intake_state  # noqa: E402

engine = engine_for()
sid = sys.argv[1] if len(sys.argv) > 1 else None

with engine.connect() as conn:
    if sid is None:
        rows = conn.execute(
            sa.select(intake_fields.c.session_id, sa.func.count(), sa.func.max(intake_fields.c.updated_at))
            .group_by(intake_fields.c.session_id).order_by(sa.func.max(intake_fields.c.updated_at))).all()
        complete = dict(conn.execute(sa.select(intake_state.c.session_id, intake_state.c.complete)).all())
        for s, n, _ in rows:
            print(f"{s}  fields={n}  intake_complete={bool(complete.get(s))}")
        sys.exit()

    rows = conn.execute(sa.select(intake_fields).where(intake_fields.c.session_id == sid)
                        .order_by(intake_fields.c.updated_at)).mappings().all()
    state = conn.execute(sa.select(intake_state).where(intake_state.c.session_id == sid)).mappings().first()

fmt = lambda t: time.strftime("%H:%M:%S", time.localtime(t)) if t else "-"
print(f"{'field':26} {'value':16} {'source':9} {'status':10} {'confirmed_by':13} updated")
for r in rows:
    print(f"{r['field']:26} {r['value']!s:16} {r['source']:9} {r['status']:10} {r['confirmed_by'] or '-':13} {fmt(r['updated_at'])}")
print("intake_complete:", bool(state and state["complete"]), " retries:", state["retries"] if state else {})
