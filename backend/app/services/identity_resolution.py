"""Threading and identity resolution (11A): every inbound message lands on the right contact,
organization and conversation.

* ``find_contact``: the contact an email address or phone number belongs to, in one workspace.
  Addresses are compared in their stored form (email lower-cased, phone E.164).
  When several contacts share it, the one we last wrote to on that channel wins, else the oldest.
  Contacts of merged organizations never match. Both inbound paths use it (email 9G, WhatsApp
  10D), so the same person is the same contact on every channel.
* A conversation is per organization and contact, not per channel (``communications.open_session``),
  so email and WhatsApp from one contact share one timeline. A known contact writing first opens
  a new conversation, linked to the organization's lead.
* An unknown sender is never guessed: it waits in the unmatched queue (``unmatched_emails``,
  ``unmatched_whatsapp``) until the owner assigns it (``assign_unmatched``), which records the
  message in the chosen contact's conversation (adding the address to the contact when it has
  none) and publishes ``message.received`` like any other inbound message.
* ``on_message_received`` subscribes to ``message.received`` and queues the conversation pipeline
  (``process_inbound`` job: classification, decline handling, memory, replies and escalation).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.core.events import MESSAGE_RECEIVED, dispatcher
from app.models.communication import (
    CommunicationLog,
    ConversationSession,
    Direction,
)
from app.models.email import UnmatchedEmail
from app.models.lead import Lead
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.models.whatsapp import UnmatchedWhatsApp
from app.services import communications
from app.services.normalization import normalize_phone
from app.services.tenancy import get_scoped

logger = logging.getLogger(__name__)

PROCESS_INBOUND_JOB = "process_inbound"


def normalize_address(channel: str, address: str) -> str | None:
    """The stored form of an address on a channel; None when it cannot be one."""
    value = (address or "").strip()
    if not value:
        return None
    if channel == "email":
        return value.lower() if "@" in value else None
    if channel in ("messenger", "instagram"):  # 17D: the page-scoped id Meta sends
        return value
    try:
        return normalize_phone(value, get_settings().default_phone_region)
    except ValueError:
        return None


def _address_column(channel: str) -> Any:
    if channel == "email":
        return func.lower(OrganizationContact.email)
    if channel == "messenger":
        return OrganizationContact.messenger_id
    if channel == "instagram":
        return OrganizationContact.instagram_id
    return OrganizationContact.phone


async def find_contact(
    session: AsyncSession, workspace_id: uuid.UUID, channel: str, address: str
) -> OrganizationContact | None:
    """The contact this address belongs to (see the module notes)."""
    value = normalize_address(channel, address)
    if value is None:
        return None
    column = _address_column(channel)
    live = (
        select(OrganizationContact)
        .join(Organization, Organization.id == OrganizationContact.organization_id)
        .where(
            OrganizationContact.workspace_id == workspace_id,
            column == value,
            Organization.merged_into_id.is_(None),
        )
    )
    messaged = await session.scalar(
        live.join(CommunicationLog, CommunicationLog.contact_id == OrganizationContact.id)
        .where(
            CommunicationLog.channel == channel,
            CommunicationLog.direction == Direction.OUTBOUND.value,
        )
        .order_by(CommunicationLog.occurred_at.desc())
        .limit(1)
    )
    if messaged is not None:
        return messaged
    return await session.scalar(
        live.order_by(OrganizationContact.created_at, OrganizationContact.id).limit(1)
    )


@dataclass
class Resolution:
    organization: Organization
    contact: OrganizationContact
    conversation: ConversationSession


async def resolve(
    session: AsyncSession, workspace_id: uuid.UUID, channel: str, address: str
) -> Resolution | None:
    """Contact, organization and open conversation (created when missing) for an address; None
    for an unknown sender."""
    contact = await find_contact(session, workspace_id, channel, address)
    if contact is None:
        return None
    org = await session.get(Organization, contact.organization_id)
    assert org is not None
    conversation = await communications.open_session(session, org, contact)
    await link_lead(session, conversation)
    return Resolution(org, contact, conversation)


async def link_lead(session: AsyncSession, conversation: ConversationSession) -> None:
    """Attach the organization's active lead to a conversation started before the lead existed."""
    if conversation.lead_id is not None:
        return
    lead = await session.scalar(
        select(Lead).where(
            Lead.workspace_id == conversation.workspace_id,
            Lead.organization_id == conversation.organization_id,
            Lead.archived_at.is_(None),
        )
    )
    if lead is not None:
        conversation.lead_id = lead.id
        await session.flush()


