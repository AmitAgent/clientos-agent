"""Conversation-level actions shared by conversation intelligence (11) and human intervention (12).

* ``pause`` / ``resume``: the AI pause on a conversation. While paused, the send policy (8G,
  ``ai_not_paused``) stops every AI-written message to that contact; messages the owner writes
  (``origin = human``) still go.
* ``flag_attention``: something a person must look at (an ambiguous decline, a question the AI
  may not answer, an escalation). It marks the conversation and calls every registered escalation
  hook; human intervention (12B) registers one that opens an intervention.
* ``move_lead``: move the conversation's lead when the stage matrix allows it, else leave it (the
  owner may have taken it elsewhere); returns what happened, for the action log.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError
from app.integrations.llm.base import LLMClient
from app.models.communication import CommunicationLog, ConversationSession
from app.models.organization import Organization
from app.services import leads
from app.services.knowledge import KnowledgeDeps

logger = logging.getLogger(__name__)


@dataclass
class ConversationDeps:
    """What the conversation agents need. ``llm`` None: rules only (no classification by model,
    no summaries, no reply drafts); ``knowledge`` None: replies have no retrieved knowledge."""

    settings: Settings
    llm: LLMClient | None = None
    knowledge: KnowledgeDeps | None = None
    session_factory: Callable[[], AsyncSession] | None = None


@dataclass
class Attention:
    """Why a person must look at a conversation."""

    reason: str  # a short code: ambiguous_decline, complaint, handover, pricing, ...
    detail: str
    urgency: str = "normal"  # low, normal, high
    recommended_action: str | None = None
    log: CommunicationLog | None = None
    data: dict[str, Any] | None = None


EscalationHook = Callable[[AsyncSession, ConversationSession, Attention], Awaitable[Any]]
_HOOKS: list[EscalationHook] = []


def register_escalation_hook(hook: EscalationHook) -> None:
    if hook not in _HOOKS:
        _HOOKS.append(hook)


def unregister_escalation_hook(hook: EscalationHook) -> None:
    if hook in _HOOKS:
        _HOOKS.remove(hook)


async def pause(session: AsyncSession, conversation: ConversationSession, reason: str) -> None:
    conversation.ai_paused = True
    conversation.ai_paused_reason = reason.strip() or "Paused"
    await session.flush()


async def resume(session: AsyncSession, conversation: ConversationSession) -> None:
    conversation.ai_paused = False
    conversation.ai_paused_reason = None
    await session.flush()


async def flag_attention(
    session: AsyncSession, conversation: ConversationSession, attention: Attention
) -> list[Any]:
    """Mark the conversation and run the escalation hooks. Returns what the hooks returned."""
    conversation.needs_attention = True
    conversation.attention_reason = attention.detail[:2000]
    await session.flush()
    logger.info(
        "conversation needs attention",
        extra={"session_id": str(conversation.id), "reason": attention.reason},
    )
    return [await hook(session, conversation, attention) for hook in list(_HOOKS)]


async def clear_attention(session: AsyncSession, conversation: ConversationSession) -> None:
    conversation.needs_attention = False
    conversation.attention_reason = None
    await session.flush()


async def move_lead(
    session: AsyncSession,
    org: Organization,
    stage: str,
    reason: str | None,
    *,
    only_from: set[str] | None = None,
    actor_id: uuid.UUID | None = None,
    data: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Move the organization's lead to ``stage`` if allowed (and, with ``only_from``, only from
    those stages). Flushes. Returns {"lead": from -> to} or why it did not move."""
    lead = await leads.ensure_lead(session, org)
    if lead is None:
        return {"lead": "none"}
    if lead.stage == stage:
        return {"lead": f"already {stage}"}
    if only_from is not None and lead.stage not in only_from:
        return {"lead": f"left at {lead.stage}"}
    previous = lead.stage
    try:
        await leads.move_stage(
            session,
            lead,
            stage,
            reason,
            actor_id=actor_id,
            actor="user" if actor_id else leads.SYSTEM,
            data=data or {},
        )
    except AppError as exc:
        return {"lead": f"left at {previous}", "why": exc.message}
    return {"lead": f"{previous} -> {stage}"}
