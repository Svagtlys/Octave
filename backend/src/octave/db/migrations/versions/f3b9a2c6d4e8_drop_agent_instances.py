"""drop agent_instances — the in-house roster table (ADR 0004)

Agent instance lifecycle belonged to the deleted orchestration layer; pi
tracks process state in memory (pi_bridge.supervisor), never in rows.
Drops the table; recreate on downgrade with the original DDL.

Revision ID: f3b9a2c6d4e8
Revises: e7b1c4d8a3f6
Create Date: 2026-12-17
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

# Autogenerate renders the UTCDateTime TypeDecorator by qualified name.
import octave.db.models.base  # noqa: F401


revision: str = 'f3b9a2c6d4e8'
down_revision: str | None = 'e7b1c4d8a3f6'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_table('agent_instances')


def downgrade() -> None:
    op.create_table('agent_instances',
    sa.Column('id', sa.Text(), nullable=False),
    sa.Column('agent_id', sa.Text(), nullable=False),
    sa.Column('session_id', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('created_at', octave.db.models.base.UTCDateTime(), nullable=False),
    sa.Column('updated_at', octave.db.models.base.UTCDateTime(), nullable=False),
    sa.ForeignKeyConstraint(['agent_id'], ['agents.id'], ondelete='RESTRICT'),
    sa.ForeignKeyConstraint(['session_id'], ['sessions.id'], ondelete='CASCADE'),
    sa.PrimaryKeyConstraint('id'),
    sa.UniqueConstraint('agent_id', 'session_id', name='uq_agent_instances_agent_session')
    )
