"""AI Software Solution Builder schemas (6A-6O): the blueprint document and the API shapes."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator

# --- Blueprint document (6G) ---------------------------------------------------------------------
# Every section is required and non-empty except integrations (an organization may need none);
# a blueprint missing a required section fails validation.


class BlueprintModule(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    purpose: str = Field(min_length=1, max_length=600)
    opportunities: list[int] = Field(min_length=1, description="accepted opportunity numbers")


class KeyScreen(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    module: str = Field(min_length=1, max_length=120)
    purpose: str = Field(min_length=1, max_length=400)
    users: list[str] = Field(default_factory=list)


class DataEntity(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    module: str = Field(min_length=1, max_length=120)
    fields: list[str] = Field(min_length=1, max_length=30)


class UserRole(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=400)


class Integration(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    purpose: str = Field(min_length=1, max_length=400)
    required: bool = False


class AutomationTrigger(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    module: str = Field(min_length=1, max_length=120)
    when: str = Field(min_length=1, max_length=300)
    action: str = Field(min_length=1, max_length=400)
    human_approval: bool = False


class DeliveryPhase(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    modules: list[str] = Field(min_length=1)
    goal: str = Field(min_length=1, max_length=400)


class Risk(BaseModel):
    risk: str = Field(min_length=1, max_length=400)
    mitigation: str = Field(min_length=1, max_length=400)


class Blueprint(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    summary: str = Field(min_length=1, max_length=1200)
    modules: list[BlueprintModule] = Field(min_length=1, max_length=12)
    key_screens: list[KeyScreen] = Field(min_length=1, max_length=30)
    data_entities: list[DataEntity] = Field(min_length=1, max_length=30)
    user_roles: list[UserRole] = Field(min_length=1, max_length=12)
    integrations: list[Integration] = Field(default_factory=list, max_length=12)
    automation_triggers: list[AutomationTrigger] = Field(min_length=1, max_length=30)
    delivery_phases: list[DeliveryPhase] = Field(min_length=1, max_length=6)
    risks: list[Risk] = Field(min_length=1, max_length=12)
    out_of_scope: list[str] = Field(min_length=1, max_length=12)

    @field_validator("out_of_scope")
    @classmethod
    def _non_blank(cls, value: list[str]) -> list[str]:
        cleaned = [v.strip() for v in value if v.strip()]
        if not cleaned:
            raise ValueError("out_of_scope needs at least one item")
        return cleaned


# --- API: runs and stages (6M) -------------------------------------------------------------------

StageName = Literal[
    "workflows", "inefficiencies", "opportunities", "blueprint", "automation", "impact", "proposal"
]
RunStatus = Literal["queued", "running", "succeeded", "failed"]


class BuilderRunRead(BaseModel):
    id: uuid.UUID
    stage: StageName
    status: RunStatus
    artifact_version: int | None
    summary: dict[str, Any]
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class StageState(BaseModel):
    stage: StageName
    label: str
    # not_started, queued, running, succeeded, failed
    status: str
    ready: bool  # its prerequisite is met
    blocked_reason: str | None
    stale: bool  # an earlier stage changed after this one ran
    artifact_version: int | None
    latest_run: BuilderRunRead | None


class BuilderOverview(BaseModel):
    organization_id: uuid.UUID
    # Set for a prospect of an existing product: the builder does not apply to it.
    product: str | None = None
    stages: list[StageState]


# --- API: workflows (6C) -------------------------------------------------------------------------


class WorkflowStep(BaseModel):
    key: str = Field(default="", max_length=10)
    description: str = Field(min_length=1, max_length=300)
    actor: str = Field(default="", max_length=80)
    tool: str = Field(default="", max_length=80)
    manual: bool = True


class WorkflowRead(BaseModel):
    id: uuid.UUID
    lineage_id: uuid.UUID
    version: int
    status: Literal["hypothesized", "confirmed", "rejected"]
    source: Literal["agent", "owner"]
    basis: Literal["sourced", "hypothesis"]
    department: str
    name: str
    description: str
    steps: list[WorkflowStep]
    actors: list[str]
    tools: list[str]
    evidence: list[str]
    pack_workflow: str | None
    review_note: str | None
    reviewed_by_id: uuid.UUID | None
    reviewed_at: datetime | None
    created_at: datetime


class WorkflowCreate(BaseModel):
    department: str = Field(min_length=1, max_length=120)
    name: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=600)
    steps: list[WorkflowStep] = Field(min_length=1, max_length=20)
    note: str | None = Field(default=None, max_length=1000)


class WorkflowUpdate(BaseModel):
    """Either a review (``status`` with a ``note`` for confirm) or an edit of the content."""

    status: Literal["confirmed", "rejected", "reopen"] | None = None
    note: str | None = Field(default=None, max_length=1000)
    department: str | None = Field(default=None, min_length=1, max_length=120)
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=600)
    steps: list[WorkflowStep] | None = Field(default=None, min_length=1, max_length=20)


# --- API: inefficiencies, opportunities (6D-6F) -------------------------------------------------


class InefficiencyRead(BaseModel):
    id: uuid.UUID
    version: int
    workflow_id: uuid.UUID | None
    workflow_name: str | None
    workflow_status: str
    category: str
    title: str
    description: str
    step_keys: list[str]
    basis: str
    evidence: list[str]
    assumptions: list[dict[str, Any]]
    rank: int
    rank_score: float


class OpportunityRead(BaseModel):
    id: uuid.UUID
    lineage_id: uuid.UUID
    version: int
    generation: int
    status: Literal["suggested", "accepted", "rejected"]
    title: str
    problem: str
    automation: str
    business_value: str
    effort: str
    modules: list[str]
    assumptions: list[dict[str, Any]]
    inefficiency_ids: list[str]
    capabilities: list[dict[str, Any]]
    score_components: dict[str, Any]
    score: float
    rationale: str
    rank: int
    manual_rank: int | None
    review_note: str | None
    reviewed_at: datetime | None


class OpportunityReview(BaseModel):
    status: Literal["accepted", "rejected", "suggested"]
    note: str | None = Field(default=None, max_length=1000)


class OpportunityOrder(BaseModel):
    """Opportunity ids, first is most important. Sets a manual order that overrides the score."""

    ids: list[uuid.UUID] = Field(min_length=1)


class ScoringWeights(BaseModel):
    impact: float = Field(ge=0, le=10)
    effort: float = Field(ge=0, le=10)
    confidence: float = Field(ge=0, le=10)
    fit: float = Field(ge=0, le=10)


# --- API: blueprint, automation, impact (6G-6I) --------------------------------------------------


class BlueprintRead(BaseModel):
    id: uuid.UUID
    version: int
    is_current: bool
    title: str
    opportunity_ids: list[str]
    content: dict[str, Any]
    adjustments: list[str]
    created_at: datetime


class AutomationRead(BaseModel):
    id: uuid.UUID
    version: int
    blueprint_id: uuid.UUID
    opportunity_id: uuid.UUID | None
    workflow_id: uuid.UUID | None
    workflow_status: str
    name: str
    trigger: str
    approver: str
    current_steps: list[dict[str, Any]]
    proposed_steps: list[dict[str, Any]]
    adjustments: list[str]


class ImpactRead(BaseModel):
    id: uuid.UUID
    version: int
    blueprint_id: uuid.UUID
    workload: list[dict[str, Any]]
    hours_saved: dict[str, Any]
    build_effort: dict[str, Any]
    assumptions: list[dict[str, Any]]
    overrides: dict[str, Any]
    # Owner only: never part of a proposal or an export.
    price_band: dict[str, Any] | None
    price_note: str | None
    created_at: datetime


class AssumptionValue(BaseModel):
    low: float = Field(ge=0)
    base: float = Field(ge=0)
    high: float = Field(ge=0)


class ImpactOverrides(BaseModel):
    """Owner-confirmed values per automation workflow id:
    ``{"<id>": {"frequency": {...}, "minutes": {...}, "people": {...}}}``."""

    overrides: dict[str, dict[Literal["frequency", "minutes", "people"], AssumptionValue]]


# --- API: proposals (6K, 6O) ---------------------------------------------------------------------


class ProposalSection(BaseModel):
    key: str
    title: str
    body: str


class Violation(BaseModel):
    rule: str
    message: str
    section: str | None
    excerpt: str
    start: int
    end: int
    source: Literal["rule", "judge"] = "rule"
    overridden: bool = False
    override_reason: str | None = None


class LintRead(BaseModel):
    passed: bool
    blocking: int
    violations: list[Violation]
    checked_at: str | None
    judge: bool


class ProposalRead(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    version: int
    is_current: bool
    status: Literal["draft", "approved", "sent", "archived"]
    title: str
    language: str
    sections: list[ProposalSection]
    one_page: list[ProposalSection]
    lint: LintRead
    edited: bool
    blueprint_id: uuid.UUID | None
    estimate_id: uuid.UUID | None
    approved_by_id: uuid.UUID | None
    approved_at: datetime | None
    sent_at: datetime | None
    created_at: datetime


class ProposalEdit(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    sections: list[ProposalSection] | None = None
    one_page: list[ProposalSection] | None = None


class ProposalOverride(BaseModel):
    rule: str = Field(min_length=1, max_length=60)
    excerpt: str = Field(min_length=1, max_length=2000)
    section: str | None = Field(default=None, max_length=60)
    reason: str = Field(min_length=10, max_length=1000)


class ProposalTransition(BaseModel):
    status: Literal["approved", "sent", "archived", "draft"]
