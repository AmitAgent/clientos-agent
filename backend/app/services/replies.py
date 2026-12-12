"""Reply drafts (11E, 11F): what the system writes back, always as a draft for approval.

``draft_reply`` decides, for one classified inbound message, in this order:

1. No reply for opt-outs, declines, automatic and out-of-office replies and wrong contacts
   (the decline handler, 11C, already acted), nor while the conversation is paused.
2. Objections (11F): the first one gets the owner's approved answer for that objection type,
   used as written; any later one gets no rebuttal, only a fixed message asking permission to
   follow up or to close. No approved answer for that type: a person answers (handover).
3. Pricing, negotiation, demo requests, custom development and complaints: a handover flag, never
   an answer.
4. Anything else goes to the reply agent with the conversation context (11D) and sources: the
   approved proposal and approved knowledge. No answer from the sources: a handover flag.

A draft is ``kind = reply``, ``origin = ai``, linked to the conversation and the message it
answers, linted (6J rules; no opt-out line needed in a conversation) and left
``pending_approval``: autonomy is ``draft_only`` in the MVP, so nothing is sent until the owner
approves it and it passes dispatch (8F, 8G). A new reply supersedes the conversation's earlier
AI reply still waiting for approval.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.conversation.respond import (
    AGENT,
    PROMPT,
    Source,
    answer,
    asks_if_ai,
    compose,
)
from app.core.config import Settings
from app.core.prompts import get_prompt
from app.models.communication import (
    ChannelStatus,
    CommunicationChannel,
    CommunicationLog,
    ConversationSession,
)
from app.models.conversation import Label, MessageClassification
from app.models.message_draft import DraftOrigin, DraftStatus, MessageDraft, MessageKind
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.models.user import User
from app.models.workspace import WorkspaceMember
from app.services import conversation_memory, conversations, objections, outreach
from app.services.agent_tracking import track_execution
from app.services.claims import ORGANIZATION
from app.services.conversations import Attention, ConversationDeps

logger = logging.getLogger(__name__)

NO_REPLY = frozenset(
    {
        Label.OPT_OUT,
        Label.NOT_INTERESTED,
        Label.AUTO_REPLY,
        Label.OUT_OF_OFFICE,
        Label.WRONG_CONTACT,
    }
)
# Label -> handover reason (the same codes the escalation rules use, 12A).
HANDOVER: dict[str, str] = {
    Label.PRICING_REQUEST: "pricing",
    Label.DEMO_REQUEST: "demo_request",
    Label.CUSTOM_DEV_REQUEST: "custom_development",
    Label.COMPLAINT: "complaint",
}
HANDOVER_TEXT = {
    "pricing": "They asked about pricing or terms; only the owner discusses prices.",
    "demo_request": "They asked for a demo or a meeting.",
    "custom_development": "They asked for custom development.",
    "complaint": "They complained.",
    "beyond_authority": "The approved knowledge does not answer their question.",
    "no_objection_answer": "They raised an objection the approved library does not cover.",
}
SECOND_OBJECTION = {
    "en": "Thank you for being open with us. We do not want to take more of your time. Would it be "
    "all right to check back with you later, or would you prefer that we close this conversation?",
    "hi": "आपने अपनी बात खुलकर बताई, इसके लिए धन्यवाद। हम आपका और समय नहीं लेना चाहते। क्या हम बाद "
    "में आपसे फिर संपर्क करें, या आप चाहेंगे कि हम यह बातचीत यहीं बंद कर दें?",
}
ONLY_DISCLOSURE = {
    "en": "How can we help you?",
    "hi": "हम आपकी क्या मदद कर सकते हैं?",
}
OPEN_AI_DRAFTS = (DraftStatus.DRAFT.value, DraftStatus.PENDING_APPROVAL.value)


@dataclass
class ReplyOutcome:
    path: str  # skipped, drafted, objection_answer, objection_close, handover
    draft: MessageDraft | None = None
    handover: str | None = None
    detail: str | None = None

    def action(self) -> dict[str, Any]:
        found: dict[str, Any] = {"step": "reply", "path": self.path}
        if self.draft is not None:
            found["draft_id"] = str(self.draft.id)
        if self.handover:
            found["handover"] = self.handover
        if self.detail:
            found["detail"] = self.detail
        return found


async def reply_sender(
    session: AsyncSession, workspace_id: uuid.UUID, channel: str, settings: Settings
) -> tuple[str, str]:
    """(sender name, company) for replies: the channel's sender, else the first member."""
    branding = await outreach.company_branding(session, workspace_id)
    company = branding.company or settings.outreach_company_name or ""
    row = await session.scalar(
        select(CommunicationChannel)
        .where(
            CommunicationChannel.workspace_id == workspace_id,
            CommunicationChannel.kind == channel,
            CommunicationChannel.status == ChannelStatus.ACTIVE.value,
        )
        .order_by(CommunicationChannel.created_at)
    )
    name = row.sender_name if row and row.sender_name else None
    if name is None:
        member = await session.scalar(
            select(User)
            .join(WorkspaceMember, WorkspaceMember.user_id == User.id)
            .where(WorkspaceMember.workspace_id == workspace_id)
            .order_by(User.created_at)
        )
        name = (member.full_name or None) if member else None
    return name or company or "The team", company or name or "us"


