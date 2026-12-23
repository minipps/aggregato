"""index sync runs by time, for the history of all providers

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add one index; no row changes."""
    op.create_index(
        "ix_sync_runs_started_at_id", "sync_runs", [sa.text("started_at DESC"), sa.text("id DESC")]
    )


def downgrade() -> None:
    raise NotImplementedError("migrations are forward-only")
