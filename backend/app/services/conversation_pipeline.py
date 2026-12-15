"""The conversation pipeline: what happens after an inbound message is recorded (11A-11F, 12A).

``message.received`` queues a ``process_inbound`` job (``identity_resolution``); the job calls
``process_inbound`` here, which, for one inbound message:

1. links the conversation to the lead (11A) and, for a human reply, moves a Contacted lead to
   Replied;
2. classifies it (11B): rules first, then the model; no model or a model failure leaves it
   ``other`` marked for review and flags the conversation (a person reads what the system could
   not);
3. records a tagged objection in the conversation memory (11F);
4. runs the decline handler (11C);
5. runs the escalation hooks registered with ``register_after_classification`` (lead
   qualification, 12A);
6. updates the rolling summary when enough messages arrived (11D);
7. drafts a reply or raises a handover flag (11E, 11F); for an active client (18H), instead of
   qualification and a sales reply: a support ticket, an acknowledgement draft and the owner told;
8. rebuilds the handover packets of the conversation's open interventions (12C), last, so they
   see the new summary; after the commit, pushes and emails the owner notifications (12E).

Each step's outcome is appended to the classification's ``actions``. Running it twice for the same
message does nothing the second time (the classification row is unique per message).

The steps are the functions below; ``graphs/conversation.py`` (13D) decides which of them run for
each message from its label (the branch table is in that module).
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.conversation.classify import (
    AGENT as CLASSIFY_AGENT,
)
from app.agents.conversation.classify import (
    PROMPT as CLASSIFY_PROMPT,
)
from app.agents.conversation.classify import (
    Classification,
    by_rule,
    classify_message,
    unclassified,
)
from app.core.prompts import get_prompt
from app.models.communication import CommunicationLog, ConversationSession, Direction
from app.models.conversation import Label, MessageClassification
from app.models.message_draft import DraftStatus, MessageDraft, MessageKind
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.services import (
    conversation_memory,
    conversations,
    decline_handler,
    handover,
    notify,
    replies,
)
from app.services.agent_tracking import track_execution
from app.services.claims import ORGANIZATION
from app.services.conversations import Attention, ConversationDeps
from app.services.identity_resolution import link_lead
from app.services.lead_stages import LeadStage

logger = logging.getLogger(__name__)

AUTOMATIC = frozenset({Label.AUTO_REPLY, Label.OUT_OF_OFFICE})

AfterClassification = Callable[
    [AsyncSession, ConversationSession, CommunicationLog, MessageClassification, ConversationDeps],
    Awaitable[dict[str, Any] | None],
]
_AFTER: list[AfterClassification] = []


def register_after_classification(hook: AfterClassification) -> None:
    if hook not in _AFTER:
        _AFTER.append(hook)


async def previous_outbound(session: AsyncSession, log: CommunicationLog) -> str | None:
    if log.session_id is None:
        return None
    return await session.scalar(
        select(CommunicationLog.body)
        .where(
            CommunicationLog.session_id == log.session_id,
            CommunicationLog.direction == Direction.OUTBOUND.value,
            CommunicationLog.occurred_at <= log.occurred_at,
        )
        .order_by(CommunicationLog.occurred_at.desc())
        .limit(1)
    )


async def classify(
    session: AsyncSession, log: CommunicationLog, deps: ConversationDeps
) -> tuple[Classification, uuid.UUID | None]:
    data = log.data or {}
    ruled = by_rule(
        log.body,
        auto_reply=bool(data.get("auto_reply")),
        auto_reason=data.get("auto_reason"),
        stop=bool(data.get("stop_request")),
    )
    if ruled is not None:
        return ruled, None
    if deps.llm is None:
        return unclassified(log.body, "No LLM provider is configured."), None
    if not log.body.strip():
        media = data.get("media_type")
        return unclassified(log.body, f"No text ({media or 'empty message'})."), None
    try:
        async with track_execution(
            log.workspace_id,
            CLASSIFY_AGENT,
            prompt=get_prompt(*CLASSIFY_PROMPT),
            entity=(ORGANIZATION, log.organization_id),
            settings=deps.settings,
            session_factory=deps.session_factory,
        ) as execution:
            result = await classify_message(
                execution.llm(deps.llm),
                log.body,
                channel=log.channel,
                previous=await previous_outbound(session, log),
                min_confidence=deps.settings.conversation_classify_min_confidence,
            )
        return result, execution.id
    except Exception as exc:  # never lose a message to a model failure: a person reads it
        logger.warning("classification failed", extra={"log_id": str(log.id), "error": str(exc)})
        return unclassified(log.body, f"Classification failed: {str(exc)[:200]}"), None


@dataclass
class Inbound:
    """One inbound message being processed: what the steps share (never checkpointed)."""

    log: CommunicationLog
    conversation: ConversationSession
    org: Organization
    row: MessageClassification
    actions: list[dict[str, Any]] = field(default_factory=list)
    client: Any = None  # the organization's active client (18H), set by the graph's route

    @property
    def label(self) -> str:
        return self.row.effective_label

    @property
    def review(self) -> bool:
        return bool(self.row.needs_review and self.row.corrected_label is None)


async def process_inbound(
    session: AsyncSession, workspace_id: uuid.UUID, log_id: uuid.UUID, deps: ConversationDeps
) -> dict[str, Any]:
    """Run the conversation graph (13D, ``graphs/conversation.py``) for one inbound message.
    Commits."""
    from app.graphs.conversation import run_conversation

    token = handover.building_later.set(True)
    try:
        return await run_conversation(session, workspace_id, log_id, deps)
    finally:
        handover.building_later.reset(token)


async def intake(
    session: AsyncSession, workspace_id: uuid.UUID, log_id: uuid.UUID, deps: ConversationDeps
) -> Inbound | dict[str, Any]:
    """Steps 1-3: link the lead, classify, record the classification and objection. Returns why it
    stopped instead when there is nothing to do. Flushes."""
    log = await session.get(CommunicationLog, log_id)
    if log is None or log.workspace_id != workspace_id:
        return {"skipped": "missing"}
    if log.direction != Direction.INBOUND.value:
        return {"skipped": "outbound"}
    existing = await session.scalar(
        select(MessageClassification).where(MessageClassification.communication_log_id == log.id)
    )
    if existing is not None:
        return {"skipped": "already processed", "label": existing.label}
    conversation = (
        await session.get(ConversationSession, log.session_id) if log.session_id else None
    )
    if conversation is None:
        return {"skipped": "no conversation"}
    await link_lead(session, conversation)
    org = await session.get(Organization, log.organization_id)
    assert org is not None

    result, execution_id = await classify(session, log, deps)
    row = MessageClassification(
        workspace_id=workspace_id,
        organization_id=log.organization_id,
        session_id=conversation.id,
        communication_log_id=log.id,
        label=result.label,
        raw_label=result.raw_label,
        confidence=result.confidence,
        evidence=result.evidence,
        objection=result.objection,
        language=result.language,
        source=result.source,
        reason=result.reason,
        needs_review=result.needs_review,
        execution_id=execution_id,
    )
    session.add(row)
    await session.flush()
    inbound = Inbound(log, conversation, org, row)

    if result.label not in AUTOMATIC:
        moved = await conversations.move_lead(
            session,
            org,
            LeadStage.REPLIED.value,
            None,
            only_from={LeadStage.CONTACTED.value},
            data={"why": "They replied", "communication_log_id": str(log.id)},
        )
        inbound.actions.append({"step": "lead", **moved})
    if result.source == "none":
        await conversations.flag_attention(
            session,
            conversation,
            Attention(
                reason="unclassified",
                detail=f"A message could not be classified: {result.reason}",
                log=log,
            ),
        )
        inbound.actions.append({"step": "classify", "path": "flagged", "why": result.reason})
    if result.objection:
        conversation_memory.record_objection(
            conversation, result.objection, result.evidence or log.body, str(log.id)
        )
    return inbound


async def decline(session: AsyncSession, inbound: Inbound) -> None:
    """Step 4: the decline handler (opt-out, not interested, complaint; 11C)."""
    inbound.actions.append(
        await decline_handler.handle(session, inbound.conversation, inbound.log, inbound.row)
    )


async def qualify(session: AsyncSession, inbound: Inbound, deps: ConversationDeps) -> None:
    """Step 5: the escalation hooks (lead qualification, 12A)."""
    for hook in list(_AFTER):
        found = await hook(session, inbound.conversation, inbound.log, inbound.row, deps)
        if found:
            inbound.actions.append(found)


async def remember(session: AsyncSession, inbound: Inbound, deps: ConversationDeps) -> None:
    """Step 6: the rolling summary, when enough messages arrived (11D)."""
    try:
        summarized = await conversation_memory.maybe_summarize(session, inbound.conversation, deps)
        if summarized:
            inbound.actions.append({"step": "memory", **summarized})
    except Exception as exc:
        logger.warning("summary failed", extra={"session_id": str(inbound.conversation.id)})
        inbound.actions.append({"step": "memory", "failed": str(exc)[:200]})


async def reply(session: AsyncSession, inbound: Inbound, deps: ConversationDeps) -> None:
    """Step 7: draft a reply or raise a handover flag (11E, 11F)."""
    conversation, log = inbound.conversation, inbound.log
    try:
        outcome = await replies.draft_reply(session, conversation, log, inbound.row, deps)
        inbound.actions.append(outcome.action())
    except Exception as exc:  # the reply agent failing must not lose the rest
        logger.warning("reply failed", extra={"log_id": str(log.id)})
        outcome = await replies.handover(
            session, conversation, log, "beyond_authority", f"Drafting a reply failed: {exc}"
        )
        inbound.actions.append({**outcome.action(), "failed": str(exc)[:200]})


CLIENT_ACK = {
    "en": (
        "Dear {name},\n\nThank you for your message. We have noted it as a support request and "
        "will get back to you shortly.\n\nRegards,\n{sender}\n{company}"
    ),
    "hi": (
        "नमस्ते {name},\n\nआपके संदेश के लिए धन्यवाद। हमने इसे सहायता अनुरोध के रूप में दर्ज कर लिया "
        "है और जल्द ही आपसे संपर्क करेंगे।\n\nसादर,\n{sender}\n{company}"
    ),
}


async def client_care(session: AsyncSession, inbound: Inbound, deps: ConversationDeps) -> None:
    """18H: a message from an active client. No sales reply and no sales qualification: a support
    ticket linked to the message, an acknowledgement drafted for the owner to approve (kind
    ``client_success``), and the owner told."""
    from app.services import projects
    from app.services.replies import reply_sender

    client, log, conversation = inbound.client, inbound.log, inbound.conversation
    urgent = inbound.label in ("complaint",)
    contact = await session.get(OrganizationContact, log.contact_id) if log.contact_id else None
    text = (log.body or "").strip().replace("\n", " ")
    ticket = await projects.open_ticket(
        session,
        client,
        title=f"{contact.name if contact and contact.name else 'Client'}: {text[:120]}",
        body=log.body or "",
        priority="high" if urgent else "normal",
        communication_log_id=log.id,
    )
    sender, company = await reply_sender(
        session, conversation.workspace_id, log.channel, deps.settings
    )
    language = "hi" if (inbound.row.language or "").startswith("hi") else "en"
    name = contact.name if contact and contact.name else "Sir/Madam"
    draft = MessageDraft(
        workspace_id=conversation.workspace_id,
        organization_id=conversation.organization_id,
        contact_id=log.contact_id or conversation.contact_id,
        channel=log.channel,
        language=language,
        kind=MessageKind.CLIENT_SUCCESS.value,
        status=DraftStatus.PENDING_APPROVAL.value,
        subject=f"Re: {log.subject}" if log.channel == "email" and log.subject else None,
        body=CLIENT_ACK[language].format(name=name, sender=sender, company=company),
        facts=[],
        lint={"company": company, "organization": inbound.org.name, "client": True},
        session_id=conversation.id,
    )
    session.add(draft)
    await session.flush()
    await conversations.flag_attention(
        session,
        conversation,
        Attention(
            reason="client_message",
            detail=f"{client.name} wrote: {text[:300]}",
            urgency="high" if urgent else "normal",
            recommended_action=(
                "Look at the support ticket, answer them, and approve or edit the drafted "
                "acknowledgement."
            ),
            log=log,
        ),
    )
    inbound.actions.append(
        {
            "step": "client",
            "client_id": str(client.id),
            "ticket_id": str(ticket.id),
            "draft_id": str(draft.id),
        }
    )


async def finish(session: AsyncSession, inbound: Inbound, deps: ConversationDeps) -> dict[str, Any]:
    """Step 8: rebuild the handover packets, store the actions, commit and notify the owner."""
    try:
        built = await handover.refresh_for_conversation(session, inbound.conversation, deps)
        if built:
            inbound.actions.append({"step": "handover", "packets": built})
    except Exception as exc:
        logger.warning("handover packet failed", extra={"session_id": str(inbound.conversation.id)})
        inbound.actions.append({"step": "handover", "failed": str(exc)[:200]})
    row = inbound.row
    row.actions = inbound.actions
    await session.commit()
    await notify.flush_pending(session)
    logger.info(
        "inbound processed",
        extra={"log_id": str(inbound.log.id), "label": row.label, "steps": len(inbound.actions)},
    )
    return {"label": row.label, "actions": inbound.actions}


def _register_builtin_hooks() -> None:
    from app.services import qualification

    register_after_classification(qualification.after_classification)


_register_builtin_hooks()
