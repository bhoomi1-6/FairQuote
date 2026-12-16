"""lock the tables away from Supabase's public API

Revision ID: 0002
Revises: 0001

Supabase exposes every table in `public` through its REST API, using the public (anon / authenticated)
keys that ship in the browser. Row-level security with NO policies means those roles can read and write
nothing. The backend connects with the database owner role, which bypasses row-level security, so it is
unaffected. This is the second layer behind "only the backend talks to the database".

Postgres only; SQLite has no such thing and this does nothing there.
"""
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

TABLES = ("sessions", "intake_fields", "intake_state", "customer_messages", "assistant_messages",
          "intake_problems", "policy_documents", "alembic_version")


def _is_postgres() -> bool:
    return op.get_bind().dialect.name == "postgresql"


def upgrade() -> None:
    if not _is_postgres():
        return
    for table in TABLES:
        op.execute(f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY')
    # belt and braces: the API roles get no privileges either (they exist on Supabase, not on plain Postgres)
    op.execute("""
        DO $$
        DECLARE r text;
        BEGIN
          FOREACH r IN ARRAY ARRAY['anon', 'authenticated'] LOOP
            IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
              EXECUTE format('REVOKE ALL ON ALL TABLES IN SCHEMA %I FROM %I', current_schema(), r);
            END IF;
          END LOOP;
        END $$;
    """)


def downgrade() -> None:
    if not _is_postgres():
        return
    for table in TABLES:
        op.execute(f'ALTER TABLE "{table}" DISABLE ROW LEVEL SECURITY')
