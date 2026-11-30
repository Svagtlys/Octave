"""mcp tool tagging: tag-def registry table + tool_tags column

Revision ID: e3f7a1b9c4d6
Revises: a1b2c3d4e5f6
Create Date: 2026-11-30
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

# Autogenerate renders the UTCDateTime TypeDecorator by qualified name.
import octave.db.models.base  # noqa: F401


revision: str = 'e3f7a1b9c4d6'
down_revision: str | None = 'a1b2c3d4e5f6'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'mcp_tool_tag_defs',
        sa.Column('name', sa.Text(), nullable=False),
        sa.Column('description', sa.Text(), nullable=True),
        sa.Column('created_at', octave.db.models.base.UTCDateTime(), nullable=False),
        sa.Column('updated_at', octave.db.models.base.UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint('name'),
    )
    op.add_column(
        'mcp_servers',
        sa.Column('tool_tags', sa.JSON(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column('mcp_servers', 'tool_tags')
    op.drop_table('mcp_tool_tag_defs')
