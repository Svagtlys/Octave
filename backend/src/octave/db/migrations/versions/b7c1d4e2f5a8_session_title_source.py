"""sessions.title_source: auto vs user titling

Tracks how a session's ``title`` was set so the automatic titler can tell a
user's chosen name (never overwritten) from its own staged output.

Revision ID: b7c1d4e2f5a8
Revises: e5b8c2d9a310
Create Date: 2027-01-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b7c1d4e2f5a8"
down_revision: str | None = "e5b8c2d9a310"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "sessions",
        sa.Column("title_source", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    with op.batch_alter_table("sessions") as batch:
        batch.drop_column("title_source")
