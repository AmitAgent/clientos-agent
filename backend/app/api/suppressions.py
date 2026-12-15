"""Suppression and consent API (8A).

``/suppressions`` lists, adds and removes do-not-contact records; ``POST /suppressions/check``
asks the consent gate about one organization, contact and channel (without a contact it picks
the organization's first contact that may be contacted). Removing a record needs a reason and is
logged; the record stays as history.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, or_
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, CurrentWorkspace, audit_action
from app.core.errors import AppError
from app.core.permissions import Authorized
from app.db.session import get_session
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.models.suppression_record import SuppressionRecord
from app.schemas.consent import (
    BlockRead,
    ConsentCheck,
    ConsentDecisionRead,
    IdentifierTypeName,
    SuppressionChannelName,
    SuppressionCreate,
    SuppressionPage,
    SuppressionRead,
    SuppressionRemove,
)
from app.services import consent
from app.services.tenancy import get_scoped, scoped_select

router = APIRouter(prefix="/suppressions", tags=["suppressions"], dependencies=Authorized)

Session = Annotated[AsyncSession, Depends(get_session)]


@router.get("", response_model=SuppressionPage)
async def list_suppressions(
    workspace: CurrentWorkspace,
    session: Session,
    channel: SuppressionChannelName | None = None,
    identifier_type: IdentifierTypeName | None = None,
    organization_id: uuid.UUID | None = None,
    q: Annotated[str | None, Query(max_length=320)] = None,
    include_removed: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> SuppressionPage:
    statement = scoped_select(SuppressionRecord, workspace.id)
    if not include_removed:
        statement = statement.where(SuppressionRecord.removed_at.is_(None))
    if channel:
        statement = statement.where(SuppressionRecord.channel == channel)
    if identifier_type:
        statement = statement.where(SuppressionRecord.identifier_type == identifier_type)
    if organization_id:
        statement = statement.where(SuppressionRecord.organization_id == organization_id)
    needle = (q or "").strip().lower()
    if needle:
        escaped = needle.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        statement = statement.where(
            or_(
                SuppressionRecord.value.ilike(f"%{escaped}%", escape="\\"),
                SuppressionRecord.reason.ilike(f"%{escaped}%", escape="\\"),
            )
        )
    total = await session.scalar(statement.with_only_columns(func.count()).order_by(None)) or 0
    rows = await session.scalars(
        statement.order_by(SuppressionRecord.created_at.desc(), SuppressionRecord.id)
        .limit(limit)
        .offset(offset)
    )
    return SuppressionPage(
        items=[SuppressionRead.model_validate(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.post("", response_model=SuppressionRead, status_code=201)
async def add_suppression(
    body: SuppressionCreate, user: CurrentUser, workspace: CurrentWorkspace, session: Session
) -> SuppressionRead:
    """Add a do-not-contact record. An identical active record is returned as it is (201 either
    way, so retries are safe)."""
    if body.organization_id is not None:
        org = await get_scoped(session, Organization, body.organization_id, workspace.id)
        if org is None:
            raise AppError("organization_not_found", "Organization not found.", 404)
    record, _ = await consent.add_suppression(
        session,
        workspace.id,
        identifier_type=body.identifier_type,
        value=body.value,
        reason=body.reason,
        channel=body.channel,
        organization_id=body.organization_id,
        user=user,
    )
    await session.commit()
    await session.refresh(record)
    return SuppressionRead.model_validate(record)


@router.post("/check", response_model=ConsentDecisionRead)
async def check(
    body: ConsentCheck, workspace: CurrentWorkspace, session: Session
) -> ConsentDecisionRead:
    org = await get_scoped(session, Organization, body.organization_id, workspace.id)
    if org is None:
        raise AppError("organization_not_found", "Organization not found.", 404)
    contact: OrganizationContact | None = None
    if body.contact_id is not None:
        contact = await get_scoped(session, OrganizationContact, body.contact_id, workspace.id)
        if contact is None:
            raise AppError("contact_not_found", "Contact not found.", 404)
        decision = await consent.can_contact(session, org, contact, body.channel)
    else:
        contact, decision = await consent.best_contact(session, org, body.channel)
    return read_decision(decision, contact)


def read_decision(
    decision: consent.ContactDecision, contact: OrganizationContact | None
) -> ConsentDecisionRead:
    return ConsentDecisionRead(
        channel=decision.channel,
        allowed=decision.allowed,
        address=decision.address,
        contact_id=contact.id if contact else None,
        blocks=[BlockRead(**b.as_dict()) for b in decision.blocks],
    )


@router.get("/{suppression_id}", response_model=SuppressionRead)
async def get_suppression(
    suppression_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> SuppressionRead:
    record = await get_scoped(session, SuppressionRecord, suppression_id, workspace.id)
    if record is None:
        raise AppError("suppression_not_found", "Suppression not found.", 404)
    return SuppressionRead.model_validate(record)


@router.post("/{suppression_id}/remove", response_model=SuppressionRead)
async def remove_suppression(
    suppression_id: uuid.UUID,
    body: SuppressionRemove,
    request: Request,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> SuppressionRead:
    record = await get_scoped(session, SuppressionRecord, suppression_id, workspace.id)
    if record is None:
        raise AppError("suppression_not_found", "Suppression not found.", 404)
    await consent.remove_suppression(session, record, user=user, reason=body.reason)
    await audit_action(
        request,
        session,
        "suppression.remove",
        target_type="suppression",
        target_id=record.id,
        details={"identifier_type": record.identifier_type, "reason": body.reason},
    )
    await session.commit()
    await session.refresh(record)
    return SuppressionRead.model_validate(record)
