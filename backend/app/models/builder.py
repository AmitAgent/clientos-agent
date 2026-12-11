"""AI Software Solution Builder tables (6A).

Every artifact belongs to one organization in one workspace and is **versioned**: a change never
overwrites a row. Two kinds of versioning are used:

* **Item lineages** (workflows, opportunities): each item has a ``lineage_id`` shared by all its
  versions. Editing an item inserts a new row (``version + 1``, ``is_current=True``) and marks the
  old row ``is_current=False``. Review decisions (confirm, reject, accept) change the status of
  the current row in place and are recorded with who, when and a note.
* **Stage generations** (inefficiencies, blueprints, automation workflows, impact estimates,
  proposals): each run of a stage writes a new set of rows with the next ``version`` for the
  organization and marks the previous set ``is_current=False``.

``builder_runs`` records every stage run (6M): which stage, its job, its agent execution, the
version it produced, and how it ended.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class WorkflowStatus(StrEnum):
    HYPOTHESIZED = "hypothesized"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


class OpportunityStatus(StrEnum):
    SUGGESTED = "suggested"
    ACCEPTED = "accepted"
    REJECTED = "rejected"


class ProposalStatus(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    SENT = "sent"
    ARCHIVED = "archived"


class GenerationStatus(StrEnum):
    """Status of a stage generation row (blueprints, automation workflows, estimates)."""

    CURRENT = "current"
    SUPERSEDED = "superseded"


class Stage(StrEnum):
    WORKFLOWS = "workflows"
    INEFFICIENCIES = "inefficiencies"
    OPPORTUNITIES = "opportunities"
    BLUEPRINT = "blueprint"
    AUTOMATION = "automation"
    IMPACT = "impact"
    PROPOSAL = "proposal"


class RunStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"


def _org_fk() -> Mapped[uuid.UUID]:
    return mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)


def _run_fk() -> Mapped[uuid.UUID | None]:
    return mapped_column(ForeignKey("builder_runs.id", ondelete="SET NULL"), default=None)


def _execution_fk() -> Mapped[uuid.UUID | None]:
    return mapped_column(ForeignKey("agent_executions.id", ondelete="SET NULL"), default=None)


def _user_fk() -> Mapped[uuid.UUID | None]:
    return mapped_column(ForeignKey("users.id", ondelete="SET NULL"), default=None)


def _json_list() -> Mapped[list[Any]]:
    return mapped_column(JSONB, default=list, server_default="[]")


def _json_dict() -> Mapped[dict[str, Any]]:
    return mapped_column(JSONB, default=dict, server_default="{}")


class BuilderRun(TenantScopedMixin, Model):
    __tablename__ = "builder_runs"
    __table_args__ = (
        Index("ix_builder_runs_org_stage", "workspace_id", "organization_id", "stage"),
    )

    organization_id: Mapped[uuid.UUID] = _org_fk()
    stage: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20), default=RunStatus.QUEUED.value)
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL"), default=None
    )
    execution_id: Mapped[uuid.UUID | None] = _execution_fk()
    created_by_id: Mapped[uuid.UUID | None] = _user_fk()
    # The version of the stage's artifact this run produced.
    artifact_version: Mapped[int | None] = mapped_column(Integer, default=None)
    summary: Mapped[dict[str, Any]] = _json_dict()
    error: Mapped[str | None] = mapped_column(Text, default=None)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class OrganizationWorkflow(TenantScopedMixin, Model):
    """A department's workflow (6B, 6C). The agent only ever stores ``hypothesized`` workflows;
    only the owner confirms. ``basis`` says whether a sourced claim backs it."""

    __tablename__ = "organization_workflows"
    __table_args__ = (
        Index("ix_organization_workflows_current", "workspace_id", "organization_id", "is_current"),
        Index("uq_organization_workflows_lineage_version", "lineage_id", "version", unique=True),
    )

    organization_id: Mapped[uuid.UUID] = _org_fk()
    lineage_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), default=uuid.uuid4)
    version: Mapped[int] = mapped_column(Integer, default=1)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    run_id: Mapped[uuid.UUID | None] = _run_fk()
    execution_id: Mapped[uuid.UUID | None] = _execution_fk()
    status: Mapped[str] = mapped_column(String(20), default=WorkflowStatus.HYPOTHESIZED.value)
    source: Mapped[str] = mapped_column(String(20), default="agent")  # agent or owner
    basis: Mapped[str] = mapped_column(String(20), default="hypothesis")  # sourced or hypothesis
    department: Mapped[str] = mapped_column(String(120))
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    # [{key, description, actor, tool, manual}]
    steps: Mapped[list[Any]] = _json_list()
    actors: Mapped[list[Any]] = _json_list()
    tools: Mapped[list[Any]] = _json_list()
    evidence: Mapped[list[Any]] = _json_list()  # research claim ids
    pack_workflow: Mapped[str | None] = mapped_column(String(60), default=None)
    review_note: Mapped[str | None] = mapped_column(Text, default=None)
    reviewed_by_id: Mapped[uuid.UUID | None] = _user_fk()
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class WorkflowInefficiency(TenantScopedMixin, Model):
    """A repetitive, manual or bottleneck step found in a workflow (6D)."""

    __tablename__ = "workflow_inefficiencies"
    __table_args__ = (
        Index(
            "ix_workflow_inefficiencies_current", "workspace_id", "organization_id", "is_current"
        ),
    )

    organization_id: Mapped[uuid.UUID] = _org_fk()
    version: Mapped[int] = mapped_column(Integer, default=1)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    run_id: Mapped[uuid.UUID | None] = _run_fk()
    execution_id: Mapped[uuid.UUID | None] = _execution_fk()
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organization_workflows.id", ondelete="SET NULL"), default=None
    )
    workflow_lineage_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), default=None)
    workflow_status: Mapped[str] = mapped_column(String(20))  # the workflow's status when found
    category: Mapped[str] = mapped_column(String(40))
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    step_keys: Mapped[list[Any]] = _json_list()
    basis: Mapped[str] = mapped_column(String(20), default="hypothesis")
    evidence: Mapped[list[Any]] = _json_list()
    # [{name, low, base, high, unit, basis, note}]: every figure is labelled.
    assumptions: Mapped[list[Any]] = _json_list()
    rank: Mapped[int] = mapped_column(Integer, default=0)
    rank_score: Mapped[float] = mapped_column(Float, default=0.0)


class SoftwareOpportunity(TenantScopedMixin, Model):
    """An automation opportunity (6E), scored and ranked deterministically (6F)."""

    __tablename__ = "software_opportunities"
    __table_args__ = (
        Index("ix_software_opportunities_current", "workspace_id", "organization_id", "is_current"),
        Index("uq_software_opportunities_lineage_version", "lineage_id", "version", unique=True),
    )

    organization_id: Mapped[uuid.UUID] = _org_fk()
    lineage_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), default=uuid.uuid4)
    version: Mapped[int] = mapped_column(Integer, default=1)
    generation: Mapped[int] = mapped_column(Integer, default=1)  # which stage run produced it
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    run_id: Mapped[uuid.UUID | None] = _run_fk()
    execution_id: Mapped[uuid.UUID | None] = _execution_fk()
    status: Mapped[str] = mapped_column(String(20), default=OpportunityStatus.SUGGESTED.value)
    title: Mapped[str] = mapped_column(String(200))
    problem: Mapped[str] = mapped_column(Text)
    automation: Mapped[str] = mapped_column(Text)
    business_value: Mapped[str] = mapped_column(Text)
    effort: Mapped[str] = mapped_column(String(10), default="medium")  # low, medium, high
    modules: Mapped[list[Any]] = _json_list()
    assumptions: Mapped[list[Any]] = _json_list()
    inefficiency_ids: Mapped[list[Any]] = _json_list()
    workflow_lineage_ids: Mapped[list[Any]] = _json_list()
    # [{chunk_id, document_id, citation, score}]: what the company can build, from 5C.
    capabilities: Mapped[list[Any]] = _json_list()
    score_components: Mapped[dict[str, Any]] = _json_dict()
    score: Mapped[float] = mapped_column(Float, default=0.0)
    rationale: Mapped[str] = mapped_column(Text, default="")
    rank: Mapped[int] = mapped_column(Integer, default=0)
    manual_rank: Mapped[int | None] = mapped_column(Integer, default=None)
    review_note: Mapped[str | None] = mapped_column(Text, default=None)
    reviewed_by_id: Mapped[uuid.UUID | None] = _user_fk()
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class SoftwareBlueprint(TenantScopedMixin, Model):
    """A software blueprint for the accepted opportunities (6G). ``content`` follows
    ``schemas.builder.Blueprint``."""

    __tablename__ = "software_blueprints"
    __table_args__ = (
        Index("ix_software_blueprints_current", "workspace_id", "organization_id", "is_current"),
    )

    organization_id: Mapped[uuid.UUID] = _org_fk()
    version: Mapped[int] = mapped_column(Integer, default=1)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    status: Mapped[str] = mapped_column(String(20), default=GenerationStatus.CURRENT.value)
    run_id: Mapped[uuid.UUID | None] = _run_fk()
    execution_id: Mapped[uuid.UUID | None] = _execution_fk()
    title: Mapped[str] = mapped_column(String(200))
    opportunity_ids: Mapped[list[Any]] = _json_list()
    content: Mapped[dict[str, Any]] = _json_dict()
    adjustments: Mapped[list[Any]] = _json_list()


class AutomationWorkflow(TenantScopedMixin, Model):
    """Current versus proposed steps for one workflow under a blueprint (6H)."""

    __tablename__ = "automation_workflows"
    __table_args__ = (
        Index("ix_automation_workflows_current", "workspace_id", "organization_id", "is_current"),
    )

    organization_id: Mapped[uuid.UUID] = _org_fk()
    blueprint_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("software_blueprints.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    status: Mapped[str] = mapped_column(String(20), default=GenerationStatus.CURRENT.value)
    run_id: Mapped[uuid.UUID | None] = _run_fk()
    execution_id: Mapped[uuid.UUID | None] = _execution_fk()
    opportunity_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("software_opportunities.id", ondelete="SET NULL"), default=None
    )
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organization_workflows.id", ondelete="SET NULL"), default=None
    )
    workflow_status: Mapped[str] = mapped_column(String(20), default="hypothesized")
    name: Mapped[str] = mapped_column(String(200))
    trigger: Mapped[str] = mapped_column(Text)
    approver: Mapped[str] = mapped_column(String(200))
    current_steps: Mapped[list[Any]] = _json_list()
    # [{key, description, actor, automated, maps_to, new, human_checkpoint}]
    proposed_steps: Mapped[list[Any]] = _json_list()
    adjustments: Mapped[list[Any]] = _json_list()


class ImpactEstimate(TenantScopedMixin, Model):
    """Range-based workload and effort estimate for a blueprint (6I). ``price_band`` is for the
    owner only and never reaches a proposal or an export."""

    __tablename__ = "impact_estimates"
    __table_args__ = (
        Index("ix_impact_estimates_current", "workspace_id", "organization_id", "is_current"),
    )

    organization_id: Mapped[uuid.UUID] = _org_fk()
    blueprint_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("software_blueprints.id", ondelete="CASCADE"), index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    status: Mapped[str] = mapped_column(String(20), default=GenerationStatus.CURRENT.value)
    run_id: Mapped[uuid.UUID | None] = _run_fk()
    # Owner-supplied values that replace assumptions: {"<automation id>": {"frequency": {...}}}
    overrides: Mapped[dict[str, Any]] = _json_dict()
    workload: Mapped[list[Any]] = _json_list()  # per automation workflow
    hours_saved: Mapped[dict[str, Any]] = _json_dict()  # {low, base, high} per month
    build_effort: Mapped[dict[str, Any]] = _json_dict()  # {low, base, high, items}
    assumptions: Mapped[list[Any]] = _json_list()
    price_band: Mapped[dict[str, Any] | None] = mapped_column(JSONB, default=None)
    price_note: Mapped[str | None] = mapped_column(Text, default=None)
    rate_card: Mapped[dict[str, Any]] = _json_dict()


class SolutionProposal(TenantScopedMixin, Model):
    """A client-facing proposal (6K). Edits create a new version; approval needs a clean lint or
    overrides with reasons (6O)."""

    __tablename__ = "solution_proposals"
    __table_args__ = (
        Index("ix_solution_proposals_current", "workspace_id", "organization_id", "is_current"),
    )

    organization_id: Mapped[uuid.UUID] = _org_fk()
    blueprint_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("software_blueprints.id", ondelete="SET NULL"), default=None
    )
    estimate_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("impact_estimates.id", ondelete="SET NULL"), default=None
    )
    version: Mapped[int] = mapped_column(Integer, default=1)
    is_current: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    previous_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), default=None)
    status: Mapped[str] = mapped_column(String(20), default=ProposalStatus.DRAFT.value)
    run_id: Mapped[uuid.UUID | None] = _run_fk()
    execution_id: Mapped[uuid.UUID | None] = _execution_fk()
    title: Mapped[str] = mapped_column(String(200))
    language: Mapped[str] = mapped_column(String(10), default="en")
    sections: Mapped[list[Any]] = _json_list()  # [{key, title, body}]
    one_page: Mapped[list[Any]] = _json_list()  # [{key, title, body}]
    lint: Mapped[dict[str, Any]] = _json_dict()  # {violations, passed, checked_at, judge}
    edited: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    created_by_id: Mapped[uuid.UUID | None] = _user_fk()
    approved_by_id: Mapped[uuid.UUID | None] = _user_fk()
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)


class GuardrailOverride(TenantScopedMixin, Model):
    """An owner's decision to keep text a guardrail rule flagged (6J), with the reason. Append
    only: overrides are never edited or deleted."""

    __tablename__ = "guardrail_overrides"
    __table_args__ = (Index("ix_guardrail_overrides_target", "target_type", "target_id"),)

    target_type: Mapped[str] = mapped_column(String(40))  # "proposal"
    target_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    target_version: Mapped[int] = mapped_column(Integer, default=1)
    rule: Mapped[str] = mapped_column(String(60))
    section: Mapped[str | None] = mapped_column(String(60), default=None)
    excerpt: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    user_id: Mapped[uuid.UUID | None] = _user_fk()
