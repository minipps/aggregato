"""Return per-provider status and health summaries.

The route follows the configured authentication policy. Provider status and failure counts are
operational details, so unauthenticated reads are available only when public read-only access is
enabled.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy import func, select
from starlette.requests import Request

from aggregato.api.deps import require_operator
from aggregato.db.engine import transaction
from aggregato.db.schema import ingest_failures, provider_state, providers, resolution_queue
from aggregato.domain.enums import ProviderStatus

router = APIRouter(tags=["operations"])


class ProviderHealth(BaseModel):
    """One provider's health, exactly the object ``contracts/openapi.yaml`` declares."""

    id: str
    status: ProviderStatus
    last_success_at: datetime | None
    consecutive_failures: int


class Health(BaseModel):
    """``status`` is ``degraded`` when any provider is, ``ok`` otherwise."""

    status: Literal["ok", "degraded"]
    providers: list[ProviderHealth]


@router.get("/health", response_model=Health)
async def health(request: Request) -> Health:
    """Report every registered provider's status, last success, and consecutive failure count.

    Inputs: none beyond authentication. A fresh install has no ``providers`` rows, which is not an
    error — it answers ``{"status": "ok", "providers": []}``. A provider without a
    ``provider_state`` row yet reports ``last_success_at: null`` and zero failures, so the
    left join is deliberate.

    Failure modes: 401 problem+json without credentials; database errors surface as a 500 problem
    detail.
    """
    stmt = (
        select(
            providers.c.id,
            providers.c.status,
            provider_state.c.last_success_at,
            provider_state.c.consecutive_failures,
        )
        .select_from(providers.outerjoin(provider_state))
        .order_by(providers.c.id)
    )
    async with transaction(request.app.state.engine) as conn:
        rows = (await conn.execute(stmt)).all()

    items = [
        ProviderHealth(
            id=row.id,
            status=ProviderStatus(row.status),
            last_success_at=row.last_success_at,
            consecutive_failures=row.consecutive_failures or 0,
        )
        for row in rows
    ]
    degraded = any(item.status is ProviderStatus.DEGRADED for item in items)
    return Health(status="degraded" if degraded else "ok", providers=items)


class Attention(BaseModel):
    """How many things wait for the operator, by where they are dealt with."""

    providers: int
    ingest_failures: int
    resolutions: int


@router.get("/attention", response_model=Attention, dependencies=[Depends(require_operator)])
async def attention(request: Request) -> Attention:
    """Count the providers that cannot sync, the records that failed, and the open match questions.

    A creator of the same name in another media family is only a suggestion, so it is not counted.

    Failure modes: 401 without credentials, 403 for a read-only one.
    """
    broken = [str(ProviderStatus.DEGRADED), str(ProviderStatus.MISCONFIGURED)]
    counts = select(
        select(func.count())
        .select_from(providers)
        .where(providers.c.enabled, providers.c.status.in_(broken))
        .scalar_subquery()
        .label("providers"),
        select(func.count())
        .select_from(ingest_failures)
        .where(ingest_failures.c.resolved_at.is_(None))
        .scalar_subquery()
        .label("ingest_failures"),
        select(func.count())
        .select_from(resolution_queue)
        .where(
            resolution_queue.c.decided_at.is_(None),
            resolution_queue.c.suggestion_kind.is_distinct_from("cross_family_name"),
        )
        .scalar_subquery()
        .label("resolutions"),
    )
    async with transaction(request.app.state.engine) as conn:
        row = (await conn.execute(counts)).one()
    return Attention(**row._mapping)
