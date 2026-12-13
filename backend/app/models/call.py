"""Calls (16B): one row per voice call attempt, blocked ones included.

A call starts ``blocked`` (the voice policy refused it; ``decision`` says which rules failed) or
``queued``; the provider's events move it through ``ringing`` and ``in_progress`` to an end state.
``turns`` holds the transcript (encrypted at rest, 15C) and ``outcome`` what the call achieved
(16C). After the call, the person's words are written to the communication log and run through
classification and qualification like any reply (16E).
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.crypto import EncryptedText
from app.db.base import Model, TenantScopedMixin


class CallStatus(StrEnum):
    BLOCKED = "blocked"
    QUEUED = "queued"
    RINGING = "ringing"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    NO_ANSWER = "no_answer"
    BUSY = "busy"
    FAILED = "failed"
    CANCELLED = "cancelled"


ACTIVE = (CallStatus.QUEUED, CallStatus.RINGING, CallStatus.IN_PROGRESS)
ENDED = (
    CallStatus.COMPLETED,
    CallStatus.NO_ANSWER,
    CallStatus.BUSY,
    CallStatus.FAILED,
    CallStatus.CANCELLED,
)


class CallOutcome(StrEnum):
    INTERESTED = "interested"
    NOT_INTERESTED = "not_interested"
    CALLBACK = "callback"
    STOP = "stop"
    TRANSFERRED = "transferred"
    HUMAN_REQUESTED = "human_requested"
    NO_PERMISSION = "no_permission"
    NO_CONVERSATION = "no_conversation"


class Call(TenantScopedMixin, Model):
    __tablename__ = "calls"
    __table_args__ = (
        Index("ix_calls_workspace_created", "workspace_id", "created_at"),
        Index("ix_calls_provider_call", "provider", "provider_call_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organization_contacts.id", ondelete="SET NULL"), default=None, index=True
    )
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("campaigns.id", ondelete="SET NULL"), default=None
    )
    requested_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    direction: Mapped[str] = mapped_column(String(10), default="outbound")
    purpose: Mapped[str] = mapped_column(String(20), default="promotional")  # or service
    to_number: Mapped[str | None] = mapped_column(String(50), default=None)
    from_number: Mapped[str | None] = mapped_column(String(50), default=None)
    status: Mapped[str] = mapped_column(String(20), default=CallStatus.QUEUED.value, index=True)
    provider: Mapped[str | None] = mapped_column(String(50), default=None)
    provider_call_id: Mapped[str | None] = mapped_column(String(255), default=None)
    # The policy decision: {"allowed": bool, "rules": [{"rule", "ok", "message"}]}.
    decision: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    # The script state (16C): stage, questions asked, answers.
    state: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    # [{"speaker": "agent"|"person", "text": ...}] as JSON, encrypted at rest.
    turns: Mapped[str] = mapped_column(EncryptedText, default="[]")
    outcome: Mapped[str | None] = mapped_column(String(30), default=None)
    summary: Mapped[str | None] = mapped_column(Text, default=None)
    callback_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, default=None)
    recording_url: Mapped[str | None] = mapped_column(Text, default=None)
    recording_expires_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    error: Mapped[str | None] = mapped_column(Text, default=None)
    communication_log_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("communication_logs.id", ondelete="SET NULL"), default=None
    )
