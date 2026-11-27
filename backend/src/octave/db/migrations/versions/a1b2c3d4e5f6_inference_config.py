"""inference config singleton table

Revision ID: a1b2c3d4e5f6
Revises: f2a6c8d0e4b7
Create Date: 2026-11-27
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

# Autogenerate renders the UTCDateTime TypeDecorator by qualified name.
import octave.db.models.base  # noqa: F401


revision: str = 'a1b2c3d4e5f6'
down_revision: str | None = 'f2a6c8d0e4b7'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'inference_config',
        sa.Column('id', sa.Text(), nullable=False),
        sa.Column('adapter', sa.Text(), nullable=False),
        sa.Column('base_url', sa.Text(), nullable=False),
        sa.Column('api_key', sa.Text(), nullable=False),
        sa.Column('default_model', sa.Text(), nullable=True),
        sa.Column('updated_at', octave.db.models.base.UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )


def downgrade() -> None:
    op.drop_table('inference_config')
