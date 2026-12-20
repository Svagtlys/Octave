"""notebook shelving: notebooks + stickies tables; sessions get shelf + pin

Revision ID: b6e41a9c7d23
Revises: d1f0a5b8e2c9
Create Date: 2026-12-29
"""

from collections.abc import Sequence
import uuid

import sqlalchemy as sa
from alembic import op

revision: str = "b6e41a9c7d23"
down_revision: str | None = "d1f0a5b8e2c9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "notebooks",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("created_by_user_id", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(
            ["created_by_user_id"], ["users.id"], ondelete="CASCADE"
        ),
    )
    op.create_index(
        "ix_notebooks_created_by_user", "notebooks", ["created_by_user_id"]
    )
    op.create_table(
        "stickies",
        sa.Column("id", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("source", sa.Text(), nullable=True),
        sa.Column("pos_x", sa.Integer(), nullable=True),
        sa.Column("pos_y", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("updated_at", sa.Text(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
    )
    op.create_index("ix_stickies_user", "stickies", ["user_id"])

    with op.batch_alter_table("sessions") as batch:
        batch.add_column(sa.Column("notebook_id", sa.Text(), nullable=True))
        batch.add_column(
            sa.Column("pinned", sa.Boolean(), nullable=False, server_default="0")
        )
        batch.create_foreign_key(
            "fk_sessions_notebooks", "notebooks", ["notebook_id"], ["id"],
            ondelete="SET NULL",
        )

    _backfill_default_notebooks()


def _backfill_default_notebooks() -> None:
    """One 'Loose pages' notebook per owner that has sessions; assign all."""
    conn = op.get_bind()
    owners = conn.execute(
        sa.text("SELECT DISTINCT created_by_user_id FROM sessions")
    ).scalars().all()
    for owner in owners:
        conn.execute(
            sa.text(
                "INSERT INTO notebooks (id, name, created_by_user_id, created_at,"
                " updated_at) VALUES (:id, 'Loose pages', :owner, :now, :now)"
            ),
            {
                "id": uuid.uuid4().hex,
                "owner": owner,
                "now": "2026-12-29T00:00:00+00:00",
            },
        )
        conn.execute(
            sa.text(
                "UPDATE sessions SET notebook_id = ("
                " SELECT id FROM notebooks WHERE created_by_user_id = :owner"
                " AND name = 'Loose pages')"
                " WHERE created_by_user_id = :owner AND notebook_id IS NULL"
            ),
            {"owner": owner},
        )


def downgrade() -> None:
    with op.batch_alter_table("sessions") as batch:
        batch.drop_constraint("fk_sessions_notebooks", type_="foreignkey")
        batch.drop_column("pinned")
        batch.drop_column("notebook_id")
    op.drop_index("ix_stickies_user", table_name="stickies")
    op.drop_table("stickies")
    op.drop_index("ix_notebooks_created_by_user", table_name="notebooks")
    op.drop_table("notebooks")
