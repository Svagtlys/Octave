"""session files: the page ledger (images/pdfs behind a page)

Revision ID: d9a3f5b7c1e4
Revises: c8d2f4a6b9e1
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d9a3f5b7c1e4"
down_revision: str | None = "c8d2f4a6b9e1"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "session_files",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("session_id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("mime", sa.Text(), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("storage_key", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False, server_default="upload"),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_session_files_session", "session_files", ["session_id"])
    op.create_index("ix_session_files_user", "session_files", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_session_files_user", table_name="session_files")
    op.drop_index("ix_session_files_session", table_name="session_files")
    op.drop_table("session_files")
