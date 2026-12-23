"""find a search document's row without scanning the whole index (SQLite)

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0025"
down_revision: str | None = "0024"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Record which full-text row holds each document that is already indexed.

    PostgreSQL keeps its documents in an ordinary table with a unique index, so it needs nothing.
    A new SQLite database already has the table: revision 0001 creates the current search index.
    """
    bind = op.get_bind()
    if bind.dialect.name != "sqlite":
        return
    bind.execute(
        sa.text(
            "CREATE TABLE IF NOT EXISTS search_documents ("
            " id INTEGER PRIMARY KEY, kind TEXT NOT NULL, ref_id TEXT NOT NULL,"
            " UNIQUE (kind, ref_id))"
        )
    )
    # Nothing ever enforced one row per document here. The newest is the one last written.
    bind.execute(
        sa.text(
            "INSERT INTO search_documents (id, kind, ref_id)"
            " SELECT max(rowid), kind, ref_id FROM search_index WHERE true GROUP BY kind, ref_id"
            " ON CONFLICT DO NOTHING"
        )
    )
    bind.execute(
        sa.text("DELETE FROM search_index WHERE rowid NOT IN (SELECT id FROM search_documents)")
    )


def downgrade() -> None:
    raise NotImplementedError("migrations are forward-only")
