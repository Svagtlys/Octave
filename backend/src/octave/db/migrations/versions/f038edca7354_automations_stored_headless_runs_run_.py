"""automations: stored headless runs + run history

Revision ID: f038edca7354
Revises: 4d376d3b67ed
Create Date: 2026-12-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f038edca7354"
down_revision: str | None = "4d376d3b67ed"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "automations",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("created_by_user_id", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("notebook_id", sa.Text(), nullable=True),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default="1"),
        sa.Column("max_wall_seconds", sa.Integer(), nullable=False, server_default="300"),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"], ondelete="RESTRICT"
        ),
        sa.ForeignKeyConstraint(
            ["notebook_id"], ["notebooks.id"],
            name="fk_automations_notebooks", ondelete="SET NULL",
        ),
        sa.UniqueConstraint(
            "created_by_user_id", "name", name="uq_automation_owner_name"
        ),
    )
    op.create_index(
        "ix_automations_owner", "automations", ["created_by_user_id"]
    )
    op.create_table(
        "automation_runs",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("automation_id", sa.Text(), nullable=False),
        sa.Column("session_id", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("trigger", sa.Text(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("started_at", sa.Text(), nullable=False),
        sa.Column("finished_at", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["automation_id"], ["automations.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["session_id"], ["sessions.id"],
            name="fk_automation_runs_sessions", ondelete="SET NULL",
        ),
        sa.CheckConstraint(
            "status IN ('running', 'completed', 'timeout', 'failed')",
            name="ck_automation_runs_status",
        ),
    )
    op.create_index(
        "ix_automation_runs_automation", "automation_runs", ["automation_id"]
    )
    # At most one live run per automation — the scheduler-safe stack guard.
    op.create_index(
        "uq_automation_runs_one_running",
        "automation_runs",
        ["automation_id"],
        unique=True,
        sqlite_where=sa.text("status = 'running'"),
    )


def downgrade() -> None:
    op.drop_index("uq_automation_runs_one_running", table_name="automation_runs")
    op.drop_index("ix_automation_runs_automation", table_name="automation_runs")
    op.drop_table("automation_runs")
    op.drop_index("ix_automations_owner", table_name="automations")
    op.drop_table("automations")
