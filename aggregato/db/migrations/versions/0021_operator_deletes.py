"""keep operator deletions through resync

Revision ID: 0021
Revises: 0020
Create Date: 2026-12-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0021"
down_revision: str | None = "0020"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # A defaulted NOT NULL column is a plain ADD COLUMN on both dialects: no table rebuild, so
    # existing rows and their foreign keys stay in place and every one starts as not deleted.
    for table in ("entries", "opinions"):
        op.add_column(
            table,
            sa.Column("deleted_by_operator", sa.Boolean(), server_default=sa.false(), nullable=False),
        )


def downgrade() -> None:
    raise NotImplementedError("operator deletions are part of the forward-only archive")
