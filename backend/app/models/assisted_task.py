"""Human-assisted tasks (10C; website forms and LinkedIn reuse them in 17B, 17C).

When a message is approved but may not be sent automatically (WhatsApp without the contact's
opt-in), dispatch creates a task instead: the owner sends it by hand from their own phone using the
click-to-chat ``link`` with the draft text filled in, then marks it done, which records the message
as sent. Dismissing returns the draft to approved.
"""

import uuid
from datetime import datetime
from enum import StrEnum

from sqlalchemy import DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class TaskStatus(StrEnum):
    OPEN = "open"
    DONE = "done"
    DISMISSED = "dismissed"


def _set_null(table: str) -> Mapped[uuid.UUID | None]:
    return mapped_column(ForeignKey(f"{table}.id", ondelete="SET NULL"), default=None)


class AssistedTask(TenantScopedMixin, Model):
    __tablename__ = "assisted_tasks"
    __table_args__ = (Index("ix_assisted_tasks_status", "workspace_id", "status", "created_at"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    contact_id: Mapped[uuid.UUID | None] = _set_null("organization_contacts")
    draft_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("message_drafts.id", ondelete="CASCADE"), default=None, index=True
    )
    campaign_id: Mapped[uuid.UUID | None] = _set_null("campaigns")
    decision_id: Mapped[uuid.UUID | None] = _set_null("send_decisions")
    channel: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default=TaskStatus.OPEN.value)
    title: Mapped[str] = mapped_column(String(300))
    # Why it was not sent automatically.
    reason: Mapped[str] = mapped_column(Text)
    address: Mapped[str | None] = mapped_column(String(320), default=None)
    body: Mapped[str] = mapped_column(Text)
    link: Mapped[str | None] = mapped_column(Text, default=None)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    completed_by_id: Mapped[uuid.UUID | None] = _set_null("users")
    communication_log_id: Mapped[uuid.UUID | None] = _set_null("communication_logs")
