"""automations: agent, runtime host, and target-conversation knobs

Revision ID: d45618e25466
Revises: f038edca7354
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d45618e25466"
down_revision: str | None = "f038edca7354"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("automations") as batch:
        batch.add_column(sa.Column("agent_id", sa.Text(), nullable=True))
        batch.add_column(
            sa.Column("runtime_host", sa.Text(), nullable=False,
                      server_default="local")
        )
        batch.add_column(sa.Column("target_session_id", sa.Text(), nullable=True))
        batch.create_foreign_key(
            "fk_automations_agents", "agents", ["agent_id"], ["id"],
            ondelete="SET NULL",
        )
        batch.create_foreign_key(
            "fk_automations_target_sessions", "sessions",
            ["target_session_id"], ["id"], ondelete="SET NULL",
        )


def downgrade() -> None:
    with op.batch_alter_table("automations") as batch:
        batch.drop_constraint("fk_automations_target_sessions", type_="foreignkey")
        batch.drop_constraint("fk_automations_agents", type_="foreignkey")
        batch.drop_column("target_session_id")
        batch.drop_column("runtime_host")
        batch.drop_column("agent_id")
