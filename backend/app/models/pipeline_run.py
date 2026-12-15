"""One orchestrated run of the organization pipeline (13E): research, builder and outreach as a
LangGraph graph whose state is checkpointed under ``thread_id``. This row is what people see and
control; the checkpoint is what the graph resumes from."""

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Numeric, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class PipelineStatus(StrEnum):
    QUEUED = "queued"  # a job will run (or resume) the graph
    RUNNING = "running"
    WAITING = "waiting"  # stopped at a human gate (``gate``) until someone continues it
    PAUSED = "paused"  # paused by a person; resume continues at the next node
    FAILED = "failed"  # a node failed; retry runs that node again
    BUDGET_EXCEEDED = "budget_exceeded"  # the daily AI budget is spent; retry once it is not
    CANCELLED = "cancelled"
    SUCCEEDED = "succeeded"


# A worker is busy with these (they count towards the concurrency limit).
ACTIVE_STATUSES = (PipelineStatus.QUEUED.value, PipelineStatus.RUNNING.value)
# Nothing more will happen to these.
FINAL_STATUSES = (PipelineStatus.CANCELLED.value, PipelineStatus.SUCCEEDED.value)


class PipelineControl(StrEnum):
    PAUSE = "pause"
    CANCEL = "cancel"


class PipelineRun(TenantScopedMixin, Model):
    __tablename__ = "pipeline_runs"
    __table_args__ = (Index("ix_pipeline_runs_workspace_status", "workspace_id", "status"),)

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    thread_id: Mapped[str] = mapped_column(String(100), unique=True)
    status: Mapped[str] = mapped_column(String(20), default=PipelineStatus.QUEUED.value)
    # A pause or cancel asked for while a worker runs the graph; applied before the next node.
    control: Mapped[str | None] = mapped_column(String(10), default=None)
    current_node: Mapped[str | None] = mapped_column(String(60), default=None)
    # The human gate the run waits at: {"gate", "message", ...}.
    gate: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    # {"campaign_id": ..., "language": "en"}; without a campaign the run ends after the builder.
    options: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # The graph's latest state: ids and statuses only.
    state: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # One entry per node event: {"node", "status", "at", "ms", "detail"}.
    history: Mapped[list[Any]] = mapped_column(JSONB, default=list)
    error: Mapped[str | None] = mapped_column(Text, default=None)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 8), default=Decimal("0"))
    llm_calls: Mapped[int] = mapped_column(default=0)
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL"), default=None
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
