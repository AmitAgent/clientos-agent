"""Conversations API (11A-11G): one inbox for every channel.

* ``GET /conversations``: the inbox, filtered by channel, status, needing attention, paused,
  organization or a search on the organization or contact name; newest activity first.
* ``GET /conversations/{id}``: the conversation with every message on every channel (oldest
  first, each with its classification), the summary and memory (11D), and its reply drafts.
* ``PATCH /conversations/{id}``: pause or resume the AI (paused: no AI message goes out, 8G).
* ``POST /conversations/{id}/attention/clear``: the owner has looked.
* ``POST /conversations/{id}/reply``: the owner's own message, approved and sent through
  dispatch (12F); the AI pause does not stop it.
* ``PATCH /classifications/{id}``: correct a label; a corrected opt-out or decline runs the
  decline handler (11C) again with the owner's label.
* ``POST /communications/unmatched/{kind}/{id}/assign``: put an unmatched email or WhatsApp
  message in a contact's conversation (11A).
* ``POST /communications/simulate``: outside production, record an inbound message as if a
  provider delivered it, to try the pipeline without a provider (11G).
"""

from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, CurrentWorkspace
from app.api.drafts import read_drafts
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.events import MESSAGE_RECEIVED, dispatcher
from app.core.permissions import Authorized
from app.db.session import get_session
from app.models.communication import (
    CommunicationLog,
    ConversationSession,
    Direction,
    SessionStatus,
)
from app.models.conversation import Label, MessageClassification
from app.models.lead import Lead
from app.models.message_draft import DraftOrigin, DraftStatus, MessageDraft, MessageKind
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.schemas.conversation import (
    ClassificationCorrection,
    ClassificationRead,
    ConversationDetail,
    ConversationPage,
    ConversationSummary,
    ConversationUpdate,
    HumanReply,
    InboundRecorded,
    LastMessage,
    MessageRead,
    SimulatedInbound,
    UnmatchedAssign,
)
from app.schemas.draft import QueueResult, SendDecisionRead
from app.schemas.whatsapp import AssistedTaskRead
from app.services import (
    communications,
    conversations,
    decline_handler,
    identity_resolution,
    notify,
    qualification,
)
from app.services.conversations import ConversationDeps
from app.services.dispatch import dispatch_message
from app.services.escalation_rules import rule_triggers
from app.services.replies import reply_sender
from app.services.tenancy import get_scoped, scoped_select

router = APIRouter(tags=["conversations"], dependencies=Authorized)

Session = Annotated[AsyncSession, Depends(get_session)]
OPEN_DRAFTS = (DraftStatus.PENDING_APPROVAL.value, DraftStatus.APPROVED.value)
MESSAGE_FIELDS = [f for f in MessageRead.model_fields if f != "classification"]


async def get_conversation(
    session: AsyncSession, workspace_id: uuid.UUID, conversation_id: uuid.UUID
) -> ConversationSession:
    row = await get_scoped(session, ConversationSession, conversation_id, workspace_id)
    if row is None:
        raise AppError("conversation_not_found", "Conversation not found.", 404)
    return row