def language_of(classification: MessageClassification) -> str:
    return "hi" if classification.language == "hi" else "en"


async def supersede(session: AsyncSession, conversation: ConversationSession) -> int:
    """Withdraw earlier AI replies of this conversation still waiting for approval."""
    rows = list(
        await session.scalars(
            select(MessageDraft).where(
                MessageDraft.session_id == conversation.id,
                MessageDraft.kind == MessageKind.REPLY.value,
                MessageDraft.origin == DraftOrigin.AI.value,
                MessageDraft.is_current.is_(True),
                MessageDraft.status.in_(OPEN_AI_DRAFTS),
            )
        )
    )
    for row in rows:
        row.status = DraftStatus.CANCELLED.value
    await session.flush()
    return len(rows)


async def save_draft(
    session: AsyncSession,
    conversation: ConversationSession,
    log: CommunicationLog,
    body: str,
    *,
    language: str,
    company: str,
    sources: list[Source],
    data: dict[str, Any],
    settings: Settings,
    execution_id: uuid.UUID | None = None,
    origin: str = DraftOrigin.AI.value,
    user_id: uuid.UUID | None = None,
) -> MessageDraft:
    """A reply draft at pending_approval, linted. Flushes."""
    org = await session.get(Organization, conversation.organization_id)
    assert org is not None
    subject = None
    if log.channel == "email":
        original = (log.subject or "").strip()
        subject = original if original.lower().startswith("re:") else f"Re: {original}".strip()
        subject = subject if subject != "Re:" else f"Re: {company}"
    limit = outreach.max_chars(log.channel, settings)
    text = body.strip()
    if len(text) > limit:
        text = text[: limit - 3].rstrip() + "..."
    result = outreach.lint_draft(
        subject,
        text,
        unconfirmed=[],
        company=company,
        language=language,
        organization=org.name,
        outreach=False,
    )
    await supersede(session, conversation)
    draft = MessageDraft(
        workspace_id=conversation.workspace_id,
        organization_id=conversation.organization_id,
        contact_id=log.contact_id or conversation.contact_id,
        channel=log.channel,
        language=language,
        kind=MessageKind.REPLY.value,
        status=DraftStatus.PENDING_APPROVAL.value,
        subject=subject,
        body=text,
        facts=[
            {"id": s.ref, "text": s.title, "kind": s.kind, "excerpt": s.text[:300]} for s in sources
        ],
        lint={
            **result.as_dict(),
            "unconfirmed": [],
            "company": company,
            "organization": org.name,
            "reply": True,
            **data,
        },
        execution_id=execution_id,
        session_id=conversation.id,
        reply_to_log_id=log.id,
        origin=origin,
        created_by_id=user_id,
    )
    session.add(draft)
    await session.flush()
    return draft


async def handover(
    session: AsyncSession,
    conversation: ConversationSession,
    log: CommunicationLog,
    reason: str,
    detail: str | None = None,
) -> ReplyOutcome:
    text = detail or HANDOVER_TEXT.get(reason, reason)
    await conversations.flag_attention(
        session,
        conversation,
        Attention(
            reason=reason,
            detail=text,
            urgency="high" if reason in ("pricing", "demo_request", "complaint") else "normal",
            recommended_action="Answer them yourself; the AI does not handle this.",
            log=log,
        ),
    )
    return ReplyOutcome("handover", handover=reason, detail=text)


async def _objection(
    session: AsyncSession,
    conversation: ConversationSession,
    log: CommunicationLog,
    classification: MessageClassification,
    deps: ConversationDeps,
) -> ReplyOutcome:
    kind = classification.objection or "other"
    memory = conversation_memory.memory_of(conversation)
    language = language_of(classification)
    contact = await session.get(OrganizationContact, log.contact_id) if log.contact_id else None
    sender, company = await reply_sender(
        session, conversation.workspace_id, log.channel, deps.settings
    )
    if int(memory.get("objection_replies", 0)) >= 1:
        body = SECOND_OBJECTION[language]
        path, sources = "objection_close", []
    else:
        library = await objections.library_for(session, conversation.workspace_id)
        if kind not in library:
            return await handover(session, conversation, log, "no_objection_answer")
        body = library[kind]
        path = "objection_answer"
        sources = [Source(1, "objection", f"Objection library > {kind}", body)]
    text = compose(
        body,
        language=language,
        recipient=contact.name if contact else None,
        sender=sender,
        company=company,
        disclose=asks_if_ai(log.body),
    )
    draft = await save_draft(
        session,
        conversation,
        log,
        text,
        language=language,
        company=company,
        sources=sources,
        data={"objection": kind, "path": path},
        settings=deps.settings,
    )
    conversation_memory.count_objection_reply(conversation)
    await session.flush()
    return ReplyOutcome(path, draft=draft, detail=kind)


