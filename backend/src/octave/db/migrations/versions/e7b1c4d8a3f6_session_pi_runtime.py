"""sessions pi-runtime columns (pi swap P1-5): pi_session_id, runtime_host

Revision ID: e7b1c4d8a3f6
Revises: d5a8c1e3f0b2
Create Date: 2026-12-17

Both columns are spawn metadata for the pi runtime (ADR 0004/0005):
``pi_session_id`` pre-nominates the pi session (defaults to the Octave id;
updated when pi re-IDs on fork/new_session), ``runtime_host`` routes the
transport (''local'' sandbox vs a runner name). NULL/''pi_session_id'' and
''local'' cover existing rows without backfill.
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

# Autogenerate renders the UTCDateTime TypeDecorator by qualified name.
import octave.db.models.base  # noqa: F401


revision: str = 'e7b1c4d8a3f6'
down_revision: str | None = 'd5a8c1e3f0b2'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table('sessions') as batch_op:
        batch_op.add_column(sa.Column('pi_session_id', sa.Text(), nullable=True))
        batch_op.add_column(
            sa.Column(
                'runtime_host',
                sa.Text(),
                nullable=False,
                server_default='local',
            )
        )


def downgrade() -> None:
    with op.batch_alter_table('sessions') as batch_op:
        batch_op.drop_column('runtime_host')
        batch_op.drop_column('pi_session_id')
