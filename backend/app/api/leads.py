"""Lead API (7B): the pipeline, one lead's timeline, manual moves, owners and notes.

Under ``/leads``, scoped to the caller's workspace, plus ``GET /organizations/{id}/lead`` for an
organization's active lead. Manual moves are checked by the stage matrix (``GET /leads/stages``);
an illegal move is 422 ``illegal_transition`` with a message naming the allowed stages. Every
change writes a timeline entry. Leads are also created and moved automatically by the hooks in
``services/leads.py``.
"""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, CurrentWorkspace
from app.core.errors import AppError
from app.core.permissions import Authorized
from app.db.session import get_session
from app.models.lead import Lead, LeadActivity
from app.models.organization import Organization
from app.models.user import User
from app.models.workspace import WorkspaceMember
from app.schemas.lead import (
    LeadActivityRead,
    LeadCreate,
    LeadOrganization,
    LeadPage,
    LeadRead,
    LeadUpdate,
    NoteCreate,
    OwnerRead,
    StageInfo,
    StageMove,
)
from app.services import leads as service
from app.services.lead_stages import LABELS, LeadStage, matrix, parse
from app.services.tenancy import get_scoped, scoped_select

router = APIRouter(prefix="/leads", tags=["leads"], dependencies=Authorized)
org_router = APIRouter(
    prefix="/organizations/{org_id}/lead", tags=["leads"], dependencies=Authorized
)

Session = Annotated[AsyncSession, Depends(get_session)]


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


