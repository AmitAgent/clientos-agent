"""WhatsApp templates and unmatched inbound messages (10B, 10D).

* ``whatsapp_templates``: the workspace's message templates as the provider knows them (synced
  and submitted, 10B). A business-initiated message must use an ``approved`` one. ``variables``
  maps each ``{{n}}`` in the body, in order, to where its value comes from
  (``services/whatsapp_templates.py``, ``VARIABLE_SOURCES``). ``cost_note`` records what one
  message costs (Meta charges per delivered template message by category and country).
* ``unmatched_whatsapp``: messages from numbers no contact has. Only the media type is kept for
  media, never the media itself.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.crypto import EncryptedText
from app.db.base import Model, TenantScopedMixin


class TemplateStatus(StrEnum):
    PENDING = "pending"
    APPROVED = "approved"
    REJECTED = "rejected"
    PAUSED = "paused"
    DISABLED = "disabled"
    # The provider no longer lists it (deleted there).
    MISSING = "missing"


class TemplateCategory(StrEnum):
    MARKETING = "marketing"
    UTILITY = "utility"
    AUTHENTICATION = "authentication"


class WhatsAppTemplate(TenantScopedMixin, Model):
    __tablename__ = "whatsapp_templates"
    __table_args__ = (UniqueConstraint("workspace_id", "channel_id", "name", "language"),)

    channel_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("communication_channels.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(512))
    language: Mapped[str] = mapped_column(String(15))
    category: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default=TemplateStatus.PENDING.value)
    body: Mapped[str] = mapped_column(Text, default="")
    variables: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
    provider_template_id: Mapped[str | None] = mapped_column(String(100), default=None)
    rejection_reason: Mapped[str | None] = mapped_column(Text, default=None)
    cost_note: Mapped[str | None] = mapped_column(Text, default=None)
    submitted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class UnmatchedWhatsApp(TenantScopedMixin, Model):
    __tablename__ = "unmatched_whatsapp"
    __table_args__ = (UniqueConstraint("workspace_id", "provider_message_id"),)

    channel_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("communication_channels.id", ondelete="SET NULL"), default=None
    )
    provider_message_id: Mapped[str] = mapped_column(String(255))
    from_phone: Mapped[str] = mapped_column(String(32))
    profile_name: Mapped[str | None] = mapped_column(String(200), default=None)
    kind: Mapped[str] = mapped_column(String(20))
    body: Mapped[str] = mapped_column(EncryptedText, default="")  # encrypted (15C)
    stop_request: Mapped[bool] = mapped_column(default=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
