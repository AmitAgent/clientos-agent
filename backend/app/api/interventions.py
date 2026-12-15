"""Human intervention API (12B-12G).

Interventions: the queue (``GET /interventions``), counts for the badge, one intervention with its
latest handover packet, and the owner's actions: acknowledge, take over (pauses the AI), resolve
(outcome, optional lead stage, optional resume) and dismiss; the packet can be rebuilt.

Notifications are per user: the caller's own, already due ones, newest first; mark one or all
read. Preferences: the caller's notification settings.

Demos: schedule one for an organization (moves the lead, resolves the intervention, sets a
reminder), list, edit or change status, and download the calendar file.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, CurrentWorkspace
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.permissions import Authorized
from app.db.session import get_session
from app.models.communication import ConversationSession
from app.models.demo import Demo, DemoStatus
from app.models.intervention import ACTIVE_STATUSES, HumanIntervention
from app.models.lead import Lead
from app.models.notification import Notification, NotificationPreference
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.schemas.intervention import (
    DemoCreate,
    DemoRead,
    DemoScheduled,
    DemoUpdate,
    DismissBody,
    InterventionAction,
    InterventionCounts,
    InterventionDetail,
    InterventionRead,
    NotificationList,
    NotificationRead,
    PacketRead,
    PreferencesRead,
    PreferencesUpdate,
    ResolveBody,
)
from app.services import demos, handover, interventions, notify
from app.services.tenancy import get_scoped, scoped_select

router = APIRouter(tags=["intervention"], dependencies=Authorized)

Session = Annotated[AsyncSession, Depends(get_session)]
URGENCY_ORDER = {"high": 0, "normal": 1, "low": 2}


async def _names(session: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    rows = await session.execute(
        select(Organization.id, Organization.name).where(Organization.id.in_(ids))
    )
    return {row.id: row.name for row in rows}


def _read(row: HumanIntervention, names: dict[uuid.UUID, str]) -> InterventionRead:
    return InterventionRead.model_validate(row).model_copy(
        update={"organization_name": names.get(row.organization_id)}
    )


async def _detail(session: AsyncSession, row: HumanIntervention) -> InterventionDetail:
    names = await _names(session, {row.organization_id})
    packet = await handover.latest_packet(session, row.id)
    conversation = (
        await session.get(ConversationSession, row.session_id) if row.session_id else None
    )
    lead = await session.scalar(
        select(Lead).where(Lead.organization_id == row.organization_id, Lead.archived_at.is_(None))
    )
    base = _read(row, names).model_dump()
    return InterventionDetail(
        **base,
        packet=PacketRead.model_validate(packet) if packet else None,
        ai_paused=bool(conversation and conversation.ai_paused),
        lead_stage=lead.stage if lead else None,
    )


@router.get("/interventions", response_model=list[InterventionRead])
async def list_interventions(
    workspace: CurrentWorkspace,
    session: Session,
    status: Annotated[
        str, Query(pattern="^(active|open|acknowledged|in_progress|resolved|dismissed|all)$")
    ] = "active",
    urgency: str | None = None,
    organization_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> list[InterventionRead]:
    statement = scoped_select(HumanIntervention, workspace.id)
    if status == "active":
        statement = statement.where(HumanIntervention.status.in_(ACTIVE_STATUSES))
    elif status != "all":
        statement = statement.where(HumanIntervention.status == status)
    if urgency:
        statement = statement.where(HumanIntervention.urgency == urgency)
    if organization_id:
        statement = statement.where(HumanIntervention.organization_id == organization_id)
    rows = list(
        await session.scalars(
            statement.order_by(HumanIntervention.last_triggered_at.desc()).limit(limit)
        )
    )
    if status == "active":
        rows.sort(key=lambda r: (URGENCY_ORDER.get(r.urgency, 1), -r.last_triggered_at.timestamp()))
    names = await _names(session, {r.organization_id for r in rows})
    return [_read(r, names) for r in rows]


@router.get("/interventions/counts", response_model=InterventionCounts)
async def intervention_counts(workspace: CurrentWorkspace, session: Session) -> InterventionCounts:
    rows = await session.execute(
        select(HumanIntervention.status, HumanIntervention.urgency, func.count())
        .where(
            HumanIntervention.workspace_id == workspace.id,
            HumanIntervention.status.in_(ACTIVE_STATUSES),
        )
        .group_by(HumanIntervention.status, HumanIntervention.urgency)
    )
    active = opened = high = 0
    for status, urgency, count in rows:
        active += count
        if status == "open":
            opened += count
        if urgency == "high":
            high += count
    return InterventionCounts(active=active, open=opened, high=high)


@router.get("/interventions/{intervention_id}", response_model=InterventionDetail)
async def get_intervention(
    intervention_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> InterventionDetail:
    row = await interventions.get(session, workspace.id, intervention_id)
    return await _detail(session, row)


@router.get("/interventions/{intervention_id}/packets", response_model=list[PacketRead])
async def packet_versions(
    intervention_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> list[PacketRead]:
    from app.models.intervention import HandoverPacket

    row = await interventions.get(session, workspace.id, intervention_id)
    packets = await session.scalars(
        select(HandoverPacket)
        .where(HandoverPacket.intervention_id == row.id)
        .order_by(HandoverPacket.version.desc())
    )
    return [PacketRead.model_validate(p) for p in packets]


@router.post("/interventions/{intervention_id}/packet", response_model=InterventionDetail)
async def rebuild_packet(
    intervention_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> InterventionDetail:
    from app.jobs.process_inbound import conversation_deps

    row = await interventions.get(session, workspace.id, intervention_id)
    await handover.build_packet(session, row, conversation_deps(), force=True)
    await session.commit()
    return await _detail(session, row)


async def _act(session: AsyncSession, row: HumanIntervention, lead: dict[str, Any] | None = None):
    await session.commit()
    await session.refresh(row)
    names = await _names(session, {row.organization_id})
    return InterventionAction(intervention=_read(row, names), lead=lead or {})


@router.post("/interventions/{intervention_id}/acknowledge", response_model=InterventionAction)
async def acknowledge(
    intervention_id: uuid.UUID, user: CurrentUser, workspace: CurrentWorkspace, session: Session
) -> InterventionAction:
    row = await interventions.get(session, workspace.id, intervention_id)
    await interventions.acknowledge(session, row, user)
    return await _act(session, row)


@router.post("/interventions/{intervention_id}/take-over", response_model=InterventionAction)
async def take_over(
    intervention_id: uuid.UUID, user: CurrentUser, workspace: CurrentWorkspace, session: Session
) -> InterventionAction:
    row = await interventions.get(session, workspace.id, intervention_id)
    await interventions.take_over(session, row, user)
    return await _act(session, row)


@router.post("/interventions/{intervention_id}/resolve", response_model=InterventionAction)
async def resolve(
    intervention_id: uuid.UUID,
    body: ResolveBody,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> InterventionAction:
    row = await interventions.get(session, workspace.id, intervention_id)
    moved = await interventions.resolve(
        session,
        row,
        user,
        outcome=body.outcome,
        note=body.note,
        lead_stage=body.lead_stage,
        resume_ai=body.resume_ai,
    )
    return await _act(session, row, moved)


@router.post("/interventions/{intervention_id}/dismiss", response_model=InterventionAction)
async def dismiss(
    intervention_id: uuid.UUID,
    body: DismissBody,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> InterventionAction:
    row = await interventions.get(session, workspace.id, intervention_id)
    await interventions.dismiss(session, row, user, body.note)
    return await _act(session, row)


# --- Notifications ------------------------------------------------------------------------------


def _mine(user_id: uuid.UUID, workspace_id: uuid.UUID):
    return (
        Notification.user_id == user_id,
        Notification.workspace_id == workspace_id,
        Notification.deliver_after <= notify.now(),
    )


@router.get("/notifications", response_model=NotificationList)
async def list_notifications(
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
    unread: bool = False,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> NotificationList:
    statement = select(Notification).where(*_mine(user.id, workspace.id))
    if unread:
        statement = statement.where(Notification.read_at.is_(None))
    rows = await session.scalars(
        statement.order_by(Notification.deliver_after.desc(), Notification.created_at.desc()).limit(
            limit
        )
    )
    count = await session.scalar(
        select(func.count())
        .select_from(Notification)
        .where(*_mine(user.id, workspace.id), Notification.read_at.is_(None))
    )
    return NotificationList(
        items=[NotificationRead.model_validate(r) for r in rows], unread=count or 0
    )


@router.post("/notifications/{notification_id}/read", response_model=NotificationRead)
async def read_notification(
    notification_id: uuid.UUID, user: CurrentUser, workspace: CurrentWorkspace, session: Session
) -> NotificationRead:
    row = await get_scoped(session, Notification, notification_id, workspace.id)
    if row is None or row.user_id != user.id:
        raise AppError("notification_not_found", "Notification not found.", 404)
    row.read_at = row.read_at or notify.now()
    await session.commit()
    await session.refresh(row)
    return NotificationRead.model_validate(row)


@router.post("/notifications/read-all", response_model=dict[str, int])
async def read_all(
    user: CurrentUser, workspace: CurrentWorkspace, session: Session
) -> dict[str, int]:
    result = await session.execute(
        update(Notification)
        .where(*_mine(user.id, workspace.id), Notification.read_at.is_(None))
        .values(read_at=notify.now())
    )
    await session.commit()
    return {"read": int(getattr(result, "rowcount", 0) or 0)}


@router.get("/notification-preferences", response_model=PreferencesRead)
async def get_preferences(user: CurrentUser, session: Session) -> PreferencesRead:
    return PreferencesRead.model_validate(await notify.preferences_for(session, user.id))


@router.put("/notification-preferences", response_model=PreferencesRead)
async def put_preferences(
    body: PreferencesUpdate, user: CurrentUser, session: Session
) -> PreferencesRead:
    row = await session.scalar(
        select(NotificationPreference).where(NotificationPreference.user_id == user.id)
    )
    if row is None:
        row = notify.default_preferences(user.id)
        session.add(row)
    for key, value in body.model_dump(exclude_unset=True).items():
        if value is None and key != "email_address":
            continue
        setattr(row, key, value)
    await session.commit()
    await session.refresh(row)
    return PreferencesRead.model_validate(row)


# --- Demos --------------------------------------------------------------------------------------


async def _demo_read(session: AsyncSession, demo: Demo) -> DemoRead:
    names = await _names(session, {demo.organization_id})
    return DemoRead.model_validate(demo).model_copy(
        update={"organization_name": names.get(demo.organization_id)}
    )


@router.post(
    "/organizations/{organization_id}/demos", response_model=DemoScheduled, status_code=201
)
async def schedule_demo(
    organization_id: uuid.UUID,
    body: DemoCreate,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> DemoScheduled:
    org = await get_scoped(session, Organization, organization_id, workspace.id)
    if org is None or org.merged_into_id is not None:
        raise AppError("organization_not_found", "Organization not found.", 404)
    demo, moved = await demos.schedule(
        session,
        org,
        user,
        scheduled_at=body.scheduled_at,
        duration_minutes=body.duration_minutes,
        mode=body.mode,
        location=body.location,
        notes=body.notes,
        contact_id=body.contact_id,
        intervention_id=body.intervention_id,
        settings=get_settings(),
    )
    await session.commit()
    await notify.flush_pending(session)
    await session.refresh(demo)
    return DemoScheduled(demo=await _demo_read(session, demo), lead=moved)


@router.get("/demos", response_model=list[DemoRead])
async def list_demos(
    workspace: CurrentWorkspace,
    session: Session,
    organization_id: uuid.UUID | None = None,
    upcoming: bool = False,
) -> list[DemoRead]:
    statement = scoped_select(Demo, workspace.id)
    if organization_id:
        statement = statement.where(Demo.organization_id == organization_id)
    if upcoming:
        statement = statement.where(
            Demo.status == DemoStatus.SCHEDULED.value, Demo.scheduled_at >= notify.now()
        )
        statement = statement.order_by(Demo.scheduled_at)
    else:
        statement = statement.order_by(Demo.scheduled_at.desc())
    rows = list(await session.scalars(statement.limit(200)))
    names = await _names(session, {r.organization_id for r in rows})
    return [
        DemoRead.model_validate(r).model_copy(
            update={"organization_name": names.get(r.organization_id)}
        )
        for r in rows
    ]


async def _demo(session: AsyncSession, workspace_id: uuid.UUID, demo_id: uuid.UUID) -> Demo:
    demo = await get_scoped(session, Demo, demo_id, workspace_id)
    if demo is None:
        raise AppError("demo_not_found", "Demo not found.", 404)
    return demo


@router.patch("/demos/{demo_id}", response_model=DemoRead)
async def update_demo(
    demo_id: uuid.UUID, body: DemoUpdate, workspace: CurrentWorkspace, session: Session
) -> DemoRead:
    demo = await _demo(session, workspace.id, demo_id)
    await demos.update(
        session, demo, changes=body.model_dump(exclude_unset=True), settings=get_settings()
    )
    await session.commit()
    await notify.flush_pending(session)
    await session.refresh(demo)
    return await _demo_read(session, demo)


@router.get("/demos/{demo_id}/ics")
async def demo_ics(demo_id: uuid.UUID, workspace: CurrentWorkspace, session: Session) -> Response:
    demo = await _demo(session, workspace.id, demo_id)
    org = await session.get(Organization, demo.organization_id)
    assert org is not None
    contact = await session.get(OrganizationContact, demo.contact_id) if demo.contact_id else None
    return Response(
        demos.ics(demo, org, contact),
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="demo-{demo.id}.ics"'},
    )
