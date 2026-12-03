"""mcp global config singleton table

Revision ID: b4d7e2f9a1c3
Revises: e3f7a1b9c4d6
Create Date: 2026-12-02
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

# Autogenerate renders the UTCDateTime TypeDecorator by qualified name.
import octave.db.models.base  # noqa: F401


revision: str = 'b4d7e2f9a1c3'
down_revision: str | None = 'e3f7a1b9c4d6'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'mcp_global_config',
        sa.Column('id', sa.Text(), nullable=False),
        sa.Column('transport', sa.Text(), nullable=False),
        sa.Column('request_timeout_seconds', sa.Float(), nullable=False),
        sa.Column('initialize_timeout_seconds', sa.Float(), nullable=False),
        sa.Column('restart_base_delay_seconds', sa.Float(), nullable=False),
        sa.Column('restart_max_delay_seconds', sa.Float(), nullable=False),
        sa.Column('restart_max_attempts', sa.Integer(), nullable=False),
        sa.Column('created_at', octave.db.models.base.UTCDateTime(), nullable=False),
        sa.Column('updated_at', octave.db.models.base.UTCDateTime(), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.CheckConstraint(
            "transport IN ('stdio', 'http')",
            name='ck_mcp_global_config_transport',
        ),
    )


def downgrade() -> None:
    op.drop_table('mcp_global_config')
