"""sessions: collaboration profile (ask me like I'm..)

Revision ID: 4d376d3b67ed
Revises: f6b0c9d2e4a7
Create Date: 2026-12-21 22:43:41.839688

"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa


revision: str = '4d376d3b67ed'
down_revision: str | None = 'f6b0c9d2e4a7'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "sessions",
        sa.Column("collab_profile", sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    # SQLite < 3.35 has no DROP COLUMN; batch_alter rebuilds (project
    # convention for every sessions-column rollback).
    with op.batch_alter_table("sessions") as batch_op:
        batch_op.drop_column("collab_profile")
