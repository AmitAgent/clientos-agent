"""Conversation intelligence records (11B-11C).

``message_classifications``: one row per inbound message: the label the rules or the classifier
gave it, the confidence and the exact words it rests on, an objection type (11F), whether a person
should review it, and what the system did about it (``actions``: the decline handler's path, a
reply drafted or a handover flag). The owner may correct the label (``corrected_label``).
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class Label(StrEnum):
    INTERESTED = "interested"
    NOT_INTERESTED = "not_interested"
    QUESTION = "question"
    PRICING_REQUEST = "pricing_request"
    DEMO_REQUEST = "demo_request"
    CUSTOM_DEV_REQUEST = "custom_dev_request"
    COMPLAINT = "complaint"
    OPT_OUT = "opt_out"
    OUT_OF_OFFICE = "out_of_office"
    WRONG_CONTACT = "wrong_contact"
    AUTO_REPLY = "auto_reply"
    OTHER = "other"


class Objection(StrEnum):
    TOO_EXPENSIVE = "too_expensive"
    NO_TIME = "no_time"
    HAVE_SOLUTION = "have_solution"
    NOT_NEEDED = "not_needed"
    NEED_APPROVAL = "need_approval"
    TRUST_PRIVACY = "trust_privacy"
    OTHER = "other"


class MessageClassification(TenantScopedMixin, Model):
    __tablename__ = "message_classifications"
    __table_args__ = (
        Index("uq_message_classifications_log", "communication_log_id", unique=True),
        Index("ix_message_classifications_session", "workspace_id", "session_id"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversation_sessions.id", ondelete="SET NULL"), default=None
    )
    communication_log_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("communication_logs.id", ondelete="CASCADE")
    )
    label: Mapped[str] = mapped_column(String(30))
    # The model's own label when a low confidence changed it (11B); else the same as label.
    raw_label: Mapped[str] = mapped_column(String(30))
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    evidence: Mapped[str | None] = mapped_column(Text, default=None)
    objection: Mapped[str | None] = mapped_column(String(30), default=None)
    language: Mapped[str | None] = mapped_column(String(10), default=None)
    source: Mapped[str] = mapped_column(String(10))  # rule, model, none
    reason: Mapped[str | None] = mapped_column(Text, default=None)
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    corrected_label: Mapped[str | None] = mapped_column(String(30), default=None)
    corrected_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    corrected_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # [{"step": "decline", "path": "opt_out", ...}, {"step": "reply", ...}] in order.
    actions: Mapped[list[Any]] = mapped_column(JSONB, default=list, server_default="[]")
    # The lead qualification (12A), when it ran.
    qualification: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    execution_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_executions.id", ondelete="SET NULL"), default=None
    )

    @property
    def effective_label(self) -> str:
        return self.corrected_label or self.label