async def summaries(
    session: AsyncSession, rows: list[ConversationSession]
) -> list[ConversationSummary]:
    if not rows:
        return []
    ids = [r.id for r in rows]
    orgs = dict(
        (
            await session.execute(
                select(Organization.id, Organization.name).where(
                    Organization.id.in_({r.organization_id for r in rows})
                )
            )
        ).all()
    )
    contact_ids = {r.contact_id for r in rows if r.contact_id}
    contacts = dict(
        (
            await session.execute(
                select(OrganizationContact.id, OrganizationContact.name).where(
                    OrganizationContact.id.in_(contact_ids)
                )
            )
        ).all()
        if contact_ids
        else []
    )
    lead_ids = {r.lead_id for r in rows if r.lead_id}
    stages = dict(
        (await session.execute(select(Lead.id, Lead.stage).where(Lead.id.in_(lead_ids)))).all()
        if lead_ids
        else []
    )
    last: dict[uuid.UUID, CommunicationLog] = {}
    for log in await session.scalars(
        select(CommunicationLog)
        .where(CommunicationLog.session_id.in_(ids))
        .ext(distinct_on(CommunicationLog.session_id))
        .order_by(
            CommunicationLog.session_id,
            CommunicationLog.occurred_at.desc(),
            CommunicationLog.created_at.desc(),
        )
    ):
        last[log.session_id] = log  # type: ignore[index]
    channels: dict[uuid.UUID, list[str]] = {}
    for session_id, channel in (
        await session.execute(
            select(CommunicationLog.session_id, CommunicationLog.channel)
            .where(CommunicationLog.session_id.in_(ids))
            .distinct()
        )
    ).all():
        if session_id is not None:
            channels.setdefault(session_id, []).append(channel)
    labels: dict[uuid.UUID, str] = {}
    for classification in await session.scalars(
        select(MessageClassification)
        .where(MessageClassification.session_id.in_(ids))
        .ext(distinct_on(MessageClassification.session_id))
        .order_by(MessageClassification.session_id, MessageClassification.created_at.desc())
    ):
        labels[classification.session_id] = classification.effective_label  # type: ignore[index]
    drafts = dict(
        (
            await session.execute(
                select(MessageDraft.session_id, func.count())
                .where(
                    MessageDraft.session_id.in_(ids),
                    MessageDraft.is_current.is_(True),
                    MessageDraft.status.in_(OPEN_DRAFTS),
                )
                .group_by(MessageDraft.session_id)
            )
        ).all()
    )
    found = []
    for r in rows:
        latest = last.get(r.id)
        found.append(
            ConversationSummary(
                id=r.id,
                organization_id=r.organization_id,
                organization_name=orgs.get(r.organization_id, ""),
                contact_id=r.contact_id,
                contact_name=contacts.get(r.contact_id) if r.contact_id else None,
                lead_id=r.lead_id,
                lead_stage=stages.get(r.lead_id) if r.lead_id else None,
                status=r.status,
                ai_paused=r.ai_paused,
                ai_paused_reason=r.ai_paused_reason,
                needs_attention=r.needs_attention,
                attention_reason=r.attention_reason,
                last_message_at=r.last_message_at,
                last_inbound_at=r.last_inbound_at,
                last_message=LastMessage(
                    direction=latest.direction,
                    channel=latest.channel,
                    status=latest.status,
                    preview=" ".join(latest.body.split())[:160],
                    occurred_at=latest.occurred_at,
                )
                if latest
                else None,
                last_label=labels.get(r.id),
                channels=sorted(channels.get(r.id, [])),
                pending_drafts=int(drafts.get(r.id, 0)),
                created_at=r.created_at,
            )
        )
    return found


