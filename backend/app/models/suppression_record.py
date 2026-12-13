"""Suppression records (8A): who must not be contacted, on which channel.

A record blocks one normalized identifier (an email address, a phone number in E.164, an email
domain, or a whole organization) on one channel or on ``any`` channel. Records are never deleted:
removing one sets ``removed_at`` with who removed it and why. At most one *active* record exists
per (workspace, channel, identifier type, value).
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class Channel(StrEnum):
    EMAIL = "email"
    WHATSAPP = "whatsapp"
    SMS = "sms"
    VOICE = "voice"
    # 17B-17D: a website contact form and LinkedIn are always sent by a person (human-assisted);
    # Facebook Messenger and Instagram only answer people who wrote first.
    FORM = "form"
    LINKEDIN = "linkedin"
    MESSENGER = "messenger"
    INSTAGRAM = "instagram"


MANUAL_CHANNELS = (Channel.FORM, Channel.LINKEDIN)
SOCIAL_CHANNELS = (Channel.MESSENGER, Channel.INSTAGRAM)


class SuppressionChannel(StrEnum):
    ANY = "any"
    EMAIL = "email"
    WHATSAPP = "whatsapp"
    SMS = "sms"
    VOICE = "voice"
    FORM = "form"
    LINKEDIN = "linkedin"
    MESSENGER = "messenger"
    INSTAGRAM = "instagram"


class IdentifierType(StrEnum):
    EMAIL = "email"
    PHONE = "phone"
    DOMAIN = "domain"
    ORGANIZATION = "organization"


class SuppressionSource(StrEnum):
    OWNER = "owner"
    UNSUBSCRIBE = "unsubscribe"
    REPLY = "reply"
    BOUNCE = "bounce"
    COMPLAINT = "complaint"
    IMPORT = "import"
    LEAD_STAGE = "lead_stage"
    ERASURE = "erasure"  # 15C: kept after a contact's personal data is erased


class SuppressionRecord(TenantScopedMixin, Model):
    __tablename__ = "suppression_records"
    __table_args__ = (
        Index(
            "uq_suppression_records_active",
            "workspace_id",
            "channel",
            "identifier_type",
            "value",
            unique=True,
            postgresql_where=text("removed_at IS NULL"),
        ),
        Index("ix_suppression_records_lookup", "workspace_id", "identifier_type", "value"),
    )

    channel: Mapped[str] = mapped_column(String(20), default=SuppressionChannel.ANY.value)
    identifier_type: Mapped[str] = mapped_column(String(20))
    # Normalized: lower-case email, E.164 phone, lower-case domain, or the organization's id.
    value: Mapped[str] = mapped_column(String(320))
    # Set for organization records, and for others when known (shown in the organization).
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), default=None, index=True
    )
    reason: Mapped[str] = mapped_column(Text)
    source: Mapped[str] = mapped_column(String(30), default=SuppressionSource.OWNER.value)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    removed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    removal_reason: Mapped[str | None] = mapped_column(Text, default=None)
