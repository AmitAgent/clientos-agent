"""Opt-out and decline handler (11C): stop outreach immediately and correctly.

Called by the conversation pipeline for every classified inbound message. Paths:

* ``opt_out`` (confident): the contact's email address and phone number are suppressed on every
  channel (source ``reply``), their opt-ins cleared, the lead moved to Do not contact, and
  everything waiting to go to the organization withdrawn (queued messages, open drafts, campaign
  targets, assisted tasks: ``unsubscribe.cancel_queued``). Permanent until the owner removes the
  suppression with a reason.
* ``opt_out_channel``: a WhatsApp stop keyword (10D) already suppressed the number on WhatsApp at
  ingest; that stays channel-specific, as WhatsApp's own STOP is.
* ``declined`` (not interested, confident): the organization's sequence stops (queued messages,
  drafts and targets withdrawn) and the lead moves to Rejected with the words they used. Nothing
  is suppressed, so "not now" can be reopened later.
* ``paused_for_review``: a stop label with low confidence, or a complaint. The conversation is
  paused (no AI message goes to them) and flagged for a person; nothing permanent happens until
  the owner decides.
* ``none``: any other label.

Every path is logged and returned as an action (stored on the classification).
"""

from __future__ import annotations

import logging
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.campaign import CampaignTarget, TargetStatus
from app.models.communication import CommunicationLog, ConversationSession
from app.models.conversation import Label, MessageClassification
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.models.suppression_record import SuppressionChannel, SuppressionSource
from app.services import consent, conversations
from app.services.lead_stages import LeadStage
from app.services.unsubscribe import cancel_queued

logger = logging.getLogger(__name__)

OPT_OUT_REASON = "Asked to stop in a reply."
DECLINE_REASON = "Declined in a reply."


async def suppress_contact(
    session: AsyncSession, org: Organization, contact: OrganizationContact | None
) -> list[str]:
    """Suppress the contact's address and number on every channel. Returns what was added."""
    added: list[str] = []
    if contact is None:
        return added
    for kind, value in (("email", contact.email), ("phone", contact.phone)):
        if not value:
            continue
        try:
            _, created = await consent.add_suppression(
                session,
                org.workspace_id,
                identifier_type=kind,
                value=value,
                channel=SuppressionChannel.ANY.value,
                source=SuppressionSource.REPLY.value,
                reason=OPT_OUT_REASON,
                organization_id=org.id,
            )
        except Exception:  # an invalid stored value must not stop the rest
            logger.warning("could not suppress a contact identifier", extra={"type": kind})
            continue
        if created:
            added.append(kind)
    contact.email_opt_in = False
    contact.whatsapp_opt_in = False
    contact.sms_opt_in = False
    contact.voice_opt_in = False
    await session.flush()
    return added


async def decline_targets(session: AsyncSession, org: Organization, reason: str) -> int:
    """Campaign targets already sent or replied to are declined too (no follow-up goes)."""
    rows = list(
        await session.scalars(
            select(CampaignTarget).where(
                CampaignTarget.workspace_id == org.workspace_id,
                CampaignTarget.organization_id == org.id,
                CampaignTarget.status.in_([TargetStatus.SENT.value, TargetStatus.REPLIED.value]),
            )
        )
    )
    for row in rows:
        row.status = TargetStatus.DECLINED.value
        row.skip_reason = reason
    await session.flush()
    return len(rows)


async def handle(
    session: AsyncSession,
    conversation: ConversationSession,
    log: CommunicationLog,
    classification: MessageClassification,
) -> dict[str, Any]:
    """Apply the decline path for one classified message. Flushes, no commit."""
    org = await session.get(Organization, log.organization_id)
    assert org is not None
    contact = await session.get(OrganizationContact, log.contact_id) if log.contact_id else None
    label = classification.effective_label
    review = classification.needs_review and classification.corrected_label is None
    evidence = classification.evidence or log.body[:200]
    action: dict[str, Any] = {"step": "decline", "label": label}

    if label == Label.OPT_OUT and (log.data or {}).get("stop_request"):
        # A WhatsApp keyword (STOP, बंद करो): the opt-out of that channel was applied at ingest
        # (10D) and is not widened to other channels.
        action["path"] = "opt_out_channel"
        action["channel"] = log.channel
    elif label == Label.OPT_OUT and not review:
        action["path"] = "opt_out"
        action["suppressed"] = await suppress_contact(session, org, contact)
        action |= await conversations.move_lead(
            session,
            org,
            LeadStage.DO_NOT_CONTACT.value,
            f"{OPT_OUT_REASON} “{evidence[:150]}”",
            data={"communication_log_id": str(log.id)},
        )
        action["cancelled"] = await cancel_queued(session, org, OPT_OUT_REASON)
        await decline_targets(session, org, OPT_OUT_REASON)
    elif label == Label.NOT_INTERESTED and not review:
        action["path"] = "declined"
        action |= await conversations.move_lead(
            session,
            org,
            LeadStage.REJECTED.value,
            f"{DECLINE_REASON} “{evidence[:150]}”",
            data={"communication_log_id": str(log.id)},
        )
        action["cancelled"] = await cancel_queued(session, org, DECLINE_REASON)
        await decline_targets(session, org, DECLINE_REASON)
    elif label == Label.COMPLAINT or (label in (Label.OPT_OUT, Label.NOT_INTERESTED) and review):
        action["path"] = "paused_for_review"
        why = (
            "They complained."
            if label == Label.COMPLAINT
            else f"Possibly {label.replace('_', ' ')} (confidence {classification.confidence})."
        )
        await conversations.pause(session, conversation, f"{why} Waiting for the owner.")
        await conversations.flag_attention(
            session,
            conversation,
            conversations.Attention(
                reason="complaint" if label == Label.COMPLAINT else "ambiguous_decline",
                detail=f"{why} “{evidence[:200]}”",
                urgency="high",
                recommended_action="Read the message and decide: stop, apologise or continue.",
                log=log,
            ),
        )
    else:
        action["path"] = "none"
    logger.info(
        "decline handler",
        extra={"communication_log_id": str(log.id), "label": label, "path": action["path"]},
    )
    return action
