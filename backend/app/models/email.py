"""Email delivery events and unmatched inbound mail (9E, 9G).

* ``email_events``: one row per provider event applied (bounce, complaint, delivery). The
  provider's event id is unique per provider, so a webhook delivered twice is applied once.
  Soft bounces are counted from these rows.
* ``unmatched_emails``: inbound mail that could not be tied to an organization. The owner sorts
  them out (assigning one is Phase 11).
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.crypto import EncryptedText
from app.db.base import Model, TenantScopedMixin


class EmailEventKind(StrEnum):
    DELIVERED = "delivered"
    HARD_BOUNCE = "hard_bounce"
    SOFT_BOUNCE = "soft_bounce"
    COMPLAINT = "complaint"


class EmailEvent(TenantScopedMixin, Model):
    __tablename__ = "email_events"
    __table_args__ = (
        UniqueConstraint("provider", "event_id", "address", name="uq_email_events_provider_event"),
        Index("ix_email_events_address_kind", "workspace_id", "address", "kind"),
    )

    provider: Mapped[str] = mapped_column(String(50))
    # The provider's id for the notification (SNS MessageId for SES).
    event_id: Mapped[str] = mapped_column(String(255))
    kind: Mapped[str] = mapped_column(String(20))
    address: Mapped[str] = mapped_column(String(320))
    communication_log_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("communication_logs.id", ondelete="SET NULL"), default=None, index=True
    )
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), default=None, index=True
    )
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    detail: Mapped[str | None] = mapped_column(Text, default=None)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class UnmatchedEmail(TenantScopedMixin, Model):
    __tablename__ = "unmatched_emails"
    __table_args__ = (UniqueConstraint("workspace_id", "message_id"),)

    message_id: Mapped[str] = mapped_column(String(500))
    from_address: Mapped[str] = mapped_column(String(320))
    to_address: Mapped[str | None] = mapped_column(String(320), default=None)
    subject: Mapped[str | None] = mapped_column(String(500), default=None)
    body: Mapped[str] = mapped_column(EncryptedText, default="")  # encrypted (15C)
    source: Mapped[str] = mapped_column(String(50))
    auto_reply: Mapped[bool] = mapped_column(default=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    headers: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
