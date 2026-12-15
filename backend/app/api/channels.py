"""Post-MVP channels (17A-17D): SMS DLT templates, pasted replies, and inbound messages from
unknown senders."""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, CurrentWorkspace
from app.core.errors import AppError
from app.core.permissions import Authorized
from app.db.session import get_session
from app.models.organization_contact import OrganizationContact
from app.models.sms_template import SmsTemplate
from app.models.unmatched_inbound import UnmatchedInbound
from app.schemas.channels import (
    AssignInbound,
    PastedMessage,
    Recorded,
    SmsTemplateCreate,
    SmsTemplateRead,
    SmsTemplateUpdate,
    UnmatchedInboundRead,
)
from app.services import channel_inbound
from app.services.tenancy import get_scoped, scoped_select

router = APIRouter(tags=["channels"], dependencies=Authorized)
Session = Annotated[AsyncSession, Depends(get_session)]


@router.get("/sms/templates", response_model=list[SmsTemplateRead])
async def list_sms_templates(workspace: CurrentWorkspace, session: Session) -> list[SmsTemplate]:
    return list(
        await session.scalars(
            scoped_select(SmsTemplate, workspace.id).order_by(SmsTemplate.created_at)
        )
    )


def _check_registered(template: SmsTemplate) -> None:
    if template.status == "registered" and not template.dlt_template_id:
        raise AppError("dlt_id_required", "A registered template needs the DLT template id.", 422)


@router.post("/sms/templates", response_model=SmsTemplateRead, status_code=201)
async def create_sms_template(
    body: SmsTemplateCreate, workspace: CurrentWorkspace, session: Session
) -> SmsTemplate:
    template = SmsTemplate(workspace_id=workspace.id, **body.model_dump())
    _check_registered(template)
    session.add(template)
    await session.commit()
    return template


@router.patch("/sms/templates/{template_id}", response_model=SmsTemplateRead)
async def update_sms_template(
    template_id: uuid.UUID, body: SmsTemplateUpdate, workspace: CurrentWorkspace, session: Session
) -> SmsTemplate:
    template = await get_scoped(session, SmsTemplate, template_id, workspace.id)
    if template is None:
        raise AppError("not_found", "Template not found.", 404)
    for key, value in body.model_dump(exclude_unset=True).items():
        setattr(template, key, value)
    _check_registered(template)
    await session.commit()
    return template


@router.post("/communications/paste", response_model=Recorded, status_code=201)
async def paste_message(
    body: PastedMessage, workspace: CurrentWorkspace, user: CurrentUser, session: Session
) -> Recorded:
    """Record a reply the owner copied from LinkedIn or another place ClientOS cannot read; it is
    classified and qualified like any reply (17C)."""
    contact = await get_scoped(session, OrganizationContact, body.contact_id, workspace.id)
    if contact is None:
        raise AppError("contact_not_found", "Contact not found.", 404)
    recorded = await channel_inbound.record_pasted(
        session,
        contact,
        channel=body.channel,
        body=body.body,
        occurred_at=body.occurred_at,
        user_id=user.id,
    )
    await session.commit()
    await channel_inbound.publish(recorded)
    return Recorded(results=recorded.results, communication_log_ids=[g.id for g in recorded.logs])


@router.get("/communications/inbound", response_model=list[UnmatchedInboundRead])
async def list_unmatched_inbound(
    workspace: CurrentWorkspace, session: Session, include_resolved: bool = False
) -> list[UnmatchedInbound]:
    statement = scoped_select(UnmatchedInbound, workspace.id)
    if not include_resolved:
        statement = statement.where(UnmatchedInbound.resolved_at.is_(None))
    return list(
        await session.scalars(statement.order_by(UnmatchedInbound.received_at.desc()).limit(200))
    )


@router.post("/communications/inbound/{row_id}/assign", response_model=Recorded)
async def assign_unmatched_inbound(
    row_id: uuid.UUID, body: AssignInbound, workspace: CurrentWorkspace, session: Session
) -> Recorded:
    row = await get_scoped(session, UnmatchedInbound, row_id, workspace.id)
    contact = await get_scoped(session, OrganizationContact, body.contact_id, workspace.id)
    if row is None or contact is None:
        raise AppError("not_found", "Message or contact not found.", 404)
    recorded = await channel_inbound.assign_unmatched(session, row, contact)
    await session.commit()
    await channel_inbound.publish(recorded)
    return Recorded(results=recorded.results, communication_log_ids=[g.id for g in recorded.logs])
