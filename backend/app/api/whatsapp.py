"""WhatsApp templates (10B), template choice for drafts, and unmatched messages (10D).

* ``GET /whatsapp/templates``: the workspace's templates with status and cost note.
* ``POST /whatsapp/templates``: submit one for review (stored as pending until approved).
* ``POST /whatsapp/templates/sync``: queue a sync from the provider (``sync_whatsapp_templates``).
* ``PATCH /whatsapp/templates/{id}``: variable sources and cost note.
* ``GET /whatsapp/variables``: the variable sources a placeholder can use.
* ``POST /drafts/{id}/whatsapp-template``: send this draft as a template (or clear it); returns
  the filled values, the preview and anything that still blocks sending.
* ``GET /whatsapp/unmatched``: messages from numbers no contact has.
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, CurrentWorkspace
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.permissions import Authorized
from app.db.session import get_session
from app.jobs.sync_whatsapp_templates import SYNC_TEMPLATES_JOB
from app.models.whatsapp import UnmatchedWhatsApp, WhatsAppTemplate
from app.schemas.whatsapp import (
    TemplateChoice,
    TemplateFilled,
    TemplatePatch,
    TemplateRead,
    TemplateSubmit,
    UnmatchedWhatsAppRead,
)
from app.services import outreach, whatsapp_templates
from app.services.jobs import enqueue_job
from app.services.tenancy import get_scoped, scoped_select

router = APIRouter(tags=["whatsapp"], dependencies=Authorized)
Session = Annotated[AsyncSession, Depends(get_session)]


async def _template(
    session: AsyncSession, workspace_id: uuid.UUID, template_id: uuid.UUID
) -> WhatsAppTemplate:
    template = await get_scoped(session, WhatsAppTemplate, template_id, workspace_id)
    if template is None:
        raise AppError("template_not_found", "Template not found.", 404)
    return template


@router.get("/whatsapp/templates", response_model=list[TemplateRead])
async def list_templates(workspace: CurrentWorkspace, session: Session) -> list[WhatsAppTemplate]:
    return list(
        await session.scalars(
            scoped_select(WhatsAppTemplate, workspace.id).order_by(
                WhatsAppTemplate.name, WhatsAppTemplate.language
            )
        )
    )


@router.get("/whatsapp/variables")
async def variables() -> dict[str, str]:
    return whatsapp_templates.VARIABLE_SOURCES


@router.post("/whatsapp/templates", response_model=TemplateRead, status_code=201)
async def submit_template(
    body: TemplateSubmit, user: CurrentUser, workspace: CurrentWorkspace, session: Session
) -> WhatsAppTemplate:
    channel = await whatsapp_templates.whatsapp_channel(session, workspace.id, body.channel_id)
    row = await whatsapp_templates.submit(
        session,
        channel,
        get_settings(),
        name=body.name,
        language=body.language,
        category=body.category,
        body=body.body,
        variables=body.variables,
        examples=body.examples,
    )
    await session.commit()
    await session.refresh(row)
    return row


@router.post("/whatsapp/templates/sync", status_code=202)
async def sync_templates(
    workspace: CurrentWorkspace, session: Session, channel_id: uuid.UUID | None = None
) -> dict[str, Any]:
    channel = await whatsapp_templates.whatsapp_channel(session, workspace.id, channel_id)
    job = await enqueue_job(
        session, workspace.id, SYNC_TEMPLATES_JOB, {"channel_id": str(channel.id)}
    )
    return {"job_id": str(job.id)}


@router.patch("/whatsapp/templates/{template_id}", response_model=TemplateRead)
async def update_template(
    template_id: uuid.UUID, body: TemplatePatch, workspace: CurrentWorkspace, session: Session
) -> WhatsAppTemplate:
    template = await _template(session, workspace.id, template_id)
    if body.variables is not None:
        whatsapp_templates.check_template(
            template.name, template.body, body.variables, template.category
        )
        template.variables = body.variables
    if body.cost_note is not None:
        template.cost_note = body.cost_note.strip() or None
    await session.commit()
    await session.refresh(template)
    return template


@router.post("/drafts/{draft_id}/whatsapp-template", response_model=TemplateFilled)
async def choose_template(
    draft_id: uuid.UUID, body: TemplateChoice, workspace: CurrentWorkspace, session: Session
) -> TemplateFilled:
    draft = await outreach.get_draft(session, workspace.id, draft_id)
    template = (
        await _template(session, workspace.id, body.template_id) if body.template_id else None
    )
    filled = await whatsapp_templates.attach(session, draft, template, body.params)
    await session.commit()
    if template is None or filled is None:
        return TemplateFilled(template=None, params=[], preview=None, problems=[])
    await session.refresh(template)
    return TemplateFilled(
        template=TemplateRead.model_validate(template),
        params=filled.params,
        preview=filled.preview,
        problems=filled.problems,
    )


@router.get("/whatsapp/unmatched", response_model=list[UnmatchedWhatsAppRead])
async def unmatched(workspace: CurrentWorkspace, session: Session) -> list[UnmatchedWhatsApp]:
    return list(
        await session.scalars(
            scoped_select(UnmatchedWhatsApp, workspace.id)
            .where(UnmatchedWhatsApp.resolved_at.is_(None))
            .order_by(UnmatchedWhatsApp.received_at.desc())
            .limit(200)
        )
    )
