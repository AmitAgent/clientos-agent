"""Inbound SMS, Messenger and Instagram messages from a sender no contact has yet (17A, 17D).

The owner assigns one to a contact (``POST /communications/inbound/{row_id}/assign``): for
Messenger and Instagram that stores the sender's id on the contact, so their next messages are
matched, and the message joins the contact's conversation.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.crypto import EncryptedText
from app.db.base import Model, TenantScopedMixin


class UnmatchedInbound(TenantScopedMixin, Model):
    __tablename__ = "unmatched_inbound"
    __table_args__ = (UniqueConstraint("workspace_id", "channel", "provider_message_id"),)

    channel_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("communication_channels.id", ondelete="SET NULL"), default=None
    )
    channel: Mapped[str] = mapped_column(String(20))  # sms, messenger, instagram
    provider_message_id: Mapped[str] = mapped_column(String(255))
    sender: Mapped[str] = mapped_column(String(100))  # phone, or the page-scoped id
    body: Mapped[str] = mapped_column(EncryptedText, default="")
    stop_request: Mapped[bool] = mapped_column(default=False)
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    communication_log_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("communication_logs.id", ondelete="SET NULL"), default=None
    )
