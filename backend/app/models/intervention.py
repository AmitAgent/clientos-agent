"""Human intervention (12B, 12C): escalations the owner handles, and their handover packets.

``human_interventions``: one row per conversation and reason while it is open (a partial unique
index allows one open, acknowledged or in-progress row per ``(session_id, reason)``; the same
trigger again only counts and refreshes it). Status: ``open`` -> ``acknowledged`` ->
``in_progress`` (taken over: the AI is paused) -> ``resolved`` with an outcome, or ``dismissed``.

``handover_packets``: everything the owner needs in one view, a new version each time it is
rebuilt (a new message in the conversation rebuilds it).
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class InterventionStatus(StrEnum):
    OPEN = "open"
    ACKNOWLEDGED = "acknowledged"
    IN_PROGRESS = "in_progress"
    RESOLVED = "resolved"
    DISMISSED = "dismissed"


ACTIVE_STATUSES = (
    InterventionStatus.OPEN.value,
    InterventionStatus.ACKNOWLEDGED.value,
    InterventionStatus.IN_PROGRESS.value,
)


class Urgency(StrEnum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"


URGENCY_RANK = {Urgency.LOW.value: 0, Urgency.NORMAL.value: 1, Urgency.HIGH.value: 2}


def _user() -> Mapped[uuid.UUID | None]:
    return mapped_column(ForeignKey("users.id", ondelete="SET NULL"), default=None)


def _when() -> Mapped[datetime | None]:
    return mapped_column(DateTime(timezone=True), default=None)


class HumanIntervention(TenantScopedMixin, Model):
    __tablename__ = "human_interventions"
    __table_args__ = (
        Index(
            "uq_human_interventions_active",
            "session_id",
            "reason",
            unique=True,
            postgresql_where=text("status IN ('open', 'acknowledged', 'in_progress')"),
        ),
        Index("ix_human_interventions_queue", "workspace_id", "status", "urgency"),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    session_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("conversation_sessions.id", ondelete="SET NULL"), default=None
    )
    lead_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("leads.id", ondelete="SET NULL"), default=None
    )
    # The latest message that triggered it (no foreign key: messages are never deleted).
    communication_log_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), default=None)
    reason: Mapped[str] = mapped_column(String(40))
    urgency: Mapped[str] = mapped_column(String(10), default=Urgency.NORMAL.value)
    status: Mapped[str] = mapped_column(String(20), default=InterventionStatus.OPEN.value)
    title: Mapped[str] = mapped_column(String(300))
    detail: Mapped[str] = mapped_column(Text, default="")
    recommended_action: Mapped[str | None] = mapped_column(Text, default=None)
    trigger_count: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    last_triggered_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
    acknowledged_by_id: Mapped[uuid.UUID | None] = _user()
    acknowledged_at: Mapped[datetime | None] = _when()
    taken_over_by_id: Mapped[uuid.UUID | None] = _user()
    taken_over_at: Mapped[datetime | None] = _when()
    resolved_by_id: Mapped[uuid.UUID | None] = _user()
    resolved_at: Mapped[datetime | None] = _when()
    outcome: Mapped[str | None] = mapped_column(String(40), default=None)
    resolution_note: Mapped[str | None] = mapped_column(Text, default=None)
    # Message ids that triggered it, and anything the trigger carried.
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")


class HandoverPacket(TenantScopedMixin, Model):
    __tablename__ = "handover_packets"
    __table_args__ = (
        Index("uq_handover_packets_version", "intervention_id", "version", unique=True),
    )

    intervention_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("human_interventions.id", ondelete="CASCADE"), index=True
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    # The assembled facts (organization, contacts, transcript link, requirements, proposal,
    # objections, claims to confirm, trigger) and the model-written summary and next action.
    packet: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    summary: Mapped[str | None] = mapped_column(Text, default=None)
    next_action: Mapped[str | None] = mapped_column(Text, default=None)
    # The newest message the packet covers.
    built_from_log_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), default=None)
    execution_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_executions.id", ondelete="SET NULL"), default=None
    )
