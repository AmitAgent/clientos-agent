"""Research API schemas (4D-4F)."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from app.schemas.claims import ClaimRead

RunStatus = Literal["queued", "running", "succeeded", "failed"]


class ResearchPageRead(BaseModel):
    url: str
    source: str
    status: Literal["pending", "read", "failed", "skipped"]
    error: str | None = None
    title: str | None = None
    claims: int = 0
    demoted: int = 0
    from_cache: bool = False


class ResearchRunRead(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    status: RunStatus
    progress: int
    status_message: str
    error: str | None
    start_url: str | None
    domain: str | None
    domain_source: str | None
    page_cap: int
    pages_fetched: int
    pages_failed: int
    search_provider: str | None
    search_calls: int
    search_cost_usd: float
    llm_calls: int
    llm_cost_usd: float
    total_cost_usd: float
    cost_known: bool
    claims_found: int
    claims_count: int
    claims_merged: int
    claims_demoted: int
    claims_kept_reviewed: int
    stop_reason: str | None
    warnings: list[str]
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class ResearchRunDetail(ResearchRunRead):
    pages: list[ResearchPageRead]


class DigitalSignalRead(BaseModel):
    signal: str
    direction: Literal["digital", "manual"]
    evidence: list[uuid.UUID]


class KnownPointRead(BaseModel):
    statement: str
    evidence: list[uuid.UUID]


class AssumedPointRead(BaseModel):
    statement: str
    reason: str


class IssueRead(BaseModel):
    code: str
    message: str


class ProfileRead(BaseModel):
    organization_id: uuid.UUID
    latest_research_id: uuid.UUID | None
    last_researched_at: datetime | None
    # Classification (4E). Labels come from the taxonomy.
    industry: str | None
    industry_label: str | None
    sub_industry: str | None
    sub_industry_label: str | None
    industry_confidence: float | None
    industry_evidence: list[uuid.UUID]
    size_min: int | None
    size_max: int | None
    size_unit: str | None
    size_basis: str | None
    size_confidence: float | None
    size_evidence: list[uuid.UUID]
    digital_maturity: str | None
    digital_signals: list[DigitalSignalRead]
    summary_known: list[KnownPointRead]
    summary_assumed: list[AssumedPointRead]
    classification_note: str | None
    classified_at: datetime | None
    # Validation (4F).
    confidence: float | None
    issues: list[IssueRead]
    validated_at: datetime | None
    stale: bool


class ResearchOverview(BaseModel):
    organization_id: uuid.UUID
    profile: ProfileRead | None
    # The newest run of any status, and the one in progress if there is one.
    latest_run: ResearchRunRead | None
    active_run: ResearchRunRead | None
    claims_total: int
    needs_confirmation_count: int
    stale_after_days: int


class NeedsConfirmationItem(BaseModel):
    claim: ClaimRead
    reasons: list[str]


class NeedsConfirmationList(BaseModel):
    items: list[NeedsConfirmationItem]
    total: int


class ResearchClaimList(BaseModel):
    items: list[ClaimRead]
    total: int
