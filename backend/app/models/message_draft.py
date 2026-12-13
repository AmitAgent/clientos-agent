"""Outreach message drafts (8E, 8F).

Every draft is a version in a lineage: an edit inserts version + 1 and marks the old row
``is_current=False``. Status: ``draft`` (being written) -> ``pending_approval`` -> ``approved``
or ``rejected``; ``approved`` -> ``queued`` -> ``sent`` happens only through dispatch (8G).
Editing an approved draft makes a new version back at ``pending_approval``.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class DraftStatus(StrEnum):
    DRAFT = "draft"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    QUEUED = "queued"
    SENT = "sent"
    CANCELLED = "cancelled"  # withdrawn while queued: the person unsubscribed (9D)


class DraftOrigin(StrEnum):
    AI = "ai"
    HUMAN = "human"


class MessageKind(StrEnum):
    FIRST_TOUCH = "first_touch"
    FOLLOW_UP = "follow_up"
    REPLY = "reply"
    CLIENT_SUCCESS = "client_success"  # an answer to an existing client (18H), never sales


def _set_null(table: str) -> Mapped[uuid.UUID | None]:
    return mapped_column(ForeignKey(f"{table}.id", ondelete="SET NULL"), default=None)


class MessageDraft(TenantScopedMixin, Model):
    __tablename__ = "message_drafts"
    __table_args__ = (
        Index("uq_message_drafts_lineage_version", "lineage_id", "version", unique=True),
        Index("ix_message_drafts_campaign_status", "workspace_id", "campaign_id", "status"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    contact_id: Mapped[uuid.UUID | None] = _set_null("organization_contacts")
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"), default=None
    )
    target_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("campaign_targets.id", ondelete="CASCADE"), default=None, index=True
    )
    channel: Mapped[str] = mapped_column(String(20))
    language: Mapped[str] = mapped_column(String(5), default="en")
    kind: Mapped[str] = mapped_column(String(20), default=MessageKind.FIRST_TOUCH.value)
    lineage_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), default=uuid.uuid4)
    version: Mapped[int] = mapped_column(Integer, default=1)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    status: Mapped[str] = mapped_column(String(20), default=DraftStatus.PENDING_APPROVAL.value)
    subject: Mapped[str | None] = mapped_column(String(500), default=None)
    body: Mapped[str] = mapped_column(Text)
    # The single question the message asks, and the facts it used (claim ids and texts).
    question: Mapped[str | None] = mapped_column(Text, default=None)
    facts: Mapped[list[Any]] = mapped_column(JSONB, default=list, server_default="[]")
    # Guardrail result (6J): {"violations": [...], "judge": bool}.
    lint: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    edited: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    execution_id: Mapped[uuid.UUID | None] = _set_null("agent_executions")
    created_by_id: Mapped[uuid.UUID | None] = _set_null("users")
    approved_by_id: Mapped[uuid.UUID | None] = _set_null("users")
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    rejected_by_id: Mapped[uuid.UUID | None] = _set_null("users")
    rejected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    rejection_reason: Mapped[str | None] = mapped_column(Text, default=None)
    queued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # The message dispatch created (no foreign key: communication_logs points back here).
    communication_log_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), default=None)
    # WhatsApp (10B): the approved template this message is sent as, and its {{n}} values.
    whatsapp_template_id: Mapped[uuid.UUID | None] = _set_null("whatsapp_templates")
    template_params: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    # Conversation replies (11E, 12F): the conversation and the message answered, and who wrote it.
    # ``ai`` drafts stop while the conversation is paused (taken over); ``human`` ones do not.
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversation_sessions.id", ondelete="SET NULL"), default=None, index=True
    )
    reply_to_log_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), default=None)
    origin: Mapped[str] = mapped_column(String(10), default="ai", server_default="ai")


class SendDecision(TenantScopedMixin, Model):
    """Every allow and deny of the send policy (8G), with each rule's result."""

    __tablename__ = "send_decisions"
    __table_args__ = (Index("ix_send_decisions_org_created", "organization_id", "created_at"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE")
    )
    contact_id: Mapped[uuid.UUID | None] = _set_null("organization_contacts")
    draft_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("message_drafts.id", ondelete="CASCADE"), default=None, index=True
    )
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"), default=None
    )
    channel: Mapped[str] = mapped_column(String(20))
    allowed: Mapped[bool] = mapped_column(Boolean)
    # [{"rule": ..., "ok": bool, "message": ...}] for every rule evaluated.
    rules: Mapped[list[Any]] = mapped_column(JSONB, default=list, server_default="[]")
    reason: Mapped[str | None] = mapped_column(Text, default=None)
    actor_id: Mapped[uuid.UUID | None] = _set_null("users")
