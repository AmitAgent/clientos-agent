"""Voice calls (16B-16F): request, list, review and cancel calls; record DND scrub results; and
try a call script in the text simulator (16C) without telephony."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.voice.conversation import CallScript, simulate
from app.api.deps import CurrentUser, CurrentWorkspace
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.permissions import Authorized
from app.db.session import get_session
from app.models.call import Call, CallStatus
from app.models.campaign import Campaign
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.models.workspace import Workspace
from app.schemas.call import (
    CallCreate,
    CallDetail,
    CallPage,
    CallRead,
    DndUpdate,
    SimulateIn,
    SimulateOut,
    Turn,
)
from app.services import voice
from app.services.jobs import enqueue_job
from app.services.tenancy import get_scoped

router = APIRouter(tags=["calls"], dependencies=Authorized)
Session = Annotated[AsyncSession, Depends(get_session)]


async def _names(session: AsyncSession, calls: list[Call]) -> dict[str, dict[Any, Any]]:
    org_ids = {c.organization_id for c in calls}
    contact_ids = {c.contact_id for c in calls if c.contact_id}
    orgs: dict[Any, Any] = {}
    contacts: dict[Any, Any] = {}
    if org_ids:
        rows = await session.execute(
            select(Organization.id, Organization.name).where(Organization.id.in_(org_ids))
        )
        orgs = {row_id: name for row_id, name in rows}
    if contact_ids:
        rows = await session.execute(
            select(OrganizationContact.id, OrganizationContact.name).where(
                OrganizationContact.id.in_(contact_ids)
            )
        )
        contacts = {row_id: name for row_id, name in rows}
    return {"orgs": orgs, "contacts": contacts}


def _read(call: Call, names: dict[str, dict[Any, Any]], model: type[CallRead] = CallRead) -> Any:
    data = CallRead.model_validate(call).model_dump()
    data["organization_name"] = names["orgs"].get(call.organization_id)
    data["contact_name"] = names["contacts"].get(call.contact_id)
    if model is CallDetail:
        data.update(
            turns=voice.turns_of(call),
            recording_url=call.recording_url,
            recording_expires_at=call.recording_expires_at,
            communication_log_id=call.communication_log_id,
            state={k: v for k, v in (call.state or {}).items() if k != "human_text"},
        )
    return model.model_validate(data)


@router.get("/calls", response_model=CallPage)
async def list_calls(
    workspace: CurrentWorkspace,
    session: Session,
    status: str | None = None,
    organization_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CallPage:
    where = [Call.workspace_id == workspace.id]
    if status:
        where.append(Call.status == status)
    if organization_id:
        where.append(Call.organization_id == organization_id)
    total = await session.scalar(select(func.count()).select_from(Call).where(*where)) or 0
    rows = list(
        (
            await session.scalars(
                select(Call)
                .where(*where)
                .order_by(Call.created_at.desc())
                .offset(offset)
                .limit(limit)
            )
        ).all()
    )
    names = await _names(session, rows)
    return CallPage(items=[_read(c, names) for c in rows], total=total)


@router.get("/calls/{call_id}", response_model=CallDetail)
async def get_call(call_id: uuid.UUID, workspace: CurrentWorkspace, session: Session) -> Any:
    call = await get_scoped(session, Call, call_id, workspace.id)
    if call is None:
        raise AppError("not_found", "Call not found.", 404)
    return _read(call, await _names(session, [call]), CallDetail)


@router.post("/organizations/{org_id}/calls", response_model=CallDetail, status_code=201)
async def request_call(
    org_id: uuid.UUID,
    body: CallCreate,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
) -> Any:
    org = await get_scoped(session, Organization, org_id, workspace.id)
    contact = await get_scoped(session, OrganizationContact, body.contact_id, workspace.id)
    if org is None or contact is None or contact.organization_id != org.id:
        raise AppError("not_found", "Organization or contact not found.", 404)
    campaign = None
    if body.campaign_id:
        campaign = await get_scoped(session, Campaign, body.campaign_id, workspace.id)
        if campaign is None:
            raise AppError("not_found", "Campaign not found.", 404)
    call = await voice.request_call(
        session,
        org,
        contact,
        get_settings(),
        campaign=campaign,
        purpose=body.purpose,
        # The request's script, else the campaign's (16F).
        script=body.script.model_dump() if "script" in body.model_fields_set else None,
        user=user,
    )
    await session.commit()
    if call.status == CallStatus.QUEUED.value:
        await enqueue_job(session, workspace.id, voice.PLACE_CALL_JOB, {"call_id": str(call.id)})
    await session.refresh(call)
    return _read(call, await _names(session, [call]), CallDetail)


@router.post("/calls/{call_id}/cancel", response_model=CallDetail)
async def cancel_call(call_id: uuid.UUID, workspace: CurrentWorkspace, session: Session) -> Any:
    call = await get_scoped(session, Call, call_id, workspace.id)
    if call is None:
        raise AppError("not_found", "Call not found.", 404)
    if call.status != CallStatus.QUEUED.value:
        raise AppError(
            "not_cancellable",
            "Only a call that has not been dialled yet can be cancelled.",
            409,
        )
    call.status = CallStatus.CANCELLED.value
    await session.commit()
    return _read(call, await _names(session, [call]), CallDetail)


@router.put("/organizations/{org_id}/contacts/{contact_id}/dnd")
async def record_dnd(
    org_id: uuid.UUID,
    contact_id: uuid.UUID,
    body: DndUpdate,
    workspace: CurrentWorkspace,
    session: Session,
) -> dict[str, Any]:
    """Record the result of a Do Not Call scrub for the contact's number (16A V3)."""
    contact = await get_scoped(session, OrganizationContact, contact_id, workspace.id)
    if contact is None or contact.organization_id != org_id:
        raise AppError("not_found", "Contact not found.", 404)
    contact.dnd_status = body.status
    contact.dnd_checked_at = voice.now() if body.status != "unknown" else None
    await session.commit()
    return {"dnd_status": contact.dnd_status, "dnd_checked_at": contact.dnd_checked_at}


@router.post("/calls/simulate", response_model=SimulateOut)
async def simulate_call(
    body: SimulateIn, workspace: CurrentWorkspace, session: Session
) -> SimulateOut:
    """Play typed lines against the call script: nobody is called."""
    org = await get_scoped(session, Organization, body.organization_id, workspace.id)
    if org is None:
        raise AppError("not_found", "Organization not found.", 404)
    ws = await session.get(Workspace, workspace.id)
    assert ws is not None
    settings = get_settings()
    script = CallScript(
        business=ws.name,
        organization=org.name,
        purpose=body.script.purpose or voice.DEFAULT_PURPOSE,
        questions=tuple(body.script.questions)[:2],
        value=await voice.value_line(session, org),
        language=body.script.language,
        can_transfer=bool(settings.voice_transfer_number),
    )
    result = simulate(script, body.lines)
    return SimulateOut(
        turns=[Turn(speaker=s, text=t) for s, t in result.turns],
        tools=[{"tool": t.tool.value, "reason": t.reason} for t in result.tools],
        outcome=result.outcome,
    )