async def conversation_messages(
    session: AsyncSession, conversation: ConversationSession, *, limit: int | None = None
) -> list[CommunicationLog]:
    """The conversation's messages on every channel, oldest first (the last ``limit`` ones)."""
    statement = (
        select(CommunicationLog)
        .where(
            CommunicationLog.workspace_id == conversation.workspace_id,
            CommunicationLog.session_id == conversation.id,
        )
        .order_by(CommunicationLog.occurred_at.desc(), CommunicationLog.created_at.desc())
    )
    if limit is not None:
        statement = statement.limit(limit)
    return list(reversed(list(await session.scalars(statement))))


# --- Unmatched queue ----------------------------------------------------------------------------


@dataclass
class Assigned:
    log: CommunicationLog
    event: dict[str, Any]


async def assign_unmatched(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    kind: str,
    row_id: uuid.UUID,
    contact_id: uuid.UUID,
) -> Assigned:
    """Record an unmatched message in a contact's conversation. Flushes; publish after commit."""
    model: Any = UnmatchedEmail if kind == "email" else UnmatchedWhatsApp
    if kind not in ("email", "whatsapp"):
        raise AppError("invalid_channel", "Unmatched messages are email or whatsapp.", 422)
    row = await get_scoped(session, model, row_id, workspace_id)
    if row is None:
        raise AppError("unmatched_not_found", "Unmatched message not found.", 404)
    if row.resolved_at is not None:
        raise AppError("already_assigned", "This message was already assigned.", 409)
    contact = await get_scoped(session, OrganizationContact, contact_id, workspace_id)
    if contact is None:
        raise AppError("contact_not_found", "Contact not found.", 404)
    org = await session.get(Organization, contact.organization_id)
    assert org is not None
    if org.merged_into_id is not None:
        raise AppError("organization_merged", "That organization was merged.", 409)

    address = row.from_address if kind == "email" else row.from_phone
    if kind == "email" and not contact.email:
        contact.email = normalize_address("email", address)
    elif kind == "whatsapp" and not contact.phone:
        contact.phone = address
    data: dict[str, Any] = {"matched_by": "owner", "unmatched_id": str(row.id)}
    if kind == "email":
        data |= {"message_id": row.message_id, "auto_reply": row.auto_reply}
        provider_id = row.message_id[:255]
        subject = row.subject
    else:
        data |= {"kind": row.kind, "stop_request": row.stop_request, **(row.data or {})}
        provider_id = row.provider_message_id
        subject = None
    try:
        log = await communications.record_message(
            session,
            org,
            channel=kind,
            direction=Direction.INBOUND.value,
            body=row.body,
            contact=contact,
            subject=subject,
            address=address,
            provider="owner_assigned",
            provider_message_id=provider_id,
            channel_id=getattr(row, "channel_id", None),
            occurred_at=row.received_at,
            data=data,
        )
    except communications.DuplicateMessage:
        raise AppError(
            "already_recorded", "This message is already in a conversation.", 409
        ) from None
    conversation = await session.get(ConversationSession, log.session_id)
    if conversation is not None:
        await link_lead(session, conversation)
    row.resolved_at = datetime.now(UTC)
    await session.flush()
    logger.info("unmatched message assigned", extra={"kind": kind, "log_id": str(log.id)})
    return Assigned(log, inbound_event(log, auto_reply=bool(data.get("auto_reply"))))


def inbound_event(log: CommunicationLog, **extra: Any) -> dict[str, Any]:
    return {
        "workspace_id": str(log.workspace_id),
        "organization_id": str(log.organization_id),
        "contact_id": str(log.contact_id) if log.contact_id else None,
        "communication_log_id": str(log.id),
        "session_id": str(log.session_id) if log.session_id else None,
        "channel": log.channel,
        **extra,
    }


# --- message.received -> conversation pipeline ---------------------------------------------------


def session_factory() -> Any:
    """Sessions for the event hook. Tests replace this to use their transaction."""
    from app.db.session import get_sessionmaker

    return get_sessionmaker()


async def on_message_received(payload: dict[str, Any]) -> None:
    """Queue the conversation pipeline for a newly recorded inbound message."""
    from app.services.jobs import enqueue_job

    log_id = payload.get("communication_log_id")
    workspace_id = payload.get("workspace_id")
    if not log_id or not workspace_id:
        return
    async with session_factory()() as session:
        await enqueue_job(
            session,
            uuid.UUID(workspace_id),
            PROCESS_INBOUND_JOB,
            {"log_id": log_id},
        )
        await session.commit()


def register_conversation_hooks() -> None:
    """Subscribe to message.received (idempotent). Called by the API app and the worker."""
    dispatcher.subscribe(MESSAGE_RECEIVED, on_message_received)
