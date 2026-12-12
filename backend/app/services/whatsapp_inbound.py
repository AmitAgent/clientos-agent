"""Inbound WhatsApp and delivery statuses (10C, 10D).

``ingest(session, message, channel)`` stores one message from the webhook:

1. The contact is found by phone number (E.164) in the channel's workspace; when the person used
   WhatsApp's "reply" on one of our messages, that message decides the conversation.
2. It becomes an inbound log in the contact's open conversation (provider id = the ``wamid``, so a
   webhook delivered twice stores it once), which also sets the conversation's
   ``last_inbound_at``: the 24-hour service window (10C) opens from there.
3. Media keep only their type (and caption); the media itself is never fetched or stored.
4. A stop request (``is_stop_request``: STOP, UNSUBSCRIBE, ... and Hindi or Hinglish ones such as
   "बंद करो", "band karo", "mat bhejo", or an opt-out button) suppresses the number on WhatsApp,
   records the opt-out on the contact, cancels queued WhatsApp messages and open tasks for them,
   and declines the campaign target. Any other human message marks the target ``replied``.
5. A number no contact has goes to ``unmatched_whatsapp`` (a stop request there still suppresses
   the number). ``message.received`` is published after commit (``publish``).

``apply_status`` moves an outbound message forward on sent, delivered and read (never backward)
and marks it failed with Meta's error when delivery failed.
"""

from __future__ import annotations

import logging
import re
import unicodedata
import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.events import MESSAGE_RECEIVED, dispatcher
from app.integrations.whatsapp.base import InboundMessage, StatusUpdate
from app.models.assisted_task import AssistedTask, TaskStatus
from app.models.campaign import CampaignTarget, TargetStatus
from app.models.communication import (
    CommunicationChannel,
    CommunicationLog,
    Direction,
    MessageStatus,
)
from app.models.message_draft import DraftStatus, MessageDraft
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.models.suppression_record import SuppressionChannel, SuppressionSource
from app.models.whatsapp import UnmatchedWhatsApp
from app.services import communications, consent

logger = logging.getLogger(__name__)

# Whole message (after removing punctuation and emoji) equal to one of these.
STOP_PHRASES = {
    "stop",
    "stop all",
    "stop please",
    "please stop",
    "unsubscribe",
    "cancel",
    "quit",
    "end",
    "opt out",
    "optout",
    "remove me",
    "stop promotions",
    "बंद",
    "बंद करो",
    "बंद करें",
    "बंद कीजिए",
    "रोको",
    "रुको",
    "मत भेजो",
    "मैसेज मत भेजो",
    "संदेश मत भेजो",
    "अनसब्सक्राइब",
    "band",
    "band karo",
    "band karein",
    "band kare",
    "bandh karo",
    "mat bhejo",
    "mat bhejna",
    "message mat bhejo",
    "msg mat bhejo",
}
# Inside a short message (six words or fewer), these words or phrases are a stop request too.
STOP_IN_SHORT = {
    "stop",
    "unsubscribe",
    "optout",
    "opt out",
    "stop messaging",
    "stop messages",
    "stop sending",
    "remove me",
    "do not message",
    "dont message",
    "do not contact",
    "dont contact",
    "no more messages",
    "बंद करो",
    "मत भेजो",
    "band karo",
    "bandh karo",
    "mat bhejo",
}
SHORT = 6
MEDIA = {"image", "audio", "video", "document", "sticker", "location", "contacts"}
PROGRESS = {"sent": 1, "delivered": 2, "read": 3}


def normalize_text(text: str) -> str:
    """Lowercase, apostrophes dropped, other punctuation and emoji as spaces."""
    text = text.lower().replace("'", "").replace("’", "")
    kept = [
        " " if unicodedata.category(c)[0] in "PSZC" else c
        for c in unicodedata.normalize("NFC", text)
    ]
    return " ".join("".join(kept).split())


def is_stop_request(text: str, button_payload: str | None = None) -> bool:
    for candidate in (text, button_payload or ""):
        words = normalize_text(candidate)
        if not words:
            continue
        if words in STOP_PHRASES:
            return True
        if len(words.split()) <= SHORT and any(
            re.search(rf"(^| ){re.escape(p)}( |$)", words) for p in STOP_IN_SHORT
        ):
            return True
    return False


@dataclass
class IngestResult:
    result: str  # recorded, duplicate, unmatched
    log: CommunicationLog | None = None
    event: dict[str, Any] | None = None
    stop_request: bool = False


