"""sessions.deleted_at: undoable page deletion (G)

Revision ID: e5b8c2d9a310
Revises: c7e2f9a4b8d1
Create Date: 2027-01-06
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import octave.db.models.base

revision: str = "e5b8c2d9a310"
down_revision: str | None = "c7e2f9a4b8d1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "sessions",
        sa.Column("deleted_at", octave.db.models.base.UTCDateTime(), nullable=True),
    )
    op.create_index(
        "ix_sessions_deleted_at", "sessions", ["deleted_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_sessions_deleted_at", table_name="sessions")
    with op.batch_alter_table("sessions") as batch:
        batch.drop_column("deleted_at")
