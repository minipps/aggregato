"""record which item owns a work's canonical title, so shared works stop being renamed

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0023"
down_revision: str | None = "0022"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Identifier columns stay untyped: values are only copied between tables or compared, and that way
# each dialect's own representation passes straight through.
_WORKS = sa.table("works", sa.column("id"), sa.column("canonical_item_id", sa.BigInteger()))
_PROVIDER_ITEMS = sa.table(
    "provider_items", sa.column("id", sa.BigInteger()), sa.column("work_id")
)
_MERGE_LOG = sa.table(
    "merge_log",
    sa.column("id", sa.BigInteger()),
    sa.column("subject", sa.String()),
    sa.column("operation", sa.String()),
    sa.column("winner_id"),
    sa.column("loser_ids", sa.JSON()),
    sa.column("undone_at", sa.DateTime(timezone=True)),
    sa.column("snapshot", sa.JSON()),
)


def upgrade() -> None:
    """Give each work to the item that described it first.

    For a work the operator merged, "first" means before the merge: its earliest item today may
    have come from the retired side, and giving that one ownership would let the next resync
    replace the title the operator kept.
    """
    # A nullable column is a plain ADD COLUMN on both dialects: no table rebuild.
    op.add_column(
        "works",
        sa.Column(
            "canonical_item_id", sa.BigInteger().with_variant(sa.Integer(), "sqlite"), nullable=True
        ),
    )
    bind = op.get_bind()
    first_item = (
        sa.select(sa.func.min(_PROVIDER_ITEMS.c.id))
        .where(_PROVIDER_ITEMS.c.work_id == _WORKS.c.id)
        .scalar_subquery()
    )
    bind.execute(sa.update(_WORKS).values(canonical_item_id=first_item))

    merges = bind.execute(
        sa.select(_MERGE_LOG.c.id, _MERGE_LOG.c.winner_id, _MERGE_LOG.c.loser_ids)
        .where(
            _MERGE_LOG.c.subject == "work",
            _MERGE_LOG.c.operation == "merge",
            _MERGE_LOG.c.undone_at.is_(None),
        )
        .order_by(_MERGE_LOG.c.id)
    ).fetchall()
    settled = set()
    for merge in merges:
        # A queue decision that kept two works apart is logged as a merge with no losers. Of several
        # merges into one work, the first snapshot is the only one holding just its own items.
        if not merge.loser_ids or merge.winner_id in settled:
            continue
        settled.add(merge.winner_id)
        # One snapshot at a time: each carries its items' full payloads.
        snapshot = bind.execute(
            sa.select(_MERGE_LOG.c.snapshot).where(_MERGE_LOG.c.id == merge.id)
        ).scalar_one()
        own = [
            int(item["id"])
            for item in snapshot.get("provider_items", [])
            if _hex(item["work_id"]) == _hex(merge.winner_id)
        ]
        bind.execute(
            sa.update(_WORKS)
            .where(_WORKS.c.id == merge.winner_id)
            .values(canonical_item_id=min(own, default=None))
        )


def downgrade() -> None:
    raise NotImplementedError("title ownership is part of the forward-only archive")


def _hex(value: object) -> str:
    """One spelling for a UUID that a snapshot writes with dashes and SQLite stores without."""
    return str(value).replace("-", "")
