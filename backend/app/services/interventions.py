"""Interventions (12B, 12F): escalations the owner handles from one queue.

``open_for`` is the escalation hook behind ``conversations.flag_attention``: the first trigger for
a conversation and reason opens an intervention (and notifies the owner, 12E); the same trigger
again only counts it, refreshes it and raises its urgency if needed (one active intervention per
``(session, reason)``, also enforced by a partial unique index). The handover packet (12C) is
rebuilt in both cases.

Lifecycle: ``acknowledge`` (seen), ``take_over`` (in progress: the conversation's AI is paused, so
the send policy stops AI drafts while the owner's own messages still go), ``resolve`` (an outcome,
optionally a lead stage and resuming the AI) or ``dismiss``. Resolving or dismissing the last
active intervention of a conversation clears its attention flag.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.communication import ConversationSession
from app.models.intervention import (
    ACTIVE_STATUSES,
    URGENCY_RANK,
    HandoverPacket,
    HumanIntervention,
    InterventionStatus,
)
from app.models.notification import Notification
from app.models.organization import Organization
from app.models.user import User
from app.services import conversations, notify
from app.services.conversations import Attention
from app.services.merge import MoveRowsMergeHandler, register_merge_handler
from app.services.tenancy import get_scoped

logger = logging.getLogger(__name__)

TITLES = {
    "interest": "Interested",
    "demo_request": "Wants a demo",
    "meeting_request": "Wants to meet in person",
    "pricing": "Pricing or negotiation",
    "custom_development": "Asks for custom development",
    "complaint": "Complaint",
    "beyond_authority": "Question the AI may not answer",
    "ambiguous_decline": "Possible opt-out or decline",
    "no_objection_answer": "Objection without an approved answer",
    "unclassified": "Message not classified",
    "needs_review": "Classification needs review",
    "call_human_request": "Asked for a person on a call",
    "client_message": "Message from a client",
}
OUTCOMES = (
    "handled",
    "interested",
    "demo_scheduled",
    "not_interested",
    "converted",
    "no_response",
    "other",
)


def now() -> datetime:
    return notify.now()


async def active(
    session: AsyncSession, conversation_id: uuid.UUID, reason: str
) -> HumanIntervention | None:
    return await session.scalar(
        select(HumanIntervention).where(
            HumanIntervention.session_id == conversation_id,
            HumanIntervention.reason == reason,
            HumanIntervention.status.in_(ACTIVE_STATUSES),
        )
    )


async def open_for(
    session: AsyncSession, conversation: ConversationSession, attention: Attention
) -> HumanIntervention:
    """Open or refresh the intervention for this conversation and reason. Flushes."""
    org = await session.get(Organization, conversation.organization_id)
    assert org is not None
    log_id = str(attention.log.id) if attention.log is not None else None
    existing = await active(session, conversation.id, attention.reason)
    if existing is not None:
        logs = list((existing.data or {}).get("log_ids", []))
        if log_id and log_id in logs:  # the same message raised it twice (rules and handover)
            if URGENCY_RANK.get(attention.urgency, 1) > URGENCY_RANK.get(existing.urgency, 1):
                existing.urgency = attention.urgency
            await session.flush()
            return existing
        existing.trigger_count += 1
        existing.last_triggered_at = now()
        existing.detail = attention.detail
        if log_id and attention.log is not None:
            existing.communication_log_id = attention.log.id
            existing.data = {**(existing.data or {}), "log_ids": [*logs, log_id]}
        if URGENCY_RANK.get(attention.urgency, 1) > URGENCY_RANK.get(existing.urgency, 1):
            existing.urgency = attention.urgency
        await session.flush()
        await _rebuild(session, existing)
        return existing

    row = HumanIntervention(
        workspace_id=conversation.workspace_id,
        organization_id=conversation.organization_id,
        session_id=conversation.id,
        lead_id=conversation.lead_id,
        communication_log_id=attention.log.id if attention.log is not None else None,
        reason=attention.reason,
        urgency=attention.urgency,
        title=f"{org.name}: {TITLES.get(attention.reason, attention.reason.replace('_', ' '))}",
        detail=attention.detail,
        recommended_action=attention.recommended_action,
        last_triggered_at=now(),
        data={"log_ids": [log_id] if log_id else [], **(attention.data or {})},
    )
    try:
        async with session.begin_nested():
            session.add(row)
            await session.flush()
    except IntegrityError:  # another worker opened it a moment ago
        found = await active(session, conversation.id, attention.reason)
        assert found is not None
        return found
    await notify.notify(
        session,
        conversation.workspace_id,
        kind="intervention",
        title=row.title,
        body=f"{attention.detail}\n\nSuggested: {attention.recommended_action}"
        if attention.recommended_action
        else attention.detail,
        link=f"/intervention?i={row.id}",
        urgency=row.urgency,
        organization_id=row.organization_id,
        intervention_id=row.id,
    )
    logger.info("intervention opened", extra={"intervention_id": str(row.id), "reason": row.reason})
    await _rebuild(session, row)
    return row


async def _rebuild(session: AsyncSession, row: HumanIntervention) -> None:
    from app.services import handover

    if handover.building_later.get():
        return
    try:
        await handover.build_packet(session, row)
    except Exception as exc:  # the intervention matters more than its packet
        logger.warning("handover packet failed", extra={"error": str(exc)[:200]})


async def get(
    session: AsyncSession, workspace_id: uuid.UUID, intervention_id: uuid.UUID
) -> HumanIntervention:
    row = await get_scoped(session, HumanIntervention, intervention_id, workspace_id)
    if row is None:
        raise AppError("intervention_not_found", "Intervention not found.", 404)
    return row


def _require_active(row: HumanIntervention) -> None:
    if row.status not in ACTIVE_STATUSES:
        raise AppError("intervention_closed", f"This intervention is {row.status}.", 409)


async def acknowledge(session: AsyncSession, row: HumanIntervention, user: User) -> None:
    _require_active(row)
    if row.status == InterventionStatus.OPEN.value:
        row.status = InterventionStatus.ACKNOWLEDGED.value
    row.acknowledged_by_id = row.acknowledged_by_id or user.id
    row.acknowledged_at = row.acknowledged_at or now()
    await session.flush()


async def _conversation(
    session: AsyncSession, row: HumanIntervention
) -> ConversationSession | None:
    return await session.get(ConversationSession, row.session_id) if row.session_id else None


async def take_over(session: AsyncSession, row: HumanIntervention, user: User) -> None:
    """The owner handles the conversation: the AI is paused there."""
    _require_active(row)
    row.status = InterventionStatus.IN_PROGRESS.value
    row.taken_over_by_id = user.id
    row.taken_over_at = now()
    row.acknowledged_by_id = row.acknowledged_by_id or user.id
    row.acknowledged_at = row.acknowledged_at or now()
    conversation = await _conversation(session, row)
    if conversation is not None:
        await conversations.pause(
            session, conversation, f"Taken over by {user.full_name or user.email}."
        )
    await session.flush()


async def _close(
    session: AsyncSession, row: HumanIntervention, status: str, user: User, note: str | None
) -> ConversationSession | None:
    row.status = status
    row.resolved_by_id = user.id
    row.resolved_at = now()
    row.resolution_note = (note or "").strip() or None
    await session.flush()
    conversation = await _conversation(session, row)
    if conversation is not None:
        left = await session.scalar(
            select(func.count())
            .select_from(HumanIntervention)
            .where(
                HumanIntervention.session_id == conversation.id,
                HumanIntervention.status.in_(ACTIVE_STATUSES),
            )
        )
        if not left:
            await conversations.clear_attention(session, conversation)
    return conversation


async def resolve(
    session: AsyncSession,
    row: HumanIntervention,
    user: User,
    *,
    outcome: str,
    note: str | None = None,
    lead_stage: str | None = None,
    resume_ai: bool = False,
) -> dict[str, Any]:
    """Record the outcome, move the lead when asked, optionally resume the AI. Flushes."""
    _require_active(row)
    if outcome not in OUTCOMES:
        raise AppError("invalid_outcome", f"Outcome must be one of: {', '.join(OUTCOMES)}.", 422)
    row.outcome = outcome
    moved: dict[str, Any] = {}
    if lead_stage:
        org = await session.get(Organization, row.organization_id)
        assert org is not None
        moved = await conversations.move_lead(
            session,
            org,
            lead_stage,
            note or f"Intervention resolved: {outcome}",
            actor_id=user.id,
            data={"intervention_id": str(row.id), "outcome": outcome},
        )
        if moved.get("why"):
            raise AppError("stage_not_allowed", str(moved["why"]), 409)
    conversation = await _close(session, row, InterventionStatus.RESOLVED.value, user, note)
    if resume_ai and conversation is not None:
        await conversations.resume(session, conversation)
    return moved


async def dismiss(
    session: AsyncSession, row: HumanIntervention, user: User, note: str | None
) -> None:
    _require_active(row)
    await _close(session, row, InterventionStatus.DISMISSED.value, user, note)


register_merge_handler(MoveRowsMergeHandler(HumanIntervention))
register_merge_handler(MoveRowsMergeHandler(HandoverPacket))
register_merge_handler(MoveRowsMergeHandler(Notification))