async def _unanswered(
    session: AsyncSession,
    conversation: ConversationSession,
    log: CommunicationLog,
    classification: MessageClassification,
    deps: ConversationDeps,
    why: str | None,
) -> ReplyOutcome:
    """A person answers. When they asked whether they are talking to a bot, a draft that says so
    is still written (the disclosure never waits for the owner's answer)."""
    reason = (why or "").lower()
    code = (
        "pricing"
        if "pric" in reason or "negotiat" in reason
        else "custom_development"
        if "custom" in reason
        else "beyond_authority"
    )
    outcome = await handover(
        session,
        conversation,
        log,
        code,
        f"{HANDOVER_TEXT[code]} ({why})" if why else None,
    )
    if not asks_if_ai(log.body):
        return outcome
    language = language_of(classification)
    contact = await session.get(OrganizationContact, log.contact_id) if log.contact_id else None
    sender, company = await reply_sender(
        session, conversation.workspace_id, log.channel, deps.settings
    )
    text = compose(
        ONLY_DISCLOSURE[language],
        language=language,
        recipient=contact.name if contact else None,
        sender=sender,
        company=company,
        disclose=True,
    )
    outcome.draft = await save_draft(
        session,
        conversation,
        log,
        text,
        language=language,
        company=company,
        sources=[],
        data={"path": "disclosed"},
        settings=deps.settings,
    )
    return outcome


async def draft_reply(
    session: AsyncSession,
    conversation: ConversationSession,
    log: CommunicationLog,
    classification: MessageClassification,
    deps: ConversationDeps,
) -> ReplyOutcome:
    """See the module notes. Flushes, no commit."""
    label = classification.effective_label
    if label in NO_REPLY:
        return ReplyOutcome("skipped", detail=f"no reply for {label}")
    if conversation.ai_paused:
        return ReplyOutcome("skipped", detail="the conversation is paused")
    if classification.objection and label not in (Label.COMPLAINT,):
        return await _objection(session, conversation, log, classification, deps)
    if label in HANDOVER:
        return await handover(session, conversation, log, HANDOVER[label])
    if deps.llm is None:
        return await handover(
            session, conversation, log, "beyond_authority", "No LLM provider is configured."
        )

    context = await conversation_memory.build_context(session, conversation, deps, query=log.body)
    sources: list[Source] = []
    if context.proposal:
        sources.append(Source(1, "proposal", "Approved proposal", context.proposal))
    for chunk in context.knowledge:
        sources.append(
            Source(len(sources) + 1, "knowledge", chunk.citation, chunk.text, str(chunk.chunk_id))
        )
    if not sources:
        return await _unanswered(session, conversation, log, classification, deps, None)
    org = await session.get(Organization, conversation.organization_id)
    assert org is not None
    language = language_of(classification)
    async with track_execution(
        conversation.workspace_id,
        AGENT,
        prompt=get_prompt(*PROMPT),
        entity=(ORGANIZATION, org.id),
        settings=deps.settings,
        session_factory=deps.session_factory,
    ) as execution:
        result = await answer(
            execution.llm(deps.llm),
            organization=context.organization,
            language=language,
            summary=context.summary,
            memory=conversation_memory.known_lines(context.memory),
            messages=[(m.who, m.text) for m in context.messages],
            sources=sources,
            question=log.body,
        )
    if not result.answerable:
        return await _unanswered(
            session, conversation, log, classification, deps, result.handover_reason
        )
    contact = await session.get(OrganizationContact, log.contact_id) if log.contact_id else None
    sender, company = await reply_sender(
        session, conversation.workspace_id, log.channel, deps.settings
    )
    text = compose(
        result.answer,
        language=language,
        recipient=contact.name if contact else None,
        sender=sender,
        company=company,
        disclose=asks_if_ai(log.body),
    )
    draft = await save_draft(
        session,
        conversation,
        log,
        text,
        language=language,
        company=company,
        sources=result.sources,
        data={"path": "drafted", "context_tokens": context.tokens, "trimmed": context.trimmed},
        settings=deps.settings,
        execution_id=execution.id,
    )
    return ReplyOutcome("drafted", draft=draft)