async def _names(session: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    users = await session.scalars(select(User).where(User.id.in_(ids)))
    return {u.id: u.full_name or u.email for u in users}


def _read(lead: Lead, org: Organization, names: dict[uuid.UUID, str]) -> LeadRead:
    return LeadRead(
        id=lead.id,
        organization_id=lead.organization_id,
        organization=LeadOrganization(
            id=org.id, name=org.name, city=org.city, industry=org.industry, website=org.website
        ),
        stage=lead.stage,
        stage_label=LABELS[parse(lead.stage)],
        stage_reason=lead.stage_reason,
        stage_changed_at=lead.stage_changed_at,
        owner_id=lead.owner_id,
        owner_name=names.get(lead.owner_id) if lead.owner_id else None,
        source=lead.source,
        archived_at=lead.archived_at,
        created_at=lead.created_at,
        updated_at=lead.updated_at,
    )


async def read_lead(session: AsyncSession, lead: Lead) -> LeadRead:
    await session.refresh(lead)
    org = await session.get(Organization, lead.organization_id)
    assert org is not None
    names = await _names(session, {lead.owner_id} if lead.owner_id else set())
    return _read(lead, org, names)


async def get_lead(session: AsyncSession, workspace_id: uuid.UUID, lead_id: uuid.UUID) -> Lead:
    lead = await get_scoped(session, Lead, lead_id, workspace_id)
    if lead is None:
        raise AppError("lead_not_found", "Lead not found.", 404)
    return lead


@router.get("/stages", response_model=list[StageInfo])
async def stages() -> list[StageInfo]:
    """The eleven stages in pipeline order, with the moves allowed from each."""
    return [StageInfo.model_validate(s) for s in matrix()]


@router.get("/owners", response_model=list[OwnerRead])
async def owners(workspace: CurrentWorkspace, session: Session) -> list[OwnerRead]:
    """Workspace members a lead can be assigned to."""
    users = await session.scalars(
        select(User)
        .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
        .where(WorkspaceMember.workspace_id == workspace.id)
        .order_by(User.email)
    )
    return [OwnerRead(id=u.id, name=u.full_name or u.email, email=u.email) for u in users]


@router.get("", response_model=LeadPage)
async def list_leads(
    workspace: CurrentWorkspace,
    session: Session,
    stage: Annotated[list[str] | None, Query()] = None,
    owner_id: uuid.UUID | None = None,
    unassigned: bool = False,
    q: Annotated[str | None, Query(max_length=200)] = None,
    include_archived: bool = False,
    sort: Literal["stage_changed_at", "created_at", "name"] = "stage_changed_at",
    order: Literal["asc", "desc"] = "desc",
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> LeadPage:
    """Leads with their organization. ``stage`` may repeat; ``counts`` gives every stage's count
    under the other filters, for board columns."""
    base: Select = (
        scoped_select(Lead, workspace.id)
        .join(Organization, Organization.id == Lead.organization_id)
        .where(Organization.merged_into_id.is_(None))
    )
    if not include_archived:
        base = base.where(Lead.archived_at.is_(None), Organization.archived_at.is_(None))
    if unassigned:
        base = base.where(Lead.owner_id.is_(None))
    elif owner_id is not None:
        base = base.where(Lead.owner_id == owner_id)
    needle = (q or "").strip()
    if needle:
        base = base.where(
            or_(
                Organization.name.ilike(_like(needle), escape="\\"),
                Organization.city.ilike(_like(needle), escape="\\"),
            )
        )
    count_rows = await session.execute(
        base.with_only_columns(Lead.stage, func.count()).group_by(Lead.stage)
    )
    counts = {s.value: 0 for s in LeadStage}
    counts.update({row[0]: row[1] for row in count_rows})

    statement = base
    if stage:
        statement = statement.where(Lead.stage.in_([parse(s).value for s in stage]))
    total = await session.scalar(statement.with_only_columns(func.count()).order_by(None)) or 0
    column = {
        "stage_changed_at": Lead.stage_changed_at,
        "created_at": Lead.created_at,
        "name": Organization.name,
    }[sort]
    statement = statement.order_by(column.asc() if order == "asc" else column.desc(), Lead.id)
    rows = (
        await session.execute(
            statement.with_only_columns(Lead, Organization).limit(limit).offset(offset)
        )
    ).all()
    names = await _names(session, {lead.owner_id for lead, _ in rows if lead.owner_id})
    return LeadPage(
        items=[_read(lead, org, names) for lead, org in rows],
        total=total,
        limit=limit,
        offset=offset,
        counts=counts,
    )


@router.post("", response_model=LeadRead, status_code=201)
async def create_lead(
    body: LeadCreate, user: CurrentUser, workspace: CurrentWorkspace, session: Session
) -> LeadRead:
    """Start a lead for an organization that has none (409 ``lead_exists`` otherwise)."""
    org = await get_scoped(session, Organization, body.organization_id, workspace.id)
    if org is None:
        raise AppError("organization_not_found", "Organization not found.", 404)
    lead = await service.create_lead(
        session,
        org,
        stage=parse(body.stage).value,
        owner_id=body.owner_id or user.id,
        source=body.source or "manual",
        actor_id=user.id,
        reason=(body.reason or "").strip() or None,
    )
    await session.commit()
    return await read_lead(session, lead)


@router.get("/{lead_id}", response_model=LeadRead)
async def get_one(lead_id: uuid.UUID, workspace: CurrentWorkspace, session: Session) -> LeadRead:
    return await read_lead(session, await get_lead(session, workspace.id, lead_id))


@router.patch("/{lead_id}", response_model=LeadRead)
async def update_lead(
    lead_id: uuid.UUID,
    body: LeadUpdate,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> LeadRead:
    """Assign or unassign the owner (``owner_id: null``)."""
    lead = await get_lead(session, workspace.id, lead_id)
    if "owner_id" in body.model_fields_set:
        await service.set_owner(session, lead, body.owner_id, actor_id=user.id)
    await session.commit()
    return await read_lead(session, lead)


@router.post("/{lead_id}/stage", response_model=LeadRead)
async def move_stage(
    lead_id: uuid.UUID,
    body: StageMove,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> LeadRead:
    """Move the lead. 422 ``illegal_transition`` or ``reason_required`` with a message."""
    lead = await get_lead(session, workspace.id, lead_id)
    await service.move_stage(session, lead, body.stage, body.reason, actor_id=user.id)
    await session.commit()
    return await read_lead(session, lead)


@router.post("/{lead_id}/notes", response_model=LeadActivityRead, status_code=201)
async def add_note(
    lead_id: uuid.UUID,
    body: NoteCreate,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> LeadActivityRead:
    lead = await get_lead(session, workspace.id, lead_id)
    row = await service.add_note(session, lead, body.text, actor_id=user.id)
    await session.commit()
    await session.refresh(row)
    return (await _activities(session, [row]))[0]


async def _activities(session: AsyncSession, rows: list[LeadActivity]) -> list[LeadActivityRead]:
    names = await _names(session, {r.actor_id for r in rows if r.actor_id})
    return [
        LeadActivityRead(
            id=r.id,
            kind=r.kind,
            from_stage=r.from_stage,
            to_stage=r.to_stage,
            reason=r.reason,
            actor=r.actor,
            actor_id=r.actor_id,
            actor_name=names.get(r.actor_id) if r.actor_id else None,
            data=r.data or {},
            created_at=r.created_at,
        )
        for r in rows
    ]


@router.get("/{lead_id}/activities", response_model=list[LeadActivityRead])
async def activities(
    lead_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> list[LeadActivityRead]:
    """The timeline, newest first."""
    lead = await get_lead(session, workspace.id, lead_id)
    return await _activities(session, await service.timeline(session, lead))


@org_router.get("", response_model=LeadRead)
async def organization_lead(
    org_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> LeadRead:
    """The organization's active lead (404 ``lead_not_found`` when it has none)."""
    org = await get_scoped(session, Organization, org_id, workspace.id)
    if org is None:
        raise AppError("organization_not_found", "Organization not found.", 404)
    lead = await service.active_lead(session, workspace.id, org.id)
    if lead is None:
        raise AppError("lead_not_found", "This organization has no active lead.", 404)
    return await read_lead(session, lead)
