"""sessions.agent_id: per-chat agent choice (issue #187)

Revision ID: d5a8c1e3f0b2
Revises: c4e9f2a7d1b5
Create Date: 2026-12-05

Batch mode: SQLite cannot ALTER TABLE ADD CONSTRAINT, so the FK rides a
table recreate. SET NULL keeps sessions alive when a definition is deleted;
the app-level 409 gate (serving agents) lives in the route.
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

# Autogenerate renders the UTCDateTime TypeDecorator by qualified name.
import octave.db.models.base  # noqa: F401


revision: str = 'd5a8c1e3f0b2'
down_revision: str | None = 'c4e9f2a7d1b5'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Named FK matching the ORM's ``name="fk_sessions_agents"`` — the schema
    # equivalence test compares constraint names.
    with op.batch_alter_table('sessions') as batch_op:
        batch_op.add_column(sa.Column('agent_id', sa.Text(), nullable=True))
        batch_op.create_foreign_key(
            'fk_sessions_agents',
            'agents',
            ['agent_id'],
            ['id'],
            ondelete='SET NULL',
        )
        batch_op.create_index('ix_sessions_agent', ['agent_id'])


def downgrade() -> None:
    with op.batch_alter_table('sessions') as batch_op:
        batch_op.drop_index('ix_sessions_agent')
        batch_op.drop_constraint('fk_sessions_agents', type_='foreignkey')
        batch_op.drop_column('agent_id')
