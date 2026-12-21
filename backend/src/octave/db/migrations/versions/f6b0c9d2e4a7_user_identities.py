"""user identities: OIDC SSO bindings (subject ↔ user)

Revision ID: f6b0c9d2e4a7
Revises: d9a3f5b7c1e4
Create Date: 2026-12-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

import octave.db.models.base

revision: str = "f6b0c9d2e4a7"
down_revision: str | None = "d9a3f5b7c1e4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "user_identities",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column(
            "provider", sa.Text(), nullable=False, server_default="authentik"
        ),
        sa.Column("subject", sa.Text(), nullable=False),
        sa.Column("email", sa.Text(), nullable=True),
        sa.Column(
            'created_at', octave.db.models.base.UTCDateTime(), nullable=False
        ),
        sa.Column(
            'last_login_at', octave.db.models.base.UTCDateTime(), nullable=True
        ),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "provider", "subject", name="uq_user_identities_provider_subject"
        ),
    )
    op.create_index(
        "ix_user_identities_user_id", "user_identities", ["user_id"]
    )


def downgrade() -> None:
    op.drop_index("ix_user_identities_user_id", table_name="user_identities")
    op.drop_table("user_identities")