async def channel_for(
    session: AsyncSession, to_id: str, settings: Settings
) -> CommunicationChannel | None:
    """Our WhatsApp channel for the number a message was sent to (Meta's phone number id): the
    channel whose settings name it, else, for the default number, the oldest channel without
    one."""
    rows = list(
        await session.scalars(
            select(CommunicationChannel)
            .where(CommunicationChannel.kind == "whatsapp")
            .order_by(CommunicationChannel.created_at)
        )
    )
    named = [c for c in rows if (c.settings or {}).get("phone_number_id") == to_id]
    if named:
        return named[0]
    if to_id and to_id == settings.whatsapp_phone_number_id:
        unnamed = [c for c in rows if not (c.settings or {}).get("phone_number_id")]
        if len(unnamed) > 1:
            logger.warning("several WhatsApp channels share the default number; using the oldest")
        return unnamed[0] if unnamed else None
    return None


async def _contact(
    session: AsyncSession, workspace_id: uuid.UUID, phone: str
) -> OrganizationContact | None:
    """A contact with this number: the one we last messaged on WhatsApp, else the oldest."""
    messaged = await session.scalar(
        select(OrganizationContact)
        .join(CommunicationLog, CommunicationLog.contact_id == OrganizationContact.id)
        .join(Organization, Organization.id == OrganizationContact.organization_id)
        .where(
            OrganizationContact.workspace_id == workspace_id,
            OrganizationContact.phone == phone,
            CommunicationLog.channel == "whatsapp",
            CommunicationLog.direction == Direction.OUTBOUND.value,
            Organization.merged_into_id.is_(None),
        )
        .order_by(CommunicationLog.occurred_at.desc())
    )
    if messaged is not None:
        return messaged
    return await session.scalar(
        select(OrganizationContact)
        .join(Organization, Organization.id == OrganizationContact.organization_id)
        .where(
            OrganizationContact.workspace_id == workspace_id,
            OrganizationContact.phone == phone,
            Organization.merged_into_id.is_(None),
        )
        .order_by(OrganizationContact.created_at)
    )


async def _parent(
    session: AsyncSession, workspace_id: uuid.UUID, message: InboundMessage, contact_id: uuid.UUID
) -> CommunicationLog | None:
    """The outbound message this answers: the one they replied to, else our latest to them."""
    if message.context_id:
        quoted = await session.scalar(
            select(CommunicationLog).where(
                CommunicationLog.workspace_id == workspace_id,
                CommunicationLog.channel == "whatsapp",
                CommunicationLog.provider_message_id == message.context_id,
            )
        )
        if quoted is not None:
            return quoted
    return await session.scalar(
        select(CommunicationLog)
        .where(
            CommunicationLog.workspace_id == workspace_id,
            CommunicationLog.channel == "whatsapp",
            CommunicationLog.direction == Direction.OUTBOUND.value,
            CommunicationLog.contact_id == contact_id,
        )
        .order_by(CommunicationLog.occurred_at.desc())
    )


async def honor_stop(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    phone: str,
    contact: OrganizationContact | None,
) -> None:
    """Suppress the number on WhatsApp; withdraw what is waiting to go to them there."""
    await consent.add_suppression(
        session,
        workspace_id,
        identifier_type="phone",
        value=phone,
        channel=SuppressionChannel.WHATSAPP.value,
        source=SuppressionSource.REPLY.value,
        reason="Asked to stop on WhatsApp.",
        organization_id=contact.organization_id if contact else None,
    )
    if contact is None:
        return
    contact.whatsapp_opt_in = False
    reason = "They asked to stop on WhatsApp."
    for log in await session.scalars(
        select(CommunicationLog).where(
            CommunicationLog.workspace_id == workspace_id,
            CommunicationLog.contact_id == contact.id,
            CommunicationLog.channel == "whatsapp",
            CommunicationLog.direction == Direction.OUTBOUND.value,
            CommunicationLog.status == MessageStatus.QUEUED.value,
        )
    ):
        log.status = MessageStatus.CANCELLED.value
        log.error = reason
    for draft in await session.scalars(
        select(MessageDraft).where(
            MessageDraft.workspace_id == workspace_id,
            MessageDraft.contact_id == contact.id,
            MessageDraft.channel == "whatsapp",
            MessageDraft.is_current.is_(True),
            MessageDraft.status.in_(
                [
                    DraftStatus.DRAFT.value,
                    DraftStatus.PENDING_APPROVAL.value,
                    DraftStatus.APPROVED.value,
                    DraftStatus.QUEUED.value,
                ]
            ),
        )
    ):
        draft.status = DraftStatus.CANCELLED.value
        draft.queued_at = None
    for task in await session.scalars(
        select(AssistedTask).where(
            AssistedTask.workspace_id == workspace_id,
            AssistedTask.contact_id == contact.id,
            AssistedTask.channel == "whatsapp",
            AssistedTask.status == TaskStatus.OPEN.value,
        )
    ):
        task.status = TaskStatus.DISMISSED.value
        task.reason = f"{task.reason} Dismissed: {reason}"
    await session.flush()


