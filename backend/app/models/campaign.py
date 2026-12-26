"""Campaigns and their targets (8C).

A campaign sends one kind of first touch on one channel to a set of organizations. Each
organization appears at most once per campaign (unique). A target that the consent gate (8A)
blocks is ``skipped`` with the gate's reason; it is never drafted or sent.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class CampaignStatus(StrEnum):
    DRAFT = "draft"
    ACTIVE = "active"
    PAUSED = "paused"
    COMPLETED = "completed"
    ARCHIVED = "archived"


class TargetStatus(StrEnum):
    PENDING = "pending"
    DRAFTED = "drafted"
    APPROVED = "approved"
    SENT = "sent"
    REPLIED = "replied"
    DECLINED = "declined"
    SKIPPED = "skipped"


class Campaign(TenantScopedMixin, Model):
    __tablename__ = "campaigns"

    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str | None] = mapped_column(Text, default=None)
    channel: Mapped[str] = mapped_column(String(20))
    # The existing product this campaign introduces; NULL for a custom-software campaign.
    product_key: Mapped[str | None] = mapped_column(String(50), default=None)
    status: Mapped[str] = mapped_column(String(20), default=CampaignStatus.DRAFT.value)
    language: Mapped[str] = mapped_column(String(5), default="en")
    # At most this many messages a day for this campaign (the workspace cap also applies, 8G).
    daily_cap: Mapped[int] = mapped_column(Integer, default=20)
    # Local hours (Asia/Kolkata) in which sends are allowed, [start, end).
    window_start_hour: Mapped[int] = mapped_column(Integer, default=10)
    window_end_hour: Mapped[int] = mapped_column(Integer, default=18)
    # The organization filters targets were picked with (shown again in the UI).
    criteria: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    # Voice campaigns (16F): the call script, {"purpose", "questions", "language"} (16C).
    voice_script: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    paused_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # Why it was paused when the system paused it (deliverability, 9H); cleared on resume.
    pause_reason: Mapped[str | None] = mapped_column(Text, default=None)
    # Spam complaints received for this campaign's messages (9E).
    complaint_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class CampaignTarget(TenantScopedMixin, Model):
    __tablename__ = "campaign_targets"
    __table_args__ = (UniqueConstraint("campaign_id", "organization_id"),)

    campaign_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("campaigns.id", ondelete="CASCADE"), index=True
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organization_contacts.id", ondelete="SET NULL"), default=None
    )
    status: Mapped[str] = mapped_column(String(20), default=TargetStatus.PENDING.value)
    # Why it was skipped: the consent gate's block codes and messages (8A).
    skip_reason: Mapped[str | None] = mapped_column(Text, default=None)
    blocks: Mapped[list[Any]] = mapped_column(JSONB, default=list, server_default="[]")
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
