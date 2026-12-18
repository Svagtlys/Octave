"""ingest_cursors table (Phase 3, P3-4 transcript ingest)

Revision ID: c8a1d4e6f0b3
Revises: a4c7e1f9b0d2
Create Date: 2026-12-18
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

# Autogenerate renders the UTCDateTime TypeDecorator by qualified name.
import octave.db.models.base  # noqa: F401


revision: str = 'c8a1d4e6f0b3'
down_revision: str | None = 'a4c7e1f9b0d2'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'ingest_cursors',
        sa.Column('id', sa.Text(), nullable=False),
        sa.Column('user_id', sa.Text(), nullable=False),
        sa.Column('session_path', sa.Text(), nullable=False),
        sa.Column('byte_offset', sa.Integer(), nullable=False),
        sa.Column('lines_emitted', sa.Integer(), nullable=False),
        sa.Column('updated_at', octave.db.models.base.UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('user_id', 'session_path', name='uq_ingest_cursor'),
    )


def downgrade() -> None:
    op.drop_table('ingest_cursors')
