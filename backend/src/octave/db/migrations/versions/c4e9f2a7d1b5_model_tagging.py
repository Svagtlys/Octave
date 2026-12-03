"""model tagging: tag-def registry table + model_tags column

Revision ID: c4e9f2a7d1b5
Revises: b4d7e2f9a1c3
Create Date: 2026-12-03
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

# Autogenerate renders the UTCDateTime TypeDecorator by qualified name.
import octave.db.models.base  # noqa: F401


revision: str = 'c4e9f2a7d1b5'
down_revision: str | None = 'b4d7e2f9a1c3'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'model_tag_defs',
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('created_at', octave.db.models.base.UTCDateTime(), nullable=False),
        sa.Column('updated_at', octave.db.models.base.UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint('name'),
    )
    op.add_column(
        'inference_config',
        sa.Column('model_tags', sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('inference_config', 'model_tags')
    op.drop_table('model_tag_defs')
