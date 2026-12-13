"""Research claim API (3E): list a workspace's claims and review one."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, CurrentWorkspace
from app.core.errors import AppError
from app.core.permissions import Authorized
from app.db.session import get_session
from app.models.research_claim import ResearchClaim
from app.schemas.claims import ClaimPage, ClaimRead, ClaimStatusValue, ClaimUpdate
from app.services.claims import apply_review
from app.services.tenancy import get_scoped, scoped_select

router = APIRouter(prefix="/claims", tags=["claims"], dependencies=Authorized)

Session = Annotated[AsyncSession, Depends(get_session)]


@router.get("", response_model=ClaimPage)
async def list_claims(
    workspace: CurrentWorkspace,
    session: Session,
    subject_type: Annotated[str | None, Query(max_length=50)] = None,
    subject_id: uuid.UUID | None = None,
    status: Annotated[list[ClaimStatusValue] | None, Query()] = None,
    category: Annotated[str | None, Query(max_length=50)] = None,
    execution_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ClaimPage:
    statement = scoped_select(ResearchClaim, workspace.id)
    filters = (
        (ResearchClaim.subject_type, subject_type),
        (ResearchClaim.subject_id, subject_id),
        (ResearchClaim.category, category),
        (ResearchClaim.execution_id, execution_id),
    )
    for column, value in filters:
        if value is not None:
            statement = statement.where(column == value)
    if status:
        statement = statement.where(ResearchClaim.status.in_(status))

    total = await session.scalar(select(func.count()).select_from(statement.subquery()))
    rows = await session.scalars(
        statement.order_by(ResearchClaim.category, ResearchClaim.created_at, ResearchClaim.id)
        .limit(limit)
        .offset(offset)
    )
    return ClaimPage(
        items=[ClaimRead.model_validate(row) for row in rows],
        total=total or 0,
        limit=limit,
        offset=offset,
    )


@router.patch("/{claim_id}", response_model=ClaimRead)
async def review_claim(
    claim_id: uuid.UUID,
    body: ClaimUpdate,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> ClaimRead:
    claim = await get_scoped(session, ResearchClaim, claim_id, workspace.id)
    if claim is None:
        raise AppError("not_found", "Claim not found.", 404)
    apply_review(claim, body, user)
    await session.commit()
    await session.refresh(claim)
    return ClaimRead.model_validate(claim)
