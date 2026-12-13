"""Communications API (8B): an organization's messages on every channel, and the workspace's
sending channels.

``GET /organizations/{id}/communications`` merges all channels in time order (newest first).
``/channels`` lists, adds and pauses sending channels; a paused channel sends nothing (8G).
``/communications/unmatched`` lists inbound mail no organization matched (9G).
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentWorkspace
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.permissions import Authorized
from app.db.session import get_session
from app.jobs.ingest_email import INGEST_EMAIL_JOB
from app.models.communication import CommunicationChannel
from app.models.email import UnmatchedEmail
from app.models.organization import Organization
from app.schemas.communication import (
    ChannelCreate,
    ChannelKind,
    ChannelRead,
    ChannelUpdate,
    CommunicationPage,
    CommunicationRead,
    UnmatchedEmailRead,
)
from app.services import communications
from app.services.jobs import enqueue_job
from app.services.tenancy import get_scoped, scoped_select

router = APIRouter(tags=["communications"], dependencies=Authorized)

Session = Annotated[AsyncSession, Depends(get_session)]


@router.get("/organizations/{org_id}/communications", response_model=CommunicationPage)
async def organization_communications(
    org_id: uuid.UUID,
    workspace: CurrentWorkspace,
    session: Session,
    channel: ChannelKind | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> CommunicationPage:
    org = await get_scoped(session, Organization, org_id, workspace.id)
    if org is None:
        raise AppError("organization_not_found", "Organization not found.", 404)
    rows, total = await communications.timeline(
        session, org, channel=channel, limit=limit, offset=offset
    )
    return CommunicationPage(
        items=[CommunicationRead.model_validate(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/channels", response_model=list[ChannelRead])
async def list_channels(workspace: CurrentWorkspace, session: Session) -> list[ChannelRead]:
    rows = await session.scalars(
        scoped_select(CommunicationChannel, workspace.id).order_by(
            CommunicationChannel.kind, CommunicationChannel.name
        )
    )
    return [ChannelRead.model_validate(r) for r in rows]


@router.post("/channels", response_model=ChannelRead, status_code=201)
async def add_channel(
    body: ChannelCreate, workspace: CurrentWorkspace, session: Session
) -> ChannelRead:
    row = CommunicationChannel(workspace_id=workspace.id, **body.model_dump())
    session.add(row)
    await session.commit()
    await session.refresh(row)
    return ChannelRead.model_validate(row)


@router.patch("/channels/{channel_id}", response_model=ChannelRead)
async def update_channel(
    channel_id: uuid.UUID, body: ChannelUpdate, workspace: CurrentWorkspace, session: Session
) -> ChannelRead:
    row = await get_scoped(session, CommunicationChannel, channel_id, workspace.id)
    if row is None:
        raise AppError("channel_not_found", "Channel not found.", 404)
    for key, value in body.model_dump(exclude_unset=True).items():
        if key in ("name", "status") and value is None:
            continue
        setattr(row, key, value)
    await session.commit()
    await session.refresh(row)
    return ChannelRead.model_validate(row)


# --- Inbound email (9G) -------------------------------------------------------------------------


@router.get("/communications/unmatched", response_model=list[UnmatchedEmailRead])
async def unmatched_emails(
    workspace: CurrentWorkspace,
    session: Session,
    include_resolved: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[UnmatchedEmailRead]:
    """Inbound mail to our addresses that matched no organization, newest first."""
    statement = scoped_select(UnmatchedEmail, workspace.id)
    if not include_resolved:
        statement = statement.where(UnmatchedEmail.resolved_at.is_(None))
    rows = await session.scalars(statement.order_by(UnmatchedEmail.received_at.desc()).limit(limit))
    return [UnmatchedEmailRead.model_validate(r) for r in rows]


@router.post("/communications/ingest", status_code=202)
async def ingest_mailpit(workspace: CurrentWorkspace, session: Session) -> dict[str, str]:
    """Development: read replies waiting in Mailpit (same as ``make mail-ingest``)."""
    if get_settings().app_env == "production":
        raise AppError("not_available", "Mailpit ingestion is for development only.", 404)
    job = await enqueue_job(session, workspace.id, INGEST_EMAIL_JOB, {"source": "mailpit"})
    return {"job_id": str(job.id)}
