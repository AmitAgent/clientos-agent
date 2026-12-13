"""Client feedback (18C).

Two kinds kept apart: ``client`` feedback is what the client said (verified when the owner
confirms where it came from), ``internal`` is the team's own assessment and is never exported.
A testimonial may be used outside only with recorded permission: who gave it, when, and for what
scope (``case_study``, ``website``, ``proposal``, or ``any``).
"""

import uuid
from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.crypto import EncryptedText
from app.db.base import Model, TenantScopedMixin


class FeedbackKind(StrEnum):
    CLIENT = "client"
    INTERNAL = "internal"


PUBLISH_SCOPES = ("case_study", "website", "proposal", "any")


class ClientFeedback(TenantScopedMixin, Model):
    __tablename__ = "client_feedback"

    client_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clients.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), default=None
    )
    kind: Mapped[str] = mapped_column(String(20), default=FeedbackKind.CLIENT.value)
    body: Mapped[str] = mapped_column(EncryptedText)
    rating: Mapped[int | None] = mapped_column(Integer, default=None)  # 1-5
    author_name: Mapped[str | None] = mapped_column(String(200), default=None)
    author_role: Mapped[str | None] = mapped_column(String(200), default=None)
    source: Mapped[str] = mapped_column(String(40), default="owner")  # email, call, form, owner
    verified: Mapped[bool] = mapped_column(Boolean, default=False)
    verified_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    publish_permitted: Mapped[bool] = mapped_column(Boolean, default=False)
    publish_scope: Mapped[str | None] = mapped_column(String(20), default=None)
    permission_date: Mapped[date | None] = mapped_column(Date, default=None)
    permission_by: Mapped[str | None] = mapped_column(String(200), default=None)
    permission_note: Mapped[str | None] = mapped_column(Text, default=None)
    permission_withdrawn_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )

    def may_publish(self, scope: str) -> bool:
        return (
            self.kind == FeedbackKind.CLIENT.value
            and self.verified
            and self.publish_permitted
            and self.permission_date is not None
            and self.permission_withdrawn_at is None
            and self.publish_scope in (scope, "any")
        )
