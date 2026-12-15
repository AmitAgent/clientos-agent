"""Notifications for the owner (12B, 12E).

``notifications``: one row per user and event. It shows in the app once ``deliver_after`` has
passed (immediately, or after quiet hours, or at a demo reminder's time) and is emailed according
to the user's preferences: ``email_status`` is ``pending`` (send now), ``deferred`` (send at
``deliver_after``, together with others due then as one digest), ``sent``, ``skipped`` (the
preferences say no) or ``failed``. ``pushed_at`` records the realtime push (12D).

``notification_preferences``: one row per user; defaults apply when there is none.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class EmailStatus(StrEnum):
    PENDING = "pending"
    DEFERRED = "deferred"
    SENT = "sent"
    SKIPPED = "skipped"
    FAILED = "failed"


class Notification(TenantScopedMixin, Model):
    __tablename__ = "notifications"
    __table_args__ = (
        Index("ix_notifications_user_unread", "user_id", "read_at", "deliver_after"),
        Index("ix_notifications_email_due", "email_status", "deliver_after"),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), default=None, index=True
    )
    intervention_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("human_interventions.id", ondelete="CASCADE"), default=None
    )
    demo_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("demos.id", ondelete="CASCADE"), default=None
    )
    kind: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text, default="")
    link: Mapped[str | None] = mapped_column(String(500), default=None)
    urgency: Mapped[str] = mapped_column(String(10), default="normal")
    deliver_after: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    pushed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    email_status: Mapped[str] = mapped_column(String(10), default=EmailStatus.PENDING.value)
    emailed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    email_error: Mapped[str | None] = mapped_column(Text, default=None)
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class NotificationPreference(Model):
    __tablename__ = "notification_preferences"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), unique=True
    )
    email_enabled: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    # Where owner emails go; empty means the account's email address.
    email_address: Mapped[str | None] = mapped_column(String(320), default=None)
    # Emails only for this urgency and above (low, normal, high).
    email_min_urgency: Mapped[str] = mapped_column(
        String(10), default="normal", server_default="normal"
    )
    # Quiet hours in the user's time zone: everything but high urgency waits until they end.
    quiet_start_hour: Mapped[int] = mapped_column(Integer, default=21, server_default="21")
    quiet_end_hour: Mapped[int] = mapped_column(Integer, default=8, server_default="8")
    timezone: Mapped[str] = mapped_column(
        String(50), default="Asia/Kolkata", server_default="Asia/Kolkata"
    )
    # Deferred notifications due together go out as one digest email.
    digest: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
