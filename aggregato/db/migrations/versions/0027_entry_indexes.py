"""index a work's entries by time, and only live rows for the log

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0027"
down_revision: str | None = "0026"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


_LIVE = sa.text("deleted_at IS NULL")
_LIVE_WHOLE_WORK = sa.text("deleted_at IS NULL AND subject_ref IS NULL")


def upgrade() -> None:
    """Rebuild four indexes; no row changes."""
    # The new index also serves everything the one on the work alone did.
    op.create_index("ix_entries_work_id_logged_at", "entries", ["work_id", "logged_at"])
    op.drop_index("ix_entries_work_id", table_name="entries")

    # "Live" becomes the condition of these three instead of their leading columns, which SQLite
    # preferred over the work index even where that meant reading every entry.
    for column in ("logged_at", "ingested_at"):
        name = f"ix_entries_active_{column}_id"
        op.drop_index(name, table_name="entries")
        op.create_index(
            name,
            "entries",
            [sa.text(f"{column} DESC"), sa.text("id DESC")],
            sqlite_where=_LIVE_WHOLE_WORK,
            postgresql_where=_LIVE_WHOLE_WORK,
        )
    op.drop_index("ix_opinions_active_provider_item_rating", table_name="opinions")
    op.create_index(
        "ix_opinions_active_provider_item_rating",
        "opinions",
        ["provider_item_id", sa.text("rating_normalized DESC")],
        sqlite_where=_LIVE,
        postgresql_where=_LIVE,
    )


def downgrade() -> None:
    raise NotImplementedError("migrations are forward-only")
