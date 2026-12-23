"""Capture invalid records while allowing the run to continue.

A single unparseable record in a ten-year history is the normal case, not the exceptional one — a
platform changes a field, an old row predates a convention, a title contains something nobody
expected. If that stops the run, the operator gets nothing and no diagnosis. So the record goes here
with **its payload**, the run continues, and ``items_failed`` counts it.

Storing the payload is the part that matters. Without it, "one record failed to convert" is an
unreproducible bug report; with it, a fixed provider can replay the stored payload without
requesting the record from the platform again.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncConnection

from aggregato.db.schema import ingest_failures
from aggregato.domain.enums import IngestStage
from aggregato.domain.models import FAILURE_ENVELOPE_VERSION


async def capture_failure(
    conn: AsyncConnection,
    *,
    provider_id: str,
    sync_run_id: int,
    stage: IngestStage,
    error: BaseException | str,
    raw_payload: dict[str, Any],
    now: datetime,
    native_id: str | None = None,
) -> int:
    """Record one failed record and return its id.

    Args:
        conn: Connection inside the writer's transaction.
        provider_id: Which provider produced the record.
        sync_run_id: The run it arrived in, so a burst of failures is attributable to one sync.
        stage: Where it died — ``fetch``, ``validate``, ``normalize``, or ``write``. This is what
            lets an operator tell a plugin bug from a host bug without reading a traceback.
        error: The exception or an explanatory message. Exceptions are rendered as
            ``ClassName: message``, because the class alone rarely says enough and the traceback is
            too much for a list view (it goes to the run's ``log_excerpt`` instead).
        raw_payload: The record verbatim, or the protocol's failure envelope. This is the replay
            source; a failure stored without it is barely worth storing.
        now: From the injected clock.
        native_id: The provider's native record identity. Child failures carry this inside the
            typed envelope because the dispatch boundary forwards that mapping.

    Returns:
        The new row's id.
    """
    native_id, raw_payload = _unpack_envelope(raw_payload, native_id)
    result = await conn.execute(
        ingest_failures.insert().values(
            provider_id=provider_id,
            sync_run_id=sync_run_id,
            native_id=native_id,
            raw_payload=raw_payload,
            error=_render(error),
            stage=str(stage),
            created_at=now,
        )
    )
    # inserted_primary_key is Optional in the general case (an INSERT..SELECT has none);
    # a single-row VALUES insert on a table with a surrogate key always has one.
    primary_key = result.inserted_primary_key
    assert primary_key is not None
    return int(primary_key[0])


def _render(error: BaseException | str) -> str:
    if isinstance(error, str):
        return error
    message = str(error)
    return f"{type(error).__name__}: {message}" if message else type(error).__name__


def _unpack_envelope(
    raw_payload: dict[str, Any], native_id: str | None
) -> tuple[str | None, dict[str, Any]]:
    """Extract protocol metadata without treating provider payload keys as identity."""
    if native_id is not None or raw_payload.get("envelope") != FAILURE_ENVELOPE_VERSION:
        return native_id, raw_payload
    envelope_native_id = raw_payload.get("native_id")
    envelope_payload = raw_payload.get("raw_payload")
    if (
        envelope_native_id is not None and not isinstance(envelope_native_id, str)
    ) or not isinstance(envelope_payload, dict):
        return native_id, raw_payload
    return envelope_native_id, dict(envelope_payload)
