"""Demos (12G): a demo the owner agreed with an organization, its reminder and calendar file."""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class DemoStatus(StrEnum):
    SCHEDULED = "scheduled"
    COMPLETED = "completed"
    CANCELLED = "cancelled"
    NO_SHOW = "no_show"


class DemoMode(StrEnum):
    ONLINE = "online"
    IN_PERSON = "in_person"
    PHONE = "phone"


class Demo(TenantScopedMixin, Model):
    __tablename__ = "demos"
    __table_args__ = (Index("ix_demos_upcoming", "workspace_id", "status", "scheduled_at"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    lead_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("leads.id", ondelete="SET NULL"), default=None, index=True
    )
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organization_contacts.id", ondelete="SET NULL"), default=None
    )
    intervention_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("human_interventions.id", ondelete="SET NULL"), default=None
    )
    scheduled_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    duration_minutes: Mapped[int] = mapped_column(Integer, default=30)
    mode: Mapped[str] = mapped_column(String(20), default=DemoMode.ONLINE.value)
    location: Mapped[str | None] = mapped_column(String(500), default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    status: Mapped[str] = mapped_column(String(20), default=DemoStatus.SCHEDULED.value)
    # The ICS file keeps one UID per demo, and SEQUENCE grows with every change.
    sequence: Mapped[int] = mapped_column(Integer, default=0)
    reminder_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
