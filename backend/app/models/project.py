"""Projects, requirements and milestones (18D).

A project is created from an approved (or sent) proposal: its blueprint's modules become the
requirements (with the estimate's person-days for each), and its delivery phases become the
milestones. Delivered requirements make the delivered-features list. ``estimate_days`` against
``actual_days`` feed the estimate accuracy numbers (19C).
"""

import uuid
from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import Date, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class ProjectStatus(StrEnum):
    PLANNED = "planned"
    ACTIVE = "active"
    ON_HOLD = "on_hold"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


class RequirementStatus(StrEnum):
    TODO = "todo"
    IN_PROGRESS = "in_progress"
    DELIVERED = "delivered"
    DROPPED = "dropped"


class MilestoneStatus(StrEnum):
    PLANNED = "planned"
    IN_PROGRESS = "in_progress"
    DONE = "done"
    SLIPPED = "slipped"


class Project(TenantScopedMixin, Model):
    __tablename__ = "projects"

    client_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clients.id", ondelete="CASCADE"), index=True
    )
    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    proposal_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("solution_proposals.id", ondelete="SET NULL"), default=None
    )
    blueprint_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("software_blueprints.id", ondelete="SET NULL"), default=None
    )
    name: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default=ProjectStatus.PLANNED.value)
    estimate_days: Mapped[float | None] = mapped_column(Float, default=None)
    actual_days: Mapped[float | None] = mapped_column(Float, default=None)
    start_date: Mapped[date | None] = mapped_column(Date, default=None)
    target_date: Mapped[date | None] = mapped_column(Date, default=None)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class ProjectRequirement(TenantScopedMixin, Model):
    __tablename__ = "project_requirements"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer, default=0)
    title: Mapped[str] = mapped_column(String(200))
    detail: Mapped[str] = mapped_column(Text, default="")
    source: Mapped[str] = mapped_column(String(30), default="owner")  # blueprint:<kind> or owner
    status: Mapped[str] = mapped_column(String(20), default=RequirementStatus.TODO.value)
    estimate_days: Mapped[float | None] = mapped_column(Float, default=None)
    actual_days: Mapped[float | None] = mapped_column(Float, default=None)
    delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class ProjectMilestone(TenantScopedMixin, Model):
    __tablename__ = "project_milestones"

    project_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("projects.id", ondelete="CASCADE"), index=True
    )
    position: Mapped[int] = mapped_column(Integer, default=0)
    title: Mapped[str] = mapped_column(String(200))
    goal: Mapped[str] = mapped_column(Text, default="")
    status: Mapped[str] = mapped_column(String(20), default=MilestoneStatus.PLANNED.value)
    due_date: Mapped[date | None] = mapped_column(Date, default=None)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
