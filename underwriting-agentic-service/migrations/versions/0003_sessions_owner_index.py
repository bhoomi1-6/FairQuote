"""index for listing one user's conversations

Revision ID: 0003
Revises: 0002
"""
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_index("ix_sessions_owner_created", "sessions", ["owner_id", "created_at"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_sessions_owner_created", table_name="sessions")
