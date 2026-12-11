"""Leads and their activity timeline (7A).

The pipeline stage lives on ``leads``, never on ``organizations`` (roadmap decision "one active
lead per organization"). An organization has at most one *active* lead (``archived_at`` is null);
a partial unique index enforces it. Allowed stage moves are in ``app/services/lead_stages.py``.

``lead_activities`` is the append-only timeline: every change to a lead writes one row.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class Lead(TenantScopedMixin, Model):
    __tablename__ = "leads"
    __table_args__ = (
        Index(
            "uq_leads_active_organization",
            "workspace_id",
            "organization_id",
            unique=True,
            postgresql_where=text("archived_at IS NULL"),
        ),
        Index("ix_leads_workspace_stage", "workspace_id", "stage"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    stage: Mapped[str] = mapped_column(String(30))
    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None, index=True
    )
    # How the lead came in: discovery, import, manual, backfill...
    source: Mapped[str] = mapped_column(String(50), default="manual")
    # The reason given for the current stage, when it needs one (rejected, do not contact).
    stage_reason: Mapped[str | None] = mapped_column(Text, default=None)
    stage_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    # Set when the lead stops being the organization's active lead (for example after a merge
    # left the winner with two). Archived leads keep their timeline.
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class LeadActivityKind:
    CREATED = "created"
    STAGE_CHANGED = "stage_changed"
    OWNER_CHANGED = "owner_changed"
    NOTE = "note"
    MERGED = "merged"
    ARCHIVED = "archived"
    RESTORED = "restored"


class LeadActivity(TenantScopedMixin, Model):
    __tablename__ = "lead_activities"
    __table_args__ = (Index("ix_lead_activities_lead_created", "lead_id", "created_at"),)

    lead_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("leads.id", ondelete="CASCADE"))
    kind: Mapped[str] = mapped_column(String(30))
    from_stage: Mapped[str | None] = mapped_column(String(30), default=None)
    to_stage: Mapped[str | None] = mapped_column(String(30), default=None)
    reason: Mapped[str | None] = mapped_column(Text, default=None)
    # Who: a user, or null for the system (automatic hooks); ``actor`` says which hook.
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    actor: Mapped[str] = mapped_column(String(50), default="user")
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
