"""One research run for one organization (4D).

Every run is a new row and old rows are kept, so the history of what was researched, when, from
which pages and at what cost stays readable. Claims found by a run point back to it
(``research_claims.research_id``).
"""

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Numeric, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class ResearchStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class ResearchStopReason(StrEnum):
    PAGE_CAP = "page_cap"  # the page cap was reached with pages still left
    NO_MORE_PAGES = "no_more_pages"  # every candidate page was tried
    BUDGET = "budget"  # the daily AI budget ran out midway


class OrganizationResearch(TenantScopedMixin, Model):
    __tablename__ = "organization_research"
    __table_args__ = (
        Index(
            "ix_organization_research_org_created",
            "workspace_id",
            "organization_id",
            "created_at",
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(20), default=ResearchStatus.QUEUED.value, index=True)
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL"), default=None, index=True
    )
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    # The parent agent execution; each page extraction is a child execution of it.
    execution_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_executions.id", ondelete="SET NULL"), default=None
    )
    # Where the run looked: the domain, and whether it came from the organization's website or was
    # inferred from search results (then the owner should confirm it).
    start_url: Mapped[str | None] = mapped_column(String(2048), default=None)
    domain: Mapped[str | None] = mapped_column(String(255), default=None)
    domain_source: Mapped[str | None] = mapped_column(String(20), default=None)
    page_cap: Mapped[int] = mapped_column(default=8)
    # One entry per page tried, in order: url, source, status, error, title, claims, from_cache.
    pages: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    pages_fetched: Mapped[int] = mapped_column(default=0)
    pages_failed: Mapped[int] = mapped_column(default=0)
    search_provider: Mapped[str | None] = mapped_column(String(50), default=None)
    search_calls: Mapped[int] = mapped_column(default=0)
    search_cost_usd: Mapped[Decimal] = mapped_column(Numeric(10, 4), default=Decimal("0"))
    llm_calls: Mapped[int] = mapped_column(default=0)
    llm_cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 8), default=Decimal("0"))
    # False when a call used a model without a configured price.
    cost_known: Mapped[bool] = mapped_column(default=True)
    claims_found: Mapped[int] = mapped_column(default=0)  # before merging duplicates
    claims_count: Mapped[int] = mapped_column(default=0)  # stored by this run
    claims_merged: Mapped[int] = mapped_column(default=0)  # duplicates folded into another claim
    claims_demoted: Mapped[int] = mapped_column(default=0)  # failed the excerpt post-check
    # Found again but already reviewed by a user in an earlier run, so the review is kept instead.
    claims_kept_reviewed: Mapped[int] = mapped_column(default=0)
    stop_reason: Mapped[str | None] = mapped_column(String(20), default=None)
    warnings: Mapped[list[str]] = mapped_column(JSONB, default=list)
    error: Mapped[str | None] = mapped_column(Text, default=None)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
