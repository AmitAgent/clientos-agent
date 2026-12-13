"""Support tickets and service renewals (18F).

Tickets move open → in_progress → waiting (on the client) → resolved → closed (reopen goes back
to open). Renewals are hosting, maintenance, domain or certificate dates; the owner is reminded
``RENEWAL_NOTICE_DAYS`` before each (once per renewal date).
"""

import uuid
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import Date, DateTime, ForeignKey, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class TicketStatus(StrEnum):
    OPEN = "open"
    IN_PROGRESS = "in_progress"
    WAITING = "waiting"
    RESOLVED = "resolved"
    CLOSED = "closed"


TICKET_MOVES: dict[str, set[str]] = {
    "open": {"in_progress", "waiting", "resolved", "closed"},
    "in_progress": {"waiting", "resolved", "open"},
    "waiting": {"in_progress", "resolved", "open"},
    "resolved": {"closed", "open"},
    "closed": {"open"},
}


class SupportTicket(TenantScopedMixin, Model):
    __tablename__ = "support_tickets"

    client_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clients.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), default=None
    )
    communication_log_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("communication_logs.id", ondelete="SET NULL"), default=None
    )
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text, default="")
    priority: Mapped[str] = mapped_column(String(10), default="normal")  # low, normal, high
    status: Mapped[str] = mapped_column(String(20), default=TicketStatus.OPEN.value)
    resolution: Mapped[str | None] = mapped_column(Text, default=None)
    opened_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class RenewalKind(StrEnum):
    HOSTING = "hosting"
    MAINTENANCE = "maintenance"
    DOMAIN = "domain"
    CERTIFICATE = "certificate"
    LICENSE = "license"


class ServiceRenewal(TenantScopedMixin, Model):
    __tablename__ = "service_renewals"

    client_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clients.id", ondelete="CASCADE"), index=True
    )
    project_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("projects.id", ondelete="SET NULL"), default=None
    )
    kind: Mapped[str] = mapped_column(String(20))
    description: Mapped[str] = mapped_column(String(300))
    renews_on: Mapped[date] = mapped_column(Date, index=True)
    amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), default=None)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    notified_for: Mapped[date | None] = mapped_column(Date, default=None)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    notes: Mapped[str] = mapped_column(Text, default="")
