"""margin notes: session-scoped annotations (D5 desktop margin column)

Revision ID: c8d2f4a6b9e1
Revises: b6e41a9c7d23
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c8d2f4a6b9e1"
down_revision: str | None = "b6e41a9c7d23"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "margin_notes",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("session_id", sa.Text(), nullable=False),
        sa.Column("author_user_id", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False, server_default="note"),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("source_seq", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(
            ["author_user_id"], ["users.id"], ondelete="CASCADE"
        ),
    )
    op.create_index("ix_margin_notes_session", "margin_notes", ["session_id"])


def downgrade() -> None:
    op.drop_index("ix_margin_notes_session", table_name="margin_notes")
    op.drop_table("margin_notes")
