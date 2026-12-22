"""users.timezone: IANA zone for the date/time prompt injection (F)

Revision ID: c7e2f9a4b8d1
Revises: d45618e25466
Create Date: 2027-01-05
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c7e2f9a4b8d1"
down_revision: str | None = "d45618e25466"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("users", sa.Column("timezone", sa.Text(), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("users") as batch:
        batch.drop_column("timezone")
