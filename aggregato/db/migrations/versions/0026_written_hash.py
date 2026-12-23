"""remember which record each item was written from, so an unchanged one can be skipped

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0026"
down_revision: str | None = "0025"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Leave the column empty, so the next sync writes every item it sees once more."""
    # A nullable column is a plain ADD COLUMN on both dialects: no table rebuild.
    op.add_column("provider_items", sa.Column("written_hash", sa.String(length=64), nullable=True))


def downgrade() -> None:
    raise NotImplementedError("migrations are forward-only")
