"""Dispatch (8G): the only path from an approved draft to a provider.

``dispatch_message`` evaluates the send policy, records the decision, and only when every rule
passes records the outbound message (8B) and hands it to the channel's sender. No other module
calls a sender (``tests/test_dispatch_only_path.py`` searches the code).

Outcomes:

* denied: the draft stays as it was; the decision says why.
* no sender for the channel's provider yet (Phase 9-10): the message is recorded as ``queued``
  and the draft is ``queued``; nothing leaves the app.
* sent: the message is ``sent`` with the provider's id, the draft and target are ``sent``, and a
  lead before Contacted moves to Contacted (7B); a missing lead is created first.
* the provider fails: the message is ``failed`` with the error and the draft returns to
  ``approved`` so it can be tried again.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.integrations.channels.base import OutboundMessage, SenderError, get_sender
from app.models.campaign import CampaignTarget, TargetStatus
from app.models.communication import CommunicationLog, MessageStatus
from app.models.message_draft import DraftStatus, MessageDraft, SendDecision
from app.models.organization import Organization
from app.models.user import User
from app.services import communications, leads
from app.services.lead_stages import LeadStage
from app.services.send_policy import SendEvaluation, evaluate_send

logger = logging.getLogger(__name__)

BEFORE_CONTACT = {
    LeadStage.DISCOVERED.value,
    LeadStage.RESEARCHED.value,
    LeadStage.SOLUTION_PREPARED.value,
}


def clock() -> datetime:
    """Now; tests replace it to land inside or outside sending hours."""
    return datetime.now(UTC)


@dataclass
class DispatchResult:
    decision: SendDecision
    evaluation: SendEvaluation
    log: CommunicationLog | None = None

    @property
    def outcome(self) -> str:
        if not self.decision.allowed:
            return "denied"
        return self.log.status if self.log is not None else "denied"


async def _mark_contacted(session: AsyncSession, draft: MessageDraft) -> None:
    org = await session.get(Organization, draft.organization_id)
    lead = await leads.ensure_lead(session, org) if org is not None else None
    if lead is None or lead.stage not in BEFORE_CONTACT:
        return
    await leads.move_stage(
        session,
        lead,
        LeadStage.CONTACTED.value,
        actor=leads.SYSTEM,
        data={"why": "First message sent", "draft_id": str(draft.id)},
    )


async def dispatch_message(
    session: AsyncSession,
    draft: MessageDraft,
    settings: Settings,
    *,
    actor: User | None = None,
    now: datetime | None = None,
) -> DispatchResult:
    """Send one draft if the policy allows it. Flushes; the caller commits."""
    now = now or clock()
    evaluation = await evaluate_send(session, draft, settings, now=now)
    decision = SendDecision(
        workspace_id=draft.workspace_id,
        organization_id=draft.organization_id,
        contact_id=draft.contact_id,
        draft_id=draft.id,
        campaign_id=draft.campaign_id,
        channel=draft.channel,
        allowed=evaluation.allowed,
        rules=[r.as_dict() for r in evaluation.rules],
        reason=evaluation.reason,
        actor_id=actor.id if actor else None,
    )
    session.add(decision)
    await session.flush()
    logger.info(
        "send decision",
        extra={
            "draft_id": str(draft.id),
            "allowed": evaluation.allowed,
            "failed_rules": [r.rule for r in evaluation.rules if not r.ok],
        },
    )
    if not evaluation.allowed:
        return DispatchResult(decision, evaluation)

    org = await session.get(Organization, draft.organization_id)
    assert org is not None and evaluation.channel is not None
    channel = evaluation.channel
    log = await communications.record_message(
        session,
        org,
        channel=draft.channel,
        direction="outbound",
        body=draft.body,
        subject=draft.subject,
        contact=evaluation.contact,
        address=evaluation.address,
        sender_address=channel.sender_address,
        provider=channel.provider,
        channel_id=channel.id,
        draft_id=draft.id,
        campaign_id=draft.campaign_id,
        occurred_at=now,
        data={"kind": draft.kind, "decision_id": str(decision.id)},
    )
    draft.status = DraftStatus.QUEUED.value
    draft.queued_at = now
    draft.communication_log_id = log.id
    target = await session.get(CampaignTarget, draft.target_id) if draft.target_id else None

    sender = get_sender(channel.provider)
    if sender is None:
        log.data = {**log.data, "waiting_for_provider": channel.provider}
        await session.flush()
        return DispatchResult(decision, evaluation, log)
    try:
        sent = await sender.send(
            OutboundMessage(
                channel=draft.channel,
                to=evaluation.address or "",
                body=draft.body,
                subject=draft.subject,
                sender_address=channel.sender_address,
                sender_name=channel.sender_name,
                metadata={"draft_id": str(draft.id), "log_id": str(log.id)},
            )
        )
    except SenderError as exc:
        log.status = MessageStatus.FAILED.value
        log.error = str(exc)
        draft.status = DraftStatus.APPROVED.value
        draft.queued_at = None
        await session.flush()
        return DispatchResult(decision, evaluation, log)
    log.status = MessageStatus.SENT.value
    log.provider = sent.provider
    log.provider_message_id = sent.provider_message_id
    log.sent_at = now
    draft.status = DraftStatus.SENT.value
    draft.sent_at = now
    if target is not None:
        target.status = TargetStatus.SENT.value
        target.sent_at = now
    await session.flush()
    await _mark_contacted(session, draft)
    return DispatchResult(decision, evaluation, log)