async def ingest(
    session: AsyncSession, message: InboundMessage, channel: CommunicationChannel
) -> IngestResult:
    """Store one inbound message. Flushes, no commit; publish ``result.event`` after commit."""
    workspace_id = channel.workspace_id
    stop = is_stop_request(message.text, message.button_payload)
    media = message.kind if message.kind in MEDIA else None
    contact = await _contact(session, workspace_id, message.from_phone)
    org = await session.get(Organization, contact.organization_id) if contact else None
    if contact is None or org is None:
        if stop:
            await honor_stop(session, workspace_id, message.from_phone, None)
        row = UnmatchedWhatsApp(
            workspace_id=workspace_id,
            channel_id=channel.id,
            provider_message_id=message.provider_message_id,
            from_phone=message.from_phone,
            profile_name=(message.profile_name or "")[:200] or None,
            kind=message.kind[:20],
            body=message.text,
            stop_request=stop,
            received_at=message.occurred_at,
            data={"media_type": media} if media else {},
        )
        try:
            async with session.begin_nested():
                session.add(row)
                await session.flush()
        except IntegrityError:
            return IngestResult("duplicate")
        return IngestResult("unmatched", stop_request=stop)

    parent = await _parent(session, workspace_id, message, contact.id)
    try:
        log = await communications.record_message(
            session,
            org,
            channel="whatsapp",
            direction=Direction.INBOUND.value,
            body=message.text,
            contact=contact,
            address=message.from_phone,
            sender_address=channel.sender_address,
            provider=channel.provider,
            provider_message_id=message.provider_message_id,
            channel_id=channel.id,
            campaign_id=parent.campaign_id if parent else None,
            occurred_at=message.occurred_at,
            data={
                "kind": message.kind,
                "media_type": media,
                "profile_name": message.profile_name,
                "context_id": message.context_id,
                "button_payload": message.button_payload,
                "reply_to_log_id": str(parent.id) if parent else None,
                "stop_request": stop,
            },
        )
    except communications.DuplicateMessage:
        return IngestResult("duplicate")

    if stop:
        await honor_stop(session, workspace_id, message.from_phone, contact)
    if parent is not None and parent.campaign_id:
        target = await session.scalar(
            select(CampaignTarget).where(
                CampaignTarget.workspace_id == workspace_id,
                CampaignTarget.organization_id == org.id,
                CampaignTarget.campaign_id == parent.campaign_id,
            )
        )
        if target is not None and stop:
            target.status = TargetStatus.DECLINED.value
            target.skip_reason = "Asked to stop on WhatsApp."
        elif target is not None and target.status == TargetStatus.SENT.value:
            target.status = TargetStatus.REPLIED.value
    await session.flush()
    event = {
        "workspace_id": str(workspace_id),
        "organization_id": str(org.id),
        "contact_id": str(contact.id),
        "communication_log_id": str(log.id),
        "session_id": str(log.session_id) if log.session_id else None,
        "channel": "whatsapp",
        "auto_reply": False,
        "stop_request": stop,
        "reply_to_log_id": str(parent.id) if parent else None,
    }
    return IngestResult("recorded", log, event, stop)


async def publish(result: IngestResult) -> None:
    """``message.received`` for a recorded message; call after the commit."""
    if result.event is not None:
        await dispatcher.publish(MESSAGE_RECEIVED, result.event)


async def apply_status(session: AsyncSession, update: StatusUpdate) -> str:
    """A delivery status for one of our messages. Flushes, no commit."""
    log = await session.scalar(
        select(CommunicationLog).where(
            CommunicationLog.channel == "whatsapp",
            CommunicationLog.provider_message_id == update.provider_message_id,
            CommunicationLog.direction == Direction.OUTBOUND.value,
        )
    )
    if log is None:
        return "unknown_message"
    when: datetime = update.occurred_at
    if update.status == "failed":
        if log.status in (MessageStatus.DELIVERED.value, MessageStatus.READ.value):
            return "ignored"
        log.status = MessageStatus.FAILED.value
        log.error = update.error or "WhatsApp could not deliver the message."
        await session.flush()
        return "applied"
    rank = PROGRESS.get(update.status)
    if rank is None:
        return "ignored"
    if PROGRESS.get(log.status, 0) >= rank or log.status == MessageStatus.FAILED.value:
        return "ignored"
    log.status = update.status
    if update.status in ("delivered", "read") and log.delivered_at is None:
        log.delivered_at = when
    if update.status == "read":
        log.read_at = when
    await session.flush()
    return "applied"
