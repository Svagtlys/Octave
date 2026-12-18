"""pi runners table (Phase 2, ADR 0005)

Revision ID: a4c7e1f9b0d2
Revises: f3b9a2c6d4e8
Create Date: 2026-12-17
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

# Autogenerate renders the UTCDateTime TypeDecorator by qualified name.
import octave.db.models.base  # noqa: F401


revision: str = 'a4c7e1f9b0d2'
down_revision: str | None = 'f3b9a2c6d4e8'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('pi_runners',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('endpoint', sa.Text(), nullable=False),
    sa.Column('bearer_token', sa.Text(), nullable=False),
    sa.Column('enabled', sa.Boolean(), nullable=False),
    sa.Column('created_at', octave.db.models.base.UTCDateTime(), nullable=False),
    sa.Column('updated_at', octave.db.models.base.UTCDateTime(), nullable=False),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('name', name='uq_pi_runners_name')
    )


def downgrade() -> None:
    op.drop_table('pi_runners')
