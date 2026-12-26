"""Campaign API (8C): campaigns, their targets and eligibility.

Targets are added by organization ids or by the organization list's filters (plus lead stages);
``/targets/preview`` counts what the filters match first. Every target goes through the consent
gate (8A): blocked ones are ``skipped`` with the reason. Adding an organization that is already in
the campaign is refused (409 ``already_in_campaign`` when nothing new was added).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, CurrentWorkspace, audit_action
from app.core.errors import AppError
from app.core.permissions import Authorized
from app.db.session import get_session
from app.models.campaign import Campaign, CampaignTarget, TargetStatus
from app.models.message_draft import MessageDraft
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.schemas.campaign import (
    CampaignAction,
    CampaignCreate,
    CampaignRead,
    CampaignUpdate,
    Criteria,
    TargetPage,
    TargetRead,
    TargetsAdd,
    TargetsAdded,
    TargetsPreview,
)
from app.services import campaigns as service
from app.services.tenancy import scoped_select

router = APIRouter(prefix="/campaigns", tags=["campaigns"], dependencies=Authorized)

Session = Annotated[AsyncSession, Depends(get_session)]
TargetStatusName = Annotated[str | None, Query(max_length=20)]


def read_campaign(campaign: Campaign, counts: dict[str, int]) -> CampaignRead:
    return CampaignRead(
        id=campaign.id,
        name=campaign.name,
        description=campaign.description,
        channel=campaign.channel,
        product_key=campaign.product_key,
        status=campaign.status,
        language=campaign.language,
        daily_cap=campaign.daily_cap,
        window_start_hour=campaign.window_start_hour,
        window_end_hour=campaign.window_end_hour,
        criteria=campaign.criteria or {},
        voice_script=campaign.voice_script or {},
        started_at=campaign.started_at,
        paused_at=campaign.paused_at,
        completed_at=campaign.completed_at,
        pause_reason=campaign.pause_reason,
        complaint_count=campaign.complaint_count or 0,
        created_at=campaign.created_at,
        updated_at=campaign.updated_at,
        counts=counts,
        total_targets=sum(counts.values()),
    )


async def campaign_read(session: AsyncSession, campaign: Campaign) -> CampaignRead:
    await session.refresh(campaign)
    return read_campaign(campaign, (await service.counts(session, [campaign.id]))[campaign.id])


@router.get("", response_model=list[CampaignRead])
async def list_campaigns(
    workspace: CurrentWorkspace, session: Session, include_archived: bool = False
) -> list[CampaignRead]:
    statement = scoped_select(Campaign, workspace.id)
    if not include_archived:
        statement = statement.where(Campaign.status != "archived")
    rows = list(await session.scalars(statement.order_by(Campaign.created_at.desc())))
    counts = await service.counts(session, [c.id for c in rows])
    return [read_campaign(c, counts[c.id]) for c in rows]


@router.post("", response_model=CampaignRead, status_code=201)
async def create_campaign(
    body: CampaignCreate, user: CurrentUser, workspace: CurrentWorkspace, session: Session
) -> CampaignRead:
    campaign = Campaign(workspace_id=workspace.id, created_by_id=user.id, **body.model_dump())
    session.add(campaign)
    await session.commit()
    return await campaign_read(session, campaign)


@router.get("/{campaign_id}", response_model=CampaignRead)
async def get_campaign(
    campaign_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> CampaignRead:
    return await campaign_read(
        session, await service.get_campaign(session, workspace.id, campaign_id)
    )


@router.patch("/{campaign_id}", response_model=CampaignRead)
async def update_campaign(
    campaign_id: uuid.UUID, body: CampaignUpdate, workspace: CurrentWorkspace, session: Session
) -> CampaignRead:
    campaign = await service.get_campaign(session, workspace.id, campaign_id)
    service.require_editable(campaign)
    for key, value in body.model_dump(exclude_unset=True).items():
        if value is not None or key == "description":
            setattr(campaign, key, value)
    if campaign.window_end_hour <= campaign.window_start_hour:
        raise AppError("invalid_window", "The send window must end after it starts.", 422)
    await session.commit()
    return await campaign_read(session, campaign)


@router.post("/{campaign_id}/status", response_model=CampaignRead)
async def change_status(
    campaign_id: uuid.UUID,
    body: CampaignAction,
    request: Request,
    workspace: CurrentWorkspace,
    session: Session,
) -> CampaignRead:
    """activate (draft), pause (active), resume (paused), complete, archive."""
    campaign = await service.get_campaign(session, workspace.id, campaign_id)
    await service.change_status(session, campaign, body.action)
    await audit_action(
        request,
        session,
        "campaign.status",
        target_type="campaign",
        target_id=campaign.id,
        details={"action": body.action},
    )
    await session.commit()
    return await campaign_read(session, campaign)


@router.post("/{campaign_id}/targets/preview", response_model=TargetsPreview)
async def preview_targets(
    campaign_id: uuid.UUID, body: Criteria, workspace: CurrentWorkspace, session: Session
) -> TargetsPreview:
    """How many organizations the filters match, before adding them."""
    campaign = await service.get_campaign(session, workspace.id, campaign_id)
    criteria = service.clean_criteria(body.model_dump(exclude_none=True))
    statement = service.organizations_matching(workspace.id, criteria)
    matching = await session.scalar(statement.with_only_columns(func.count()).order_by(None)) or 0
    already = (
        await session.scalar(
            select(func.count())
            .select_from(CampaignTarget)
            .where(
                CampaignTarget.campaign_id == campaign.id,
                CampaignTarget.organization_id.in_(statement.with_only_columns(Organization.id)),
            )
        )
        or 0
    )
    sample = await session.scalars(
        statement.with_only_columns(Organization.name).order_by(Organization.name).limit(10)
    )
    return TargetsPreview(matching=matching, already_in_campaign=already, sample=list(sample))


@router.post("/{campaign_id}/targets", response_model=TargetsAdded)
async def add_targets(
    campaign_id: uuid.UUID,
    body: TargetsAdd,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> TargetsAdded:
    campaign = await service.get_campaign(session, workspace.id, campaign_id)
    result = await service.add_targets(
        session,
        campaign,
        organization_ids=body.organization_ids,
        criteria=body.criteria.model_dump(exclude_none=True) if body.criteria else None,
        user=user,
    )
    if result["added"] == 0 and result["already_in_campaign"] and body.organization_ids:
        raise AppError(
            "already_in_campaign", "These organizations are already in the campaign.", 409
        )
    await session.commit()
    return TargetsAdded(**result)


@router.post("/{campaign_id}/targets/recheck")
async def recheck_targets(
    campaign_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> dict[str, int]:
    """Run the consent gate again for pending and skipped targets."""
    campaign = await service.get_campaign(session, workspace.id, campaign_id)
    result = await service.recheck(session, campaign)
    await session.commit()
    return result


@router.get("/{campaign_id}/targets", response_model=TargetPage)
async def list_targets(
    campaign_id: uuid.UUID,
    workspace: CurrentWorkspace,
    session: Session,
    status: TargetStatusName = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> TargetPage:
    campaign = await service.get_campaign(session, workspace.id, campaign_id)
    statement = (
        select(CampaignTarget, Organization, OrganizationContact)
        .join(Organization, Organization.id == CampaignTarget.organization_id)
        .outerjoin(OrganizationContact, OrganizationContact.id == CampaignTarget.contact_id)
        .where(CampaignTarget.campaign_id == campaign.id)
    )
    if status:
        TargetStatus(status)
        statement = statement.where(CampaignTarget.status == status)
    total = (
        await session.scalar(
            statement.with_only_columns(func.count(CampaignTarget.id)).order_by(None)
        )
        or 0
    )
    rows = (
        await session.execute(
            statement.order_by(Organization.name, CampaignTarget.id).limit(limit).offset(offset)
        )
    ).all()
    drafts = {
        d.target_id: d
        for d in await session.scalars(
            select(MessageDraft).where(
                MessageDraft.target_id.in_([t.id for t, _, _ in rows]),
                MessageDraft.is_current.is_(True),
            )
        )
    }
    items = []
    for target, org, contact in rows:
        draft = drafts.get(target.id)
        address = None
        if contact is not None:
            address = contact.email if campaign.channel == "email" else contact.phone
        items.append(
            TargetRead(
                id=target.id,
                organization_id=org.id,
                organization_name=org.name,
                organization_city=org.city,
                contact_id=target.contact_id,
                contact_name=contact.name if contact else None,
                contact_address=address,
                status=target.status,
                skip_reason=target.skip_reason,
                blocks=target.blocks or [],
                checked_at=target.checked_at,
                sent_at=target.sent_at,
                draft_id=draft.id if draft else None,
                draft_status=draft.status if draft else None,
            )
        )
    return TargetPage(items=items, total=total, limit=limit, offset=offset)


@router.delete("/{campaign_id}/targets/{target_id}", status_code=204)
async def remove_target(
    campaign_id: uuid.UUID, target_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> Response:
    """Only targets not yet drafted (pending or skipped) can be removed."""
    campaign = await service.get_campaign(session, workspace.id, campaign_id)
    service.require_editable(campaign)
    target = await session.scalar(
        select(CampaignTarget).where(
            CampaignTarget.id == target_id, CampaignTarget.campaign_id == campaign.id
        )
    )
    if target is None:
        raise AppError("target_not_found", "Target not found.", 404)
    if target.status not in (TargetStatus.PENDING.value, TargetStatus.SKIPPED.value):
        raise AppError("target_in_use", "Only pending or skipped targets can be removed.", 409)
    await session.delete(target)
    await session.commit()
    return Response(status_code=204)
