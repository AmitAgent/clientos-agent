"""Inbound messages on the post-MVP channels (17A-17D).

* SMS replies and delivery receipts (17A): a stop keyword (English or Hindi, the WhatsApp list)
  suppresses the number for SMS and withdraws what is waiting; the reply joins the contact's
  conversation and runs the conversation pipeline.
* Messenger and Instagram (17D): a message from a known sender joins the conversation (and opens
  the reply window); from an unknown one it waits in ``unmatched_inbound`` until the owner
  assigns it to a contact, which stores the sender's id on the contact.
* Pasted replies (17C, and 17B form answers by email or phone): the owner pastes what someone
  wrote on LinkedIn or elsewhere; it is recorded as an inbound message and classified like any
  reply.

Every recorded message is published as ``message.received`` after the commit, which queues the
conversation pipeline (11A-12C).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.events import MESSAGE_RECEIVED, dispatcher
from app.integrations.sms.base import SmsWebhook
from app.integrations.social.base import SocialInbound
from app.models.communication import (
    ChannelStatus,
    CommunicationChannel,
    CommunicationLog,
    ConversationSession,
    Direction,
    MessageStatus,
)
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.models.unmatched_inbound import UnmatchedInbound
from app.services import communications, identity_resolution
from app.services.whatsapp_inbound import honor_stop, is_stop_request

logger = logging.getLogger(__name__)

PASTE_CHANNELS = ("linkedin", "form", "email", "whatsapp", "sms", "voice", "messenger", "instagram")


@dataclass
class Recorded:
    """What a webhook or paste produced; publish ``events`` after the commit."""

    results: list[str] = field(default_factory=list)
    events: list[dict[str, Any]] = field(default_factory=list)
    logs: list[CommunicationLog] = field(default_factory=list)


async def publish(recorded: Recorded) -> None:
    for event in recorded.events:
        await dispatcher.publish(MESSAGE_RECEIVED, event)


async def _channels(session: AsyncSession, kind: str) -> list[CommunicationChannel]:
    return list(
        await session.scalars(
            select(CommunicationChannel).where(
                CommunicationChannel.kind == kind,
                CommunicationChannel.status == ChannelStatus.ACTIVE.value,
            )
        )
    )


async def _record(
    session: AsyncSession,
    recorded: Recorded,
    contact: OrganizationContact,
    *,
    channel: str,
    body: str,
    address: str | None,
    provider: str,
    provider_message_id: str | None,
    occurred_at: datetime | None,
    channel_id: uuid.UUID | None = None,
    data: dict[str, Any] | None = None,
) -> CommunicationLog | None:
    org = await session.get(Organization, contact.organization_id)
    assert org is not None
    try:
        log = await communications.record_message(
            session,
            org,
            channel=channel,
            direction=Direction.INBOUND.value,
            body=body,
            contact=contact,
            address=address,
            provider=provider,
            provider_message_id=provider_message_id,
            channel_id=channel_id,
            occurred_at=occurred_at,
            data=data or {},
        )
    except communications.DuplicateMessage:
        recorded.results.append("duplicate")
        return None
    conversation = await session.get(ConversationSession, log.session_id)
    if conversation is not None:
        await identity_resolution.link_lead(session, conversation)
    recorded.results.append("recorded")
    recorded.logs.append(log)
    recorded.events.append(identity_resolution.inbound_event(log, auto_reply=False))
    return log


async def _unmatched(
    session: AsyncSession,
    recorded: Recorded,
    *,
    workspace_id: uuid.UUID,
    channel_id: uuid.UUID | None,
    channel: str,
    sender: str,
    body: str,
    provider_message_id: str,
    received_at: datetime,
    stop: bool = False,
) -> None:
    row = UnmatchedInbound(
        workspace_id=workspace_id,
        channel_id=channel_id,
        channel=channel,
        provider_message_id=provider_message_id,
        sender=sender,
        body=body,
        stop_request=stop,
        received_at=received_at,
    )
    try:
        async with session.begin_nested():
            session.add(row)
            await session.flush()
    except IntegrityError:
        recorded.results.append("duplicate")
        return
    recorded.results.append("unmatched")


# --- SMS (17A) -----------------------------------------------------------------------------------


async def ingest_sms(session: AsyncSession, webhook: SmsWebhook, provider: str) -> Recorded:
    """Replies and delivery receipts. Flushes; the caller commits, then ``publish``."""
    recorded = Recorded()
    channels = [c for c in await _channels(session, "sms") if c.provider == provider]
    for message in webhook.messages:
        channel = next(
            (
                c
                for c in channels
                if message.to in (c.sender_address, (c.settings or {}).get("inbound_number"))
            ),
            None,
        )
        if channel is None:
            logger.warning("SMS for a number no channel has")
            recorded.results.append("not_ours")
            continue
        stop = is_stop_request(message.text)
        contact = await identity_resolution.find_contact(
            session, channel.workspace_id, "sms", message.from_phone
        )
        if stop:
            await honor_stop(session, channel.workspace_id, message.from_phone, contact, "sms")
        when = message.occurred_at or datetime.now(UTC)
        if contact is None:
            await _unmatched(
                session,
                recorded,
                workspace_id=channel.workspace_id,
                channel_id=channel.id,
                channel="sms",
                sender=message.from_phone,
                body=message.text,
                provider_message_id=message.provider_message_id,
                received_at=when,
                stop=stop,
            )
            continue
        await _record(
            session,
            recorded,
            contact,
            channel="sms",
            body=message.text,
            address=message.from_phone,
            provider=provider,
            provider_message_id=message.provider_message_id,
            occurred_at=when,
            channel_id=channel.id,
            data={"stop_request": stop},
        )
    for status in webhook.statuses:
        log = await session.scalar(
            select(CommunicationLog).where(
                CommunicationLog.channel == "sms",
                CommunicationLog.provider_message_id == status.provider_message_id,
            )
        )
        if log is None:
            recorded.results.append("status_unknown")
            continue
        if status.status == "delivered":
            log.status = MessageStatus.DELIVERED.value
            log.delivered_at = datetime.now(UTC)
        elif status.status == "failed":
            log.status = MessageStatus.FAILED.value
            log.error = (status.error or "The operator could not deliver it.")[:2000]
        recorded.results.append(f"status_{status.status}")
    await session.flush()
    return recorded


# --- Messenger and Instagram (17D) ------------------------------------------------------------


async def ingest_social(session: AsyncSession, events: list[SocialInbound]) -> Recorded:
    """Flushes; the caller commits, then ``publish``."""
    recorded = Recorded()
    for event in events:
        channel = next(
            (
                c
                for c in await _channels(session, event.platform)
                if str((c.settings or {}).get("account_id")) == event.account_id
            ),
            None,
        )
        if channel is None:
            recorded.results.append("not_ours")
            continue
        contact = await identity_resolution.find_contact(
            session, channel.workspace_id, event.platform, event.sender_id
        )
        if contact is None:
            await _unmatched(
                session,
                recorded,
                workspace_id=channel.workspace_id,
                channel_id=channel.id,
                channel=event.platform,
                sender=event.sender_id,
                body=event.text,
                provider_message_id=event.provider_message_id,
                received_at=event.occurred_at,
                stop=is_stop_request(event.text),
            )
            continue
        await _record(
            session,
            recorded,
            contact,
            channel=event.platform,
            body=event.text,
            address=event.sender_id,
            provider=channel.provider,
            provider_message_id=event.provider_message_id,
            occurred_at=event.occurred_at,
            channel_id=channel.id,
            data={"stop_request": is_stop_request(event.text)},
        )
    await session.flush()
    return recorded


async def assign_unmatched(
    session: AsyncSession, row: UnmatchedInbound, contact: OrganizationContact
) -> Recorded:
    """Put an unmatched message in a contact's conversation. For Messenger and Instagram the
    sender's id is stored on the contact, so their next messages match. Flushes."""
    if row.resolved_at is not None:
        raise AppError("already_assigned", "This message was already assigned.", 409)
    if row.channel == "messenger":
        contact.messenger_id = row.sender
    elif row.channel == "instagram":
        contact.instagram_id = row.sender
    recorded = Recorded()
    if row.stop_request and row.channel == "sms":
        await honor_stop(session, row.workspace_id, row.sender, contact, "sms")
    log = await _record(
        session,
        recorded,
        contact,
        channel=row.channel,
        body=row.body,
        address=row.sender,
        provider="assigned",
        provider_message_id=f"{row.channel}:{row.provider_message_id}",
        occurred_at=row.received_at,
        channel_id=row.channel_id,
        data={"stop_request": row.stop_request, "unmatched_id": str(row.id)},
    )
    row.resolved_at = datetime.now(UTC)
    row.communication_log_id = log.id if log else None
    await session.flush()
    return recorded


# --- Pasted replies (17B, 17C) ------------------------------------------------------------------


async def record_pasted(
    session: AsyncSession,
    contact: OrganizationContact,
    *,
    channel: str,
    body: str,
    occurred_at: datetime | None = None,
    user_id: uuid.UUID | None = None,
) -> Recorded:
    """A reply the owner copied from LinkedIn (or another place ClientOS cannot read). Flushes."""
    if channel not in PASTE_CHANNELS:
        raise AppError("invalid_channel", f"Cannot paste a {channel} message.", 422)
    recorded = Recorded()
    await _record(
        session,
        recorded,
        contact,
        channel=channel,
        body=body.strip(),
        address={
            "linkedin": contact.linkedin_url,
            "email": contact.email,
        }.get(channel, contact.phone),
        provider="pasted",
        provider_message_id=f"pasted-{uuid.uuid4().hex}",
        occurred_at=occurred_at,
        data={"pasted": True, "pasted_by": str(user_id) if user_id else None},
    )
    return recorded
