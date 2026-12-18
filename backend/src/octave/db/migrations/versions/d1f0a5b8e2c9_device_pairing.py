"""device pairing: dial-in runners + one-time pair codes

Revision ID: d1f0a5b8e2c9
Revises: c8a1d4e6f0b3
Create Date: 2026-12-18
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d1f0a5b8e2c9"
down_revision: str | None = "c8a1d4e6f0b3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    with op.batch_alter_table("pi_runners") as batch:
        batch.add_column(
            sa.Column(
                "kind", sa.Text(), nullable=False, server_default="dial",
                primary_key=False,
            )
        )
        batch.add_column(sa.Column("device_token_hash", sa.Text(), nullable=True))
        batch.add_column(sa.Column("user_id", sa.Text(), nullable=True))
        batch.add_column(
            sa.Column("last_seen_at", sa.Text(), nullable=True)
        )
    op.create_index(
        "ix_pi_runners_device_token_hash", "pi_runners", ["device_token_hash"]
    )
    op.create_table(
        "pairing_codes",
        sa.Column("code_hash", sa.Text(), primary_key=True),
        sa.Column("created_by", sa.Text(), nullable=False),
        sa.Column("created_at", sa.Text(), nullable=False),
        sa.Column("expires_at", sa.Text(), nullable=False),
        sa.Column("redeemed_at", sa.Text(), nullable=True),
        sa.Column("device_name", sa.Text(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("pairing_codes")
    op.drop_index(
        "ix_pi_runners_device_token_hash", table_name="pi_runners"
    )
    with op.batch_alter_table("pi_runners") as batch:
        batch.drop_column("last_seen_at")
        batch.drop_column("user_id")
        batch.drop_column("device_token_hash")
        batch.drop_column("kind")
