"""Unified communication records (8B): channels, conversation sessions and message logs.

* ``communication_channels``: a configured way to send (an email sender, a WhatsApp number):
  its kind, provider, sender identity and whether it is active. Providers arrive in Phase 9-10.
* ``conversation_sessions``: one conversation with an organization (and usually a contact and
  its lead), across channels. ``ai_paused`` stops automatic replies (the send policy, 8G, checks
  it); ``summary`` is filled by conversation intelligence (11).
* ``communication_logs``: every message in or out on any channel, with the provider's message id
  (unique per channel kind), status and timestamps. The organization's communications timeline is
  these rows in time order.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.crypto import EncryptedText
from app.db.base import Model, TenantScopedMixin


class ChannelStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"


class SessionStatus(StrEnum):
    OPEN = "open"
    CLOSED = "closed"


class Direction(StrEnum):
    OUTBOUND = "outbound"
    INBOUND = "inbound"


class MessageStatus(StrEnum):
    QUEUED = "queued"
    SENT = "sent"
    DELIVERED = "delivered"
    READ = "read"
    FAILED = "failed"
    BOUNCED = "bounced"
    RECEIVED = "received"
    # Email (9A-9E): handed to the provider but not confirmed (a retry must not send again), a
    # spam complaint after delivery, and withdrawn before sending (unsubscribe, consent change).
    SENDING = "sending"
    COMPLAINED = "complained"
    CANCELLED = "cancelled"


class CommunicationChannel(TenantScopedMixin, Model):
    __tablename__ = "communication_channels"

    kind: Mapped[str] = mapped_column(String(20))  # email, whatsapp, sms, voice
    name: Mapped[str] = mapped_column(String(200))
    provider: Mapped[str] = mapped_column(String(50), default="none")
    # The From address or the sending phone number, and the display name.
    sender_address: Mapped[str | None] = mapped_column(String(320), default=None)
    sender_name: Mapped[str | None] = mapped_column(String(200), default=None)
    status: Mapped[str] = mapped_column(String(20), default=ChannelStatus.ACTIVE.value)
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


def UUID_FK(table: str) -> ForeignKey:  # noqa: N802
    return ForeignKey(f"{table}.id", ondelete="SET NULL")


def _org_fk() -> Mapped[uuid.UUID]:
    return mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)


def _contact_fk() -> Mapped[uuid.UUID | None]:
    return mapped_column(
        ForeignKey("organization_contacts.id", ondelete="SET NULL"), default=None, index=True
    )


class ConversationSession(TenantScopedMixin, Model):
    __tablename__ = "conversation_sessions"

    organization_id: Mapped[uuid.UUID] = _org_fk()
    contact_id: Mapped[uuid.UUID | None] = _contact_fk()
    lead_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("leads.id", ondelete="SET NULL"), default=None, index=True
    )
    status: Mapped[str] = mapped_column(String(20), default=SessionStatus.OPEN.value)
    ai_paused: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    ai_paused_reason: Mapped[str | None] = mapped_column(Text, default=None)
    summary: Mapped[str | None] = mapped_column(Text, default=None)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # The contact's latest message in: WhatsApp's 24-hour service window runs from here (10D).
    last_inbound_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # Conversation intelligence (11C-11E): something a person must look at (an ambiguous decline,
    # a question the AI may not answer), and the rolling memory (11D): requirements, objections
    # and contact preferences, each with the messages it came from, plus how many messages the
    # summary covers.
    needs_attention: Mapped[bool] = mapped_column(
        Boolean, default=False, server_default=text("false")
    )
    attention_reason: Mapped[str | None] = mapped_column(Text, default=None)
    memory: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    summarized_messages: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    summarized_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class CommunicationLog(TenantScopedMixin, Model):
    __tablename__ = "communication_logs"
    __table_args__ = (
        Index(
            "uq_communication_logs_provider_message",
            "channel",
            "provider_message_id",
            unique=True,
            postgresql_where=text("provider_message_id IS NOT NULL"),
        ),
        Index("ix_communication_logs_org_time", "workspace_id", "organization_id", "occurred_at"),
        # Analytics (19A): counts by direction and channel over a date range.
        Index(
            "ix_communication_logs_analytics",
            "workspace_id",
            "direction",
            "occurred_at",
            "channel",
        ),
    )

    organization_id: Mapped[uuid.UUID] = _org_fk()
    contact_id: Mapped[uuid.UUID | None] = _contact_fk()
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversation_sessions.id", ondelete="SET NULL"), default=None, index=True
    )
    channel_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("communication_channels.id", ondelete="SET NULL"), default=None
    )
    channel: Mapped[str] = mapped_column(String(20))  # email, whatsapp, sms, voice
    direction: Mapped[str] = mapped_column(String(10))
    status: Mapped[str] = mapped_column(String(20), default=MessageStatus.QUEUED.value)
    provider: Mapped[str | None] = mapped_column(String(50), default=None)
    provider_message_id: Mapped[str | None] = mapped_column(String(255), default=None)
    # The other side's address (to for outbound, from for inbound) and ours.
    address: Mapped[str | None] = mapped_column(String(320), default=None)
    sender_address: Mapped[str | None] = mapped_column(String(320), default=None)
    subject: Mapped[str | None] = mapped_column(String(500), default=None)
    body: Mapped[str] = mapped_column(EncryptedText, default="")  # encrypted (15C)
    error: Mapped[str | None] = mapped_column(Text, default=None)
    # Where an outbound message came from (8F, 8C); set by dispatch.
    draft_id: Mapped[uuid.UUID | None] = mapped_column(UUID_FK("message_drafts"), default=None)
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(UUID_FK("campaigns"), default=None)
    # When the message happened: sent or received (queued: when it was queued). Timeline order.
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    received_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