@router.get("/conversations", response_model=ConversationPage)
async def list_conversations(
    workspace: CurrentWorkspace,
    session: Session,
    channel: Annotated[str | None, Query(max_length=20)] = None,
    status: Annotated[str | None, Query(max_length=20)] = None,
    attention: bool | None = None,
    paused: bool | None = None,
    has_drafts: bool | None = None,
    organization_id: uuid.UUID | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> ConversationPage:
    statement = scoped_select(ConversationSession, workspace.id).where(
        ConversationSession.last_message_at.is_not(None)
    )
    if status:
        SessionStatus(status)
        statement = statement.where(ConversationSession.status == status)
    if attention is not None:
        statement = statement.where(ConversationSession.needs_attention.is_(attention))
    if paused is not None:
        statement = statement.where(ConversationSession.ai_paused.is_(paused))
    if organization_id:
        statement = statement.where(ConversationSession.organization_id == organization_id)
    if channel:
        statement = statement.where(
            ConversationSession.id.in_(
                select(CommunicationLog.session_id).where(CommunicationLog.channel == channel)
            )
        )
    if has_drafts:
        statement = statement.where(
            ConversationSession.id.in_(
                select(MessageDraft.session_id).where(
                    MessageDraft.is_current.is_(True), MessageDraft.status.in_(OPEN_DRAFTS)
                )
            )
        )
    if q and q.strip():
        pattern = f"%{q.strip()}%"
        statement = statement.where(
            or_(
                ConversationSession.organization_id.in_(
                    select(Organization.id).where(Organization.name.ilike(pattern))
                ),
                ConversationSession.contact_id.in_(
                    select(OrganizationContact.id).where(
                        or_(
                            OrganizationContact.name.ilike(pattern),
                            OrganizationContact.email.ilike(pattern),
                            OrganizationContact.phone.ilike(pattern),
                        )
                    )
                ),
            )
        )
    total = await session.scalar(statement.with_only_columns(func.count()).order_by(None)) or 0
    rows = list(
        await session.scalars(
            statement.order_by(
                ConversationSession.needs_attention.desc(),
                ConversationSession.last_message_at.desc(),
                ConversationSession.id,
            )
            .limit(limit)
            .offset(offset)
        )
    )
    return ConversationPage(
        items=await summaries(session, rows), total=total, limit=limit, offset=offset
    )


async def detail(session: AsyncSession, row: ConversationSession) -> ConversationDetail:
    await session.refresh(row)
    summary = (await summaries(session, [row]))[0]
    logs = await identity_resolution.conversation_messages(session, row)
    classifications = {
        c.communication_log_id: c
        for c in await session.scalars(
            select(MessageClassification).where(MessageClassification.session_id == row.id)
        )
    }
    drafts = list(
        await session.scalars(
            select(MessageDraft)
            .where(MessageDraft.session_id == row.id, MessageDraft.is_current.is_(True))
            .order_by(MessageDraft.created_at.desc())
            .limit(20)
        )
    )
    contact = await session.get(OrganizationContact, row.contact_id) if row.contact_id else None
    messages = []
    for log in logs:
        found = classifications.get(log.id)
        messages.append(
            MessageRead.model_validate(
                {
                    **{
                        f: getattr(log, f)
                        for f in MessageRead.model_fields
                        if f != "classification"
                    },
                    "classification": ClassificationRead.model_validate(found) if found else None,
                }
            )
        )
    return ConversationDetail(
        **summary.model_dump(),
        summary=row.summary,
        memory=row.memory or {},
        summarized_messages=row.summarized_messages,
        contact_email=contact.email if contact else None,
        contact_phone=contact.phone if contact else None,
        messages=messages,
        drafts=await read_drafts(session, drafts),
    )


@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
async def read_conversation(
    conversation_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> ConversationDetail:
    return await detail(session, await get_conversation(session, workspace.id, conversation_id))


@router.patch("/conversations/{conversation_id}", response_model=ConversationDetail)
async def update_conversation(
    conversation_id: uuid.UUID,
    body: ConversationUpdate,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> ConversationDetail:
    row = await get_conversation(session, workspace.id, conversation_id)
    if body.ai_paused:
        who = user.full_name or user.email
        await conversations.pause(session, row, body.reason or f"Paused by {who}.")
    else:
        await conversations.resume(session, row)
    await session.commit()
    return await detail(session, row)


@router.post("/conversations/{conversation_id}/attention/clear", response_model=ConversationDetail)
async def clear_attention(
    conversation_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> ConversationDetail:
    row = await get_conversation(session, workspace.id, conversation_id)
    await conversations.clear_attention(session, row)
    await session.commit()
    return await detail(session, row)


async def human_reply(
    session: AsyncSession,
    row: ConversationSession,
    body: HumanReply,
    user: Any,
) -> QueueResult | MessageDraft:
    """The owner's message as an approved draft; sent through dispatch when ``send``."""
    channel: str | None = body.channel
    latest = await session.scalar(
        select(CommunicationLog)
        .where(
            CommunicationLog.session_id == row.id,
            CommunicationLog.direction == Direction.INBOUND.value,
        )
        .order_by(CommunicationLog.occurred_at.desc())
        .limit(1)
    )
    if channel is None:
        channel = latest.channel if latest and latest.channel in ("email", "whatsapp") else "email"
    settings = get_settings()
    _, company = await reply_sender(session, row.workspace_id, channel, settings)
    subject = None
    if channel == "email":
        subject = (body.subject or "").strip() or (
            f"Re: {latest.subject}" if latest and latest.subject else f"Re: {company}"
        )
    draft = MessageDraft(
        workspace_id=row.workspace_id,
        organization_id=row.organization_id,
        contact_id=row.contact_id,
        channel=channel,
        kind=MessageKind.REPLY.value,
        status=DraftStatus.APPROVED.value if body.send else DraftStatus.PENDING_APPROVAL.value,
        subject=subject,
        body=body.body.strip(),
        lint={"company": company, "reply": True, "violations": [], "blocking": 0},
        session_id=row.id,
        reply_to_log_id=latest.id if latest else None,
        origin=DraftOrigin.HUMAN.value,
        created_by_id=user.id,
        approved_by_id=user.id if body.send else None,
        approved_at=communications.now() if body.send else None,
    )
    session.add(draft)
    await session.flush()
    if not body.send:
        await session.commit()
        return draft
    result = await dispatch_message(session, draft, settings, actor=user)
    await session.commit()
    await session.refresh(result.decision)
    if result.task is not None:
        await session.refresh(result.task)
    return QueueResult(
        draft=(await read_drafts(session, [draft]))[0],
        outcome=result.outcome,
        decision=SendDecisionRead.model_validate(result.decision),
        task=AssistedTaskRead.model_validate(result.task) if result.task else None,
    )


@router.post("/conversations/{conversation_id}/reply", response_model=QueueResult | None)
async def reply(
    conversation_id: uuid.UUID,
    body: HumanReply,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> QueueResult | None:
    row = await get_conversation(session, workspace.id, conversation_id)
    if row.contact_id is None:
        raise AppError("no_contact", "This conversation has no contact to write to.", 409)
    found = await human_reply(session, row, body, user)
    return found if isinstance(found, QueueResult) else None


@router.patch("/classifications/{classification_id}", response_model=ClassificationRead)
async def correct_classification(
    classification_id: uuid.UUID,
    body: ClassificationCorrection,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> ClassificationRead:
    row = await get_scoped(session, MessageClassification, classification_id, workspace.id)
    if row is None:
        raise AppError("classification_not_found", "Classification not found.", 404)
    try:
        label = Label(body.label)
    except ValueError:
        raise AppError("invalid_label", f"Label must be one of: {', '.join(Label)}.", 422) from None
    previous = row.effective_label
    row.corrected_label = label.value
    row.corrected_by_id = user.id
    row.corrected_at = communications.now()
    actions = list(row.actions or [])
    actions.append({"step": "corrected", "from": previous, "to": label.value})
    if label in (Label.OPT_OUT, Label.NOT_INTERESTED) and label != previous:
        log = await session.get(CommunicationLog, row.communication_log_id)
        conversation = (
            await session.get(ConversationSession, row.session_id) if row.session_id else None
        )
        if log is not None and conversation is not None:
            actions.append(await decline_handler.handle(session, conversation, log, row))
    elif label != previous and rule_triggers(label.value, ""):
        # Corrected to a label the owner must handle (12A): escalate by the rules.
        log = await session.get(CommunicationLog, row.communication_log_id)
        conversation = (
            await session.get(ConversationSession, row.session_id) if row.session_id else None
        )
        if log is not None and conversation is not None:
            found = await qualification.after_classification(
                session,
                conversation,
                log,
                row,
                ConversationDeps(settings=get_settings(), llm=None, knowledge=None),
            )
            if found:
                actions.append(found)
    row.actions = actions
    await session.commit()
    await notify.flush_pending(session)
    await session.refresh(row)
    return ClassificationRead.model_validate(row)


@router.post(
    "/communications/unmatched/{kind}/{row_id}/assign",
    response_model=InboundRecorded,
    status_code=201,
)
async def assign_unmatched(
    kind: str,
    row_id: uuid.UUID,
    body: UnmatchedAssign,
    workspace: CurrentWorkspace,
    session: Session,
) -> InboundRecorded:
    assigned = await identity_resolution.assign_unmatched(
        session, workspace.id, kind, row_id, body.contact_id
    )
    await session.commit()
    await dispatcher.publish(MESSAGE_RECEIVED, assigned.event)
    return InboundRecorded(communication_log_id=assigned.log.id, session_id=assigned.log.session_id)


@router.post("/communications/simulate", response_model=InboundRecorded, status_code=201)
async def simulate_inbound(
    body: SimulatedInbound, workspace: CurrentWorkspace, session: Session
) -> InboundRecorded:
    if get_settings().app_env == "production":
        raise AppError("not_available", "Simulated messages are off in production.", 404)
    contact = await get_scoped(session, OrganizationContact, body.contact_id, workspace.id)
    if contact is None:
        raise AppError("contact_not_found", "Contact not found.", 404)
    org = await session.get(Organization, contact.organization_id)
    assert org is not None
    address = contact.email if body.channel == "email" else contact.phone
    log = await communications.record_message(
        session,
        org,
        channel=body.channel,
        direction=Direction.INBOUND.value,
        body=body.body.strip(),
        contact=contact,
        subject=body.subject if body.channel == "email" else None,
        address=address,
        provider="simulated",
        provider_message_id=f"simulated-{uuid.uuid4().hex}",
        data={
            "simulated": True,
            "auto_reply": body.auto_reply,
            "auto_reason": "Simulated automatic reply" if body.auto_reply else None,
        },
    )
    conversation = await session.get(ConversationSession, log.session_id)
    if conversation is not None:
        await identity_resolution.link_lead(session, conversation)
    await session.commit()
    await dispatcher.publish(
        MESSAGE_RECEIVED, identity_resolution.inbound_event(log, auto_reply=body.auto_reply)
    )
    return InboundRecorded(communication_log_id=log.id, session_id=log.session_id)
