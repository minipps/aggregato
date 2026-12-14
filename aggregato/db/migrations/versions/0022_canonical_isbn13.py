"""store every ISBN as isbn13 so sources that label it differently resolve to one work

Revision ID: 0022
Revises: 0021
Create Date: 2026-12-14
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, datetime

import sqlalchemy as sa
from alembic import op

revision: str = "0022"
down_revision: str | None = "0021"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_UUID = sa.Uuid(as_uuid=True)
_EXTERNAL_IDS = sa.table(
    "external_ids",
    sa.column("id", sa.BigInteger()),
    sa.column("work_id", _UUID),
    sa.column("namespace", sa.String()),
    sa.column("value", sa.Text()),
)
_WORKS = sa.table(
    "works",
    sa.column("id", _UUID),
    sa.column("media_type", sa.String()),
    sa.column("title", sa.Text()),
    sa.column("release_year", sa.Integer()),
)
_PROVIDER_ITEMS = sa.table(
    "provider_items",
    sa.column("id", sa.BigInteger()),
    sa.column("provider_id", sa.String()),
    sa.column("work_id", _UUID),
)
_QUEUE = sa.table(
    "resolution_queue",
    sa.column("subject", sa.String()),
    sa.column("provider_id", sa.String()),
    sa.column("payload_ref", sa.BigInteger()),
    sa.column("candidates", sa.JSON()),
    sa.column("proposed", sa.JSON()),
    sa.column("created_at", sa.DateTime(timezone=True)),
    sa.column("suggestion_kind", sa.String()),
)


def upgrade() -> None:
    """Rewrite ``isbn``/``isbn10`` rows to ``isbn13``, never merging works on the operator's behalf.

    Three outcomes per legacy row:

    * the ISBN-13 is unclaimed: the row is rewritten in place;
    * the same work already holds that ISBN-13: the legacy row is redundant and is deleted;
    * a *different* work holds it: the two works are probably one book from two sources. The global
      ``(namespace, value)`` index forbids a second owner, and a migration must not merge, so the
      legacy row stays as it was and the pair goes to the resolution queue for the operator.
    """
    bind = op.get_bind()
    owners = {
        row.value: row.work_id
        for row in bind.execute(
            sa.select(_EXTERNAL_IDS.c.value, _EXTERNAL_IDS.c.work_id).where(
                _EXTERNAL_IDS.c.namespace == "isbn13"
            )
        )
    }
    legacy = bind.execute(
        sa.select(_EXTERNAL_IDS.c.id, _EXTERNAL_IDS.c.work_id, _EXTERNAL_IDS.c.value)
        .where(_EXTERNAL_IDS.c.namespace.in_(("isbn", "isbn10")))
        .order_by(_EXTERNAL_IDS.c.id)
    ).fetchall()
    conflicts: dict[object, set[object]] = {}
    for row in legacy:
        isbn13 = _to_isbn13(row.value)
        if isbn13 is None:
            # Written before checksums were enforced; leave it exactly as it was asserted.
            continue
        owner = owners.get(isbn13)
        if owner is None:
            bind.execute(
                sa.update(_EXTERNAL_IDS)
                .where(_EXTERNAL_IDS.c.id == row.id)
                .values(namespace="isbn13", value=isbn13)
            )
            owners[isbn13] = row.work_id
        elif owner == row.work_id:
            bind.execute(sa.delete(_EXTERNAL_IDS).where(_EXTERNAL_IDS.c.id == row.id))
        else:
            conflicts.setdefault(row.work_id, set()).add(owner)

    now = datetime.now(UTC)
    for work_id, candidates in conflicts.items():
        item = bind.execute(
            sa.select(_PROVIDER_ITEMS.c.id, _PROVIDER_ITEMS.c.provider_id)
            .where(_PROVIDER_ITEMS.c.work_id == work_id)
            .order_by(_PROVIDER_ITEMS.c.id)
            .limit(1)
        ).first()
        work = bind.execute(sa.select(_WORKS).where(_WORKS.c.id == work_id)).first()
        if item is None or work is None:
            # A queue decision acts on a provider item's work; without one there is nothing to
            # decide, and the work stays findable through its legacy identifier.
            continue
        bind.execute(
            _QUEUE.insert().values(
                subject="work",
                provider_id=item.provider_id,
                payload_ref=item.id,
                candidates=[
                    {"id": str(candidate), "reason": "same ISBN under a different label"}
                    for candidate in sorted(candidates, key=str)
                ],
                proposed={
                    "title": work.title,
                    "media_type": work.media_type,
                    "release_year": work.release_year,
                },
                created_at=now,
                suggestion_kind="shared_isbn",
            )
        )


def downgrade() -> None:
    raise NotImplementedError("the ISBN-10 a row was asserted under is not retained")


def _to_isbn13(value: str) -> str | None:
    """The ISBN-13 for a checksum-valid ISBN-10 or ISBN-13, else ``None``.

    Duplicated from ``aggregato.domain.identifiers`` on purpose: a migration must keep doing what
    it did when it was written, whatever later happens to application code.
    """
    text = value.replace("-", "").replace(" ", "").upper()
    if len(text) == 10 and text[:9].isdigit() and (text[9].isdigit() or text[9] == "X"):
        weighted = sum((10 - i) * (10 if c == "X" else int(c)) for i, c in enumerate(text))
        if weighted % 11:
            return None
        text = "978" + text[:9]
        return text + str(-sum((1 if i % 2 == 0 else 3) * int(c) for i, c in enumerate(text)) % 10)
    if len(text) == 13 and text.isdigit():
        check = -sum((1 if i % 2 == 0 else 3) * int(c) for i, c in enumerate(text[:12])) % 10
        return text if check == int(text[12]) else None
    return None
