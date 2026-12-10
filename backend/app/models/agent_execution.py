"""One recorded agent run (3D): prompt, model, cost and outcome."""

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import DateTime, ForeignKey, Index, Integer, Numeric, String, Text
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class ExecutionStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    BLOCKED = "blocked"  # refused before any LLM call because the daily budget was spent


class AgentExecution(TenantScopedMixin, Model):
    __tablename__ = "agent_executions"
    __table_args__ = (
        Index("ix_agent_executions_workspace_id_created_at", "workspace_id", "created_at"),
    )

    agent: Mapped[str] = mapped_column(String(100), index=True)
    status: Mapped[str] = mapped_column(
        String(20), default=ExecutionStatus.RUNNING.value, index=True
    )
    prompt_name: Mapped[str | None] = mapped_column(String(100), default=None)
    prompt_version: Mapped[int | None] = mapped_column(Integer, default=None)
    prompt_hash: Mapped[str | None] = mapped_column(String(64), default=None)
    provider: Mapped[str | None] = mapped_column(String(50), default=None)
    model: Mapped[str | None] = mapped_column(String(100), default=None)
    tier: Mapped[str | None] = mapped_column(String(10), default=None)
    llm_calls: Mapped[int] = mapped_column(default=0)
    input_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 8), default=Decimal("0"))
    # False when at least one call used a model without a configured price.
    cost_known: Mapped[bool] = mapped_column(default=True)
    latency_ms: Mapped[int] = mapped_column(default=0)
    error_type: Mapped[str | None] = mapped_column(String(100), default=None)
    error: Mapped[str | None] = mapped_column(Text, default=None)
    # What the run was about, e.g. ("organization", <id>). Not a foreign key: audit rows outlive
    # and do not follow their subject (a merged organization stays readable).
    entity_type: Mapped[str | None] = mapped_column(String(50), default=None)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), default=None, index=True
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_executions.id", ondelete="SET NULL"), default=None, index=True
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
