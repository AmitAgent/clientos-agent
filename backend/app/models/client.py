"""Clients (18A): an organization that bought something.

Converting a lead creates one ``Client`` per organization, links the people (``ClientContact``)
and starts the relationship history (``ClientRelationshipEntry``). Nothing is copied: the
organization, its lead, messages, proposals and demos stay where they are and the client points
at them, so every earlier record stays reachable. A conversion can be reverted (the lead returns
to the stage it was converted from); the client row is kept with ``reverted_at`` set.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class ClientStatus(StrEnum):
    ACTIVE = "active"
    PAUSED = "paused"  # no current project or contract, still a client
    FORMER = "former"
    REVERTED = "reverted"  # the conversion was undone


class Client(TenantScopedMixin, Model):
    __tablename__ = "clients"
    __table_args__ = (
        # One live client per organization; reverted rows stay for the record.
        Index(
            "uq_clients_organization_live",
            "organization_id",
            unique=True,
            postgresql_where="reverted_at IS NULL",
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    lead_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("leads.id", ondelete="SET NULL"), default=None
    )
    name: Mapped[str] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(20), default=ClientStatus.ACTIVE.value)
    converted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    converted_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    converted_from_stage: Mapped[str | None] = mapped_column(String(30), default=None)
    proposal_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("solution_proposals.id", ondelete="SET NULL"), default=None
    )
    notes: Mapped[str] = mapped_column(Text, default="")
    reverted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    revert_reason: Mapped[str | None] = mapped_column(Text, default=None)


class ClientContact(TenantScopedMixin, Model):
    __tablename__ = "client_contacts"
    __table_args__ = (UniqueConstraint("client_id", "contact_id"),)

    client_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clients.id", ondelete="CASCADE"), index=True
    )
    contact_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organization_contacts.id", ondelete="CASCADE")
    )
    role: Mapped[str] = mapped_column(String(40), default="stakeholder")  # primary, billing, ...
    is_primary: Mapped[bool] = mapped_column(Boolean, default=False)


class RelationshipKind(StrEnum):
    CONVERTED = "converted"
    REVERTED = "reverted"
    NOTE = "note"
    MEETING = "meeting"
    PROJECT = "project"
    MILESTONE = "milestone"
    INVOICE = "invoice"
    PAYMENT = "payment"
    TICKET = "ticket"
    RENEWAL = "renewal"
    FEEDBACK = "feedback"


class ClientRelationshipEntry(TenantScopedMixin, Model):
    """One event in the client relationship. ``ref_type`` and ``ref_id`` point at the record it
    is about (a project, invoice, ticket...), so the client memory (18G) can cite it."""

    __tablename__ = "client_relationship_history"
    __table_args__ = (Index("ix_client_history_client_time", "client_id", "occurred_at"),)

    client_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(20))
    summary: Mapped[str] = mapped_column(Text)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ref_type: Mapped[str | None] = mapped_column(String(40), default=None)
    ref_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
