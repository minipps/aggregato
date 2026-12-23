"""reopen identity questions that a full sync closed as if the operator had ignored them

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-23
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0024"
down_revision: str | None = "0023"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_QUEUE = sa.table(
    "resolution_queue",
    sa.column("id", sa.BigInteger()),
    sa.column("decided_at", sa.DateTime(timezone=True)),
    sa.column("decision", sa.String()),
)
_MERGE_LOG = sa.table(
    "merge_log",
    sa.column("id", sa.BigInteger()),
    sa.column("undone_at", sa.DateTime(timezone=True)),
    sa.column("snapshot", sa.JSON()),
)


def upgrade() -> None:
    """Reopen every ignored item that no decision in the merge log accounts for.

    Each operator decision, including an ignore, has always been logged with the queue row it
    decided. An ignored row without one was closed by the old full-sync sweep. Reopened items that
    have since been settled, or that repeat another, are closed again by the next sync.
    """
    bind = op.get_bind()
    log_ids = (
        bind.execute(sa.select(_MERGE_LOG.c.id).where(_MERGE_LOG.c.undone_at.is_(None)))
        .scalars()
        .all()
    )
    decided: set[int] = set()
    for log_id in log_ids:
        # One snapshot at a time: a merge's snapshot carries its items' full payloads.
        snapshot = bind.execute(
            sa.select(_MERGE_LOG.c.snapshot).where(_MERGE_LOG.c.id == log_id)
        ).scalar_one()
        decided.update(int(row["id"]) for row in snapshot.get("resolution_queue", []))
    ignored = bind.execute(
        sa.select(_QUEUE.c.id).where(_QUEUE.c.decision == "ignored")
    ).scalars()
    for queue_id in [item for item in ignored if item not in decided]:
        bind.execute(
            sa.update(_QUEUE)
            .where(_QUEUE.c.id == queue_id)
            .values(decided_at=None, decision=None)
        )


def downgrade() -> None:
    raise NotImplementedError("which items the old sweep closed is not retained")
