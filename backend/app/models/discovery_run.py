"""One discovery request and its outcome (2H). The job that runs it and the review UI are 2J."""

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Numeric, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class StopReason(StrEnum):
    QUANTITY_REACHED = "quantity_reached"
    NO_MORE_RESULTS = "no_more_results"
    COST_CAP = "cost_cap"


class DiscoveryRunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class DiscoveryRun(TenantScopedMixin, Model):
    __tablename__ = "discovery_runs"

    provider: Mapped[str] = mapped_column(String(50))
    # DiscoveryCriteria as JSON, exactly as requested.
    criteria: Mapped[dict[str, Any]] = mapped_column(JSONB)
    status: Mapped[str] = mapped_column(
        String(20), default=DiscoveryRunStatus.QUEUED.value, index=True
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL"), default=None, index=True
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    results_count: Mapped[int] = mapped_column(default=0)
    calls_made: Mapped[int] = mapped_column(default=0)
    estimated_cost_usd: Mapped[Decimal] = mapped_column(Numeric(10, 4), default=Decimal("0"))
    truncated: Mapped[bool] = mapped_column(default=False)
    # Outcome counts (2J): results_count is what the provider found; each one is created,
    # skipped as a duplicate, or invalid.
    created_count: Mapped[int] = mapped_column(default=0)
    duplicate_count: Mapped[int] = mapped_column(default=0)
    invalid_count: Mapped[int] = mapped_column(default=0)
    # Why the run stopped: quantity_reached, no_more_results or cost_cap.
    stop_reason: Mapped[str | None] = mapped_column(String(30), default=None)
    # One entry per result: name, source_ref, status, organization_id, duplicate_of, reason.
    results: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    error: Mapped[str | None] = mapped_column(Text, default=None)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
