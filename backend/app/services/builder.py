"""AI Software Solution Builder pipeline (6B-6M): load inputs, run one stage, store its artifacts.

Stages run one at a time, each as its own job (6M), in this order; each needs the one before:

    workflows -> inefficiencies -> opportunities -> blueprint -> automation -> impact -> proposal

``execute_stage(session, run, deps)`` runs the stage named on a ``BuilderRun``. Model stages are
tracked agent executions (3D) on the organization; the impact stage is pure arithmetic. A stage that
fails records the reason on its run and leaves earlier artifacts untouched. Re-running a stage
writes a new version and marks the previous one ``is_current=False``; nothing is overwritten.

What carries over on a re-run:

* workflows: confirmed, rejected and owner-added workflows stay as they are; the agent's previous
  hypothesized workflows are superseded. A new workflow with the name of a reviewed one is skipped;
  one with the name of a superseded one continues its lineage (version + 1).
* opportunities: one with the same title as a current one continues its lineage and keeps its
  accept or reject decision.
* impact: owner-confirmed inputs are kept for automations that still exist.

Rejected workflows never reach later stages, and later stages only use accepted opportunities.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.builder import (
    automation_design,
    inefficiency,
    workflow_discovery,
)
from app.agents.builder import (
    blueprint as blueprint_agent,
)
from app.agents.builder import (
    opportunities as opportunity_agent,
)
from app.agents.builder import (
    proposal as proposal_agent,
)
from app.agents.builder.automation_design import design_automations
from app.agents.builder.blueprint import AcceptedOpportunity, build_blueprint
from app.agents.builder.common import BuilderContext, ContextClaim, OrgBrief, norm
from app.agents.builder.inefficiency import Finding, WorkflowInput, detect_inefficiencies
from app.agents.builder.opportunities import Capability, generate_opportunities
from app.agents.builder.proposal import (
    FUTURE_SECTIONS,
    SECTION_KEYS,
    ProposalAutomation,
    ProposalInputs,
    ProposalWorkflow,
    write_proposal,
)
from app.agents.builder.workflow_discovery import discover_workflows
from app.core.config import Settings
from app.core.prompts import get_prompt
from app.integrations.llm.base import LLMClient, LLMError
from app.models.builder import (
    AutomationWorkflow,
    BuilderRun,
    GenerationStatus,
    ImpactEstimate,
    OpportunityStatus,
    OrganizationWorkflow,
    ProposalStatus,
    RunStatus,
    SoftwareBlueprint,
    SoftwareOpportunity,
    SolutionProposal,
    Stage,
    WorkflowInefficiency,
    WorkflowStatus,
)
from app.models.knowledge_document import DocStatus, KnowledgeDocument
from app.models.organization import Organization
from app.models.organization_profile import OrganizationProfile
from app.schemas.builder import Blueprint
from app.services.agent_tracking import BudgetExceeded, ExecutionRun, track_execution
from app.services.claims import ORGANIZATION
from app.services.guardrails import LintContext, LintResult, judge, lint
from app.services.impact_estimator import AutomationInput, estimate
from app.services.industry_packs import pack_for
from app.services.knowledge import KnowledgeDeps
from app.services.merge import MergeContext, register_merge_handler
from app.services.opportunity_scoring import (
    LinkedFinding,
    ScoreInput,
    Weights,
    order_with_manual,
    rank,
)
from app.services.research import current_claims
from app.services.retrieval import retrieve
from app.services.tenancy import get_scoped, scoped_select

logger = logging.getLogger(__name__)

STAGES: tuple[str, ...] = tuple(s.value for s in Stage)
STAGE_LABELS = {
    "workflows": "Workflows",
    "inefficiencies": "Inefficiencies",
    "opportunities": "Opportunities",
    "blueprint": "Blueprint",
    "automation": "Automation design",
    "impact": "Impact estimate",
    "proposal": "Proposal",
}
ACTIVE = {RunStatus.QUEUED.value, RunStatus.RUNNING.value}
CAPABILITY_TYPES = ["capabilities", "services"]
MAX_CAPABILITY_QUERIES = 8


class StageError(Exception):
    """A stage cannot run or failed in an expected way; the message is safe to show."""


@dataclass
class BuilderDeps:
    settings: Settings
    llm: LLMClient | None
    knowledge: KnowledgeDeps | None = None
    session_factory: Any = None
    language: str = "en"


# --- Loading -------------------------------------------------------------------------------------


async def get_profile(
    session: AsyncSession, workspace_id: uuid.UUID, org_id: uuid.UUID
) -> OrganizationProfile | None:
    return await session.scalar(
        scoped_select(OrganizationProfile, workspace_id).where(
            OrganizationProfile.organization_id == org_id
        )
    )


async def load_context(session: AsyncSession, org: Organization) -> BuilderContext:
    profile = await get_profile(session, org.workspace_id, org.id)
    latest = profile.latest_research_id if profile else None
    rows = await current_claims(session, org.workspace_id, org.id, latest)
    industry = profile.industry if profile else None
    size = None
    if profile and profile.size_min is not None and profile.size_max is not None:
        size = f"{profile.size_min}-{profile.size_max} {profile.size_unit or ''}".strip()
    return BuilderContext(
        org=OrgBrief.from_organization(org),
        pack=pack_for(industry),
        industry=industry,
        sub_industry=profile.sub_industry if profile else None,
        claims=[
            ContextClaim(r.claim_text, r.category, r.status, r.id) for r in rows if not r.flags
        ],
        known=[p["statement"] for p in (profile.summary_known if profile else []) or []],
        size=size,
        digital_maturity=profile.digital_maturity if profile else None,
    )


def scoped(model: Any, org: Organization) -> Any:
    return scoped_select(model, org.workspace_id).where(model.organization_id == org.id)


async def current_workflows(
    session: AsyncSession, org: Organization, *, include_rejected: bool = False
) -> list[OrganizationWorkflow]:
    statement = scoped(OrganizationWorkflow, org).where(OrganizationWorkflow.is_current.is_(True))
    if not include_rejected:
        statement = statement.where(OrganizationWorkflow.status != WorkflowStatus.REJECTED.value)
    rows = await session.scalars(
        statement.order_by(OrganizationWorkflow.department, OrganizationWorkflow.name)
    )
    return list(rows)


def workflow_input(row: OrganizationWorkflow) -> WorkflowInput:
    return WorkflowInput(
        ref=str(row.id),
        lineage=str(row.lineage_id),
        department=row.department,
        name=row.name,
        status=row.status,
        basis=row.basis,
        steps=tuple(row.steps or []),
        description=row.description,
    )


async def current_findings(session: AsyncSession, org: Organization) -> list[WorkflowInefficiency]:
    rows = await session.scalars(
        scoped(WorkflowInefficiency, org)
        .where(WorkflowInefficiency.is_current.is_(True))
        .order_by(WorkflowInefficiency.rank)
    )
    return list(rows)


async def current_opportunities(
    session: AsyncSession, org: Organization
) -> list[SoftwareOpportunity]:
    rows = list(
        await session.scalars(
            scoped(SoftwareOpportunity, org).where(SoftwareOpportunity.is_current.is_(True))
        )
    )
    order = order_with_manual([(str(r.id), r.score, r.manual_rank, r.title) for r in rows])
    position = {ref: n for n, ref in enumerate(order)}
    return sorted(rows, key=lambda r: position[str(r.id)])


async def current_one(session: AsyncSession, org: Organization, model: Any) -> Any:
    return await session.scalar(
        scoped(model, org).where(model.is_current.is_(True)).order_by(model.version.desc()).limit(1)
    )


async def current_automations(
    session: AsyncSession, org: Organization, blueprint_id: uuid.UUID
) -> list[AutomationWorkflow]:
    rows = await session.scalars(
        scoped(AutomationWorkflow, org)
        .where(AutomationWorkflow.is_current.is_(True))
        .where(AutomationWorkflow.blueprint_id == blueprint_id)
        .order_by(AutomationWorkflow.name)
    )
    return list(rows)


async def next_version(session: AsyncSession, org: Organization, model: Any) -> int:
    value = await session.scalar(
        select(func.max(model.version)).where(
            model.workspace_id == org.workspace_id, model.organization_id == org.id
        )
    )
    return int(value or 0) + 1


async def supersede(session: AsyncSession, org: Organization, model: Any, **where: Any) -> None:
    values: dict[str, Any] = {"is_current": False}
    if hasattr(model, "status") and model in (
        SoftwareBlueprint,
        AutomationWorkflow,
        ImpactEstimate,
    ):
        values["status"] = GenerationStatus.SUPERSEDED.value
    statement = (
        update(model)
        .where(model.workspace_id == org.workspace_id, model.organization_id == org.id)
        .where(model.is_current.is_(True))
    )
    for key, value in where.items():
        statement = statement.where(getattr(model, key) == value)
    await session.execute(statement.values(**values))


# --- Prerequisites -------------------------------------------------------------------------------


async def blocked_reason(session: AsyncSession, org: Organization, stage: str) -> str | None:
    """Why ``stage`` cannot run yet, or None when its prerequisite is met."""
    if stage == Stage.WORKFLOWS:
        profile = await get_profile(session, org.workspace_id, org.id)
        if profile is None or profile.last_researched_at is None:
            return "Research the organization first (Research tab)."
        return None
    if stage == Stage.INEFFICIENCIES:
        if not await current_workflows(session, org):
            return "Discover workflows first; every workflow is rejected or none exist."
        return None
    if stage == Stage.OPPORTUNITIES:
        if not await current_findings(session, org):
            return "Find inefficiencies first."
        return None
    if stage == Stage.BLUEPRINT:
        accepted = [
            o
            for o in await current_opportunities(session, org)
            if o.status == OpportunityStatus.ACCEPTED.value
        ]
        if not accepted:
            return "Accept at least one opportunity first."
        return None
    blueprint = await current_one(session, org, SoftwareBlueprint)
    if blueprint is None:
        return "Generate a blueprint first."
    if stage == Stage.AUTOMATION:
        return None
    if not await current_automations(session, org, blueprint.id):
        return "Design the automation workflows for the current blueprint first."
    if stage == Stage.IMPACT:
        return None
    estimate_row = await current_one(session, org, ImpactEstimate)
    if estimate_row is None or estimate_row.blueprint_id != blueprint.id:
        return "Estimate the impact of the current blueprint first."
    return None


# --- Tracking helper -----------------------------------------------------------------------------


async def tracked(
    run: BuilderRun,
    deps: BuilderDeps,
    agent: str,
    prompt: tuple[str, int],
    call: Callable[[LLMClient], Awaitable[Any]],
) -> tuple[Any, ExecutionRun | None]:
    if deps.llm is None:
        raise StageError("No LLM provider is configured. Set LLM_PROVIDER in backend/.env.")
    handle: ExecutionRun | None = None
    async with track_execution(
        run.workspace_id,
        agent,
        prompt=get_prompt(*prompt),
        entity=(ORGANIZATION, run.organization_id),
        settings=deps.settings,
        session_factory=deps.session_factory,
    ) as execution:
        handle = execution
        result = await call(execution.llm(deps.llm))
    run.execution_id = handle.id if handle else None
    return result, handle


# --- Stage: workflows (6B) -----------------------------------------------------------------------


async def run_workflows(
    session: AsyncSession, org: Organization, run: BuilderRun, deps: BuilderDeps
) -> dict[str, Any]:
    ctx = await load_context(session, org)
    result, _ = await tracked(
        run,
        deps,
        workflow_discovery.AGENT,
        workflow_discovery.PROMPT,
        lambda llm: discover_workflows(llm, ctx),
    )
    existing = await current_workflows(session, org, include_rejected=True)
    kept = {
        norm(w.name): w
        for w in existing
        if w.status != WorkflowStatus.HYPOTHESIZED.value or w.source == "owner"
    }
    previous = {norm(w.name): w for w in existing if norm(w.name) not in kept}
    await supersede(
        session,
        org,
        OrganizationWorkflow,
        status=WorkflowStatus.HYPOTHESIZED.value,
        source="agent",
    )
    stored = skipped = 0
    for item in result.workflows:
        key = norm(item.name)
        if key in kept:
            skipped += 1
            continue
        earlier = previous.get(key)
        session.add(
            OrganizationWorkflow(
                workspace_id=org.workspace_id,
                organization_id=org.id,
                lineage_id=earlier.lineage_id if earlier else uuid.uuid4(),
                version=(earlier.version + 1) if earlier else 1,
                run_id=run.id,
                execution_id=run.execution_id,
                status=WorkflowStatus.HYPOTHESIZED.value,  # the agent never confirms
                source="agent",
                basis=item.basis,
                department=item.department,
                name=item.name,
                description=item.description,
                steps=item.steps,
                actors=item.actors,
                tools=item.tools,
                evidence=[str(c.id) for c in item.evidence if c.id is not None],
                pack_workflow=item.pack_workflow,
            )
        )
        stored += 1
    return {
        "workflows": stored,
        "kept_reviewed": len(kept),
        "skipped_as_reviewed": skipped,
        "departments": len(result.departments),
        "pack": ctx.pack.industry,
        "adjustments": result.adjustments,
    }


# --- Stage: inefficiencies (6D) ------------------------------------------------------------------


async def run_inefficiencies(
    session: AsyncSession, org: Organization, run: BuilderRun, deps: BuilderDeps
) -> dict[str, Any]:
    ctx = await load_context(session, org)
    rows = await current_workflows(session, org)
    inputs = [workflow_input(r) for r in rows]
    result, _ = await tracked(
        run,
        deps,
        inefficiency.AGENT,
        inefficiency.PROMPT,
        lambda llm: detect_inefficiencies(llm, ctx, inputs),
    )
    version = await next_version(session, org, WorkflowInefficiency)
    await supersede(session, org, WorkflowInefficiency)
    by_ref = {str(r.id): r for r in rows}
    for finding in result.findings:
        workflow = by_ref[finding.workflow.ref]
        session.add(
            WorkflowInefficiency(
                workspace_id=org.workspace_id,
                organization_id=org.id,
                version=version,
                run_id=run.id,
                execution_id=run.execution_id,
                workflow_id=workflow.id,
                workflow_lineage_id=workflow.lineage_id,
                workflow_status=workflow.status,
                category=finding.category,
                title=finding.title,
                description=finding.description,
                step_keys=finding.step_keys,
                basis=finding.basis,
                evidence=[str(c.id) for c in finding.evidence if c.id is not None],
                assumptions=[a.as_dict() for a in finding.assumptions],
                rank=finding.rank,
                rank_score=finding.rank_score,
            )
        )
    run.artifact_version = version
    return {"findings": len(result.findings), "adjustments": result.adjustments}


# --- Stage: opportunities (6E, 6F) ---------------------------------------------------------------


def finding_from_row(row: WorkflowInefficiency, workflows: dict[str, WorkflowInput]) -> Finding:
    from app.agents.builder.common import Assumption

    workflow = workflows.get(str(row.workflow_id)) or WorkflowInput(
        ref=str(row.workflow_id),
        lineage=str(row.workflow_lineage_id),
        department="",
        name="(workflow no longer current)",
        status=row.workflow_status,
        basis="hypothesis",
        steps=(),
    )
    return Finding(
        workflow=workflow,
        step_keys=list(row.step_keys or []),
        category=row.category,
        title=row.title,
        description=row.description,
        evidence=[],
        basis=row.basis,
        assumptions=[
            Assumption.model_validate({k: v for k, v in a.items() if k != "label"})
            for a in row.assumptions or []
        ],
        rank_score=row.rank_score,
        rank=row.rank,
    )


async def find_capabilities(
    session: AsyncSession, org: Organization, findings: Sequence[Finding], deps: BuilderDeps
) -> list[Capability]:
    if deps.knowledge is None:
        return []
    best: dict[str, Capability] = {}
    for finding in findings[:MAX_CAPABILITY_QUERIES]:
        result = await retrieve(
            session,
            org.workspace_id,
            f"{finding.title}. {finding.description}",
            deps.knowledge,
            doc_type=CAPABILITY_TYPES,
            k=deps.settings.builder_capability_k,
        )
        for chunk in result.chunks:
            key = str(chunk.chunk_id)
            if key not in best or chunk.score > best[key].score:
                best[key] = Capability(
                    chunk_id=key,
                    document_id=str(chunk.document_id),
                    citation=chunk.citation,
                    text=chunk.text,
                    score=chunk.score,
                )
    return sorted(best.values(), key=lambda c: (-c.score, c.chunk_id))


def score_input(row: SoftwareOpportunity, findings: dict[str, WorkflowInefficiency]) -> ScoreInput:
    linked = [findings[i] for i in row.inefficiency_ids if i in findings]
    return ScoreInput(
        ref=str(row.id),
        title=row.title,
        effort=row.effort,
        findings=tuple(LinkedFinding(f.category, f.basis, f.workflow_status) for f in linked),
        capability_scores=tuple(float(c.get("score", 0)) for c in row.capabilities or []),
    )


async def rescore(session: AsyncSession, org: Organization, weights: Weights) -> None:
    rows = list(
        await session.scalars(
            scoped(SoftwareOpportunity, org).where(SoftwareOpportunity.is_current.is_(True))
        )
    )
    findings = {
        str(f.id): f
        for f in await session.scalars(
            scoped(WorkflowInefficiency, org).where(
                WorkflowInefficiency.id.in_(
                    [uuid.UUID(i) for r in rows for i in (r.inefficiency_ids or [])]
                )
            )
        )
    }
    by_ref = {str(r.id): r for r in rows}
    for n, scored in enumerate(rank([score_input(r, findings) for r in rows], weights), 1):
        row = by_ref[scored.ref]
        row.score_components = scored.components
        row.score = scored.score
        row.rationale = scored.rationale
        row.rank = n


async def run_opportunities(
    session: AsyncSession, org: Organization, run: BuilderRun, deps: BuilderDeps
) -> dict[str, Any]:
    ctx = await load_context(session, org)
    workflows = {str(w.id): workflow_input(w) for w in await current_workflows(session, org)}
    rows = await current_findings(session, org)
    findings = [finding_from_row(r, workflows) for r in rows]
    capabilities = await find_capabilities(session, org, findings, deps)
    if capabilities:
        result, _ = await tracked(
            run,
            deps,
            opportunity_agent.AGENT,
            opportunity_agent.PROMPT,
            lambda llm: generate_opportunities(llm, ctx, findings, capabilities),
        )
    else:
        result = await generate_opportunities(_no_llm(), ctx, findings, capabilities)
    if not result.opportunities:
        raise StageError(result.note or "No opportunities were produced.")

    previous = {norm(o.title): o for o in await current_opportunities(session, org)}
    generation = await session.scalar(
        select(func.max(SoftwareOpportunity.generation)).where(
            SoftwareOpportunity.workspace_id == org.workspace_id,
            SoftwareOpportunity.organization_id == org.id,
        )
    )
    generation = int(generation or 0) + 1
    await supersede(session, org, SoftwareOpportunity)
    row_by_finding = {id(f): r for f, r in zip(findings, rows, strict=True)}
    for item in result.opportunities:
        earlier = previous.get(norm(item.title))
        linked_rows = [row_by_finding[id(f)] for f in item.findings]
        session.add(
            SoftwareOpportunity(
                workspace_id=org.workspace_id,
                organization_id=org.id,
                lineage_id=earlier.lineage_id if earlier else uuid.uuid4(),
                version=(earlier.version + 1) if earlier else 1,
                generation=generation,
                run_id=run.id,
                execution_id=run.execution_id,
                status=earlier.status if earlier else OpportunityStatus.SUGGESTED.value,
                review_note=earlier.review_note if earlier else None,
                reviewed_by_id=earlier.reviewed_by_id if earlier else None,
                reviewed_at=earlier.reviewed_at if earlier else None,
                title=item.title,
                problem=item.problem,
                automation=item.automation,
                business_value=item.business_value,
                effort=item.effort,
                modules=item.modules,
                assumptions=[a.as_dict() for a in item.assumptions],
                inefficiency_ids=[str(r.id) for r in linked_rows],
                workflow_lineage_ids=list(
                    dict.fromkeys(str(r.workflow_lineage_id) for r in linked_rows)
                ),
                capabilities=[
                    {
                        "chunk_id": c.chunk_id,
                        "document_id": c.document_id,
                        "citation": c.citation,
                        "score": c.score,
                    }
                    for c in item.capabilities
                ],
            )
        )
    await session.flush()
    await rescore(session, org, Weights.from_settings(deps.settings))
    run.artifact_version = generation
    return {
        "opportunities": len(result.opportunities),
        "capabilities": len(capabilities),
        "adjustments": result.adjustments,
    }


def _no_llm() -> LLMClient:
    class _Refuse:
        name = "none"

        async def generate(self, *args: Any, **kwargs: Any) -> Any:
            raise StageError("No model call expected here.")

    return _Refuse()


# --- Stage: blueprint (6G) -----------------------------------------------------------------------


def accepted_input(
    row: SoftwareOpportunity, capability_texts: dict[str, str]
) -> AcceptedOpportunity:
    return AcceptedOpportunity(
        ref=str(row.id),
        title=row.title,
        problem=row.problem,
        automation=row.automation,
        business_value=row.business_value,
        modules=tuple(row.modules or []),
        effort=row.effort,
        capabilities=tuple(
            capability_texts.get(c["chunk_id"], c.get("citation", "")) for c in row.capabilities
        ),
        workflow_lineages=tuple(row.workflow_lineage_ids or []),
    )


async def linked_workflows(
    session: AsyncSession, org: Organization, opportunities: Sequence[AcceptedOpportunity]
) -> list[WorkflowInput]:
    lineages = {lineage for o in opportunities for lineage in o.workflow_lineages}
    return [
        workflow_input(w)
        for w in await current_workflows(session, org)
        if str(w.lineage_id) in lineages
    ]


async def run_blueprint(
    session: AsyncSession, org: Organization, run: BuilderRun, deps: BuilderDeps
) -> dict[str, Any]:
    ctx = await load_context(session, org)
    accepted_rows = [
        o
        for o in await current_opportunities(session, org)
        if o.status == OpportunityStatus.ACCEPTED.value
    ]
    accepted = [accepted_input(o, {}) for o in accepted_rows]
    workflows = await linked_workflows(session, org, accepted)
    result, _ = await tracked(
        run,
        deps,
        blueprint_agent.AGENT,
        blueprint_agent.PROMPT,
        lambda llm: build_blueprint(llm, ctx, accepted, workflows),
    )
    version = await next_version(session, org, SoftwareBlueprint)
    await supersede(session, org, SoftwareBlueprint)
    session.add(
        SoftwareBlueprint(
            workspace_id=org.workspace_id,
            organization_id=org.id,
            version=version,
            run_id=run.id,
            execution_id=run.execution_id,
            title=result.blueprint.title,
            opportunity_ids=result.opportunity_refs,
            content=result.blueprint.model_dump(),
            adjustments=result.adjustments,
        )
    )
    run.artifact_version = version
    return {
        "modules": len(result.blueprint.modules),
        "opportunities": len(accepted),
        "adjustments": result.adjustments,
    }


async def blueprint_opportunities(
    session: AsyncSession, org: Organization, blueprint: SoftwareBlueprint
) -> list[SoftwareOpportunity]:
    ids = [uuid.UUID(i) for i in blueprint.opportunity_ids or []]
    rows = {
        str(r.id): r
        for r in await session.scalars(
            scoped(SoftwareOpportunity, org).where(SoftwareOpportunity.id.in_(ids))
        )
    }
    return [rows[str(i)] for i in ids if str(i) in rows]


# --- Stage: automation (6H) ----------------------------------------------------------------------


async def run_automation(
    session: AsyncSession, org: Organization, run: BuilderRun, deps: BuilderDeps
) -> dict[str, Any]:
    ctx = await load_context(session, org)
    blueprint = await current_one(session, org, SoftwareBlueprint)
    opportunity_rows = await blueprint_opportunities(session, org, blueprint)
    accepted = [accepted_input(o, {}) for o in opportunity_rows]
    workflows = await linked_workflows(session, org, accepted)
    content = Blueprint.model_validate(blueprint.content)
    result, _ = await tracked(
        run,
        deps,
        automation_design.AGENT,
        automation_design.PROMPT,
        lambda llm: design_automations(llm, ctx, content, accepted, workflows),
    )
    if not result.automations:
        raise StageError("No automation could be designed for the accepted opportunities.")
    version = await next_version(session, org, AutomationWorkflow)
    await supersede(session, org, AutomationWorkflow)
    for item in result.automations:
        session.add(
            AutomationWorkflow(
                workspace_id=org.workspace_id,
                organization_id=org.id,
                blueprint_id=blueprint.id,
                version=version,
                run_id=run.id,
                execution_id=run.execution_id,
                opportunity_id=uuid.UUID(item.opportunity.ref),
                workflow_id=uuid.UUID(item.workflow.ref),
                workflow_status=item.workflow.status,
                name=item.name,
                trigger=item.trigger,
                approver=item.approver,
                current_steps=item.current_steps,
                proposed_steps=item.proposed_steps,
                adjustments=item.adjustments,
            )
        )
    run.artifact_version = version
    return {"automations": len(result.automations), "adjustments": result.adjustments}


# --- Stage: impact (6I) --------------------------------------------------------------------------


async def pricing_texts(session: AsyncSession, workspace_id: uuid.UUID) -> list[str]:
    rows = await session.scalars(
        scoped_select(KnowledgeDocument, workspace_id).where(
            KnowledgeDocument.doc_type == "pricing_policy",
            KnowledgeDocument.approved.is_(True),
            KnowledgeDocument.status == DocStatus.INDEXED.value,
        )
    )
    return [d.text for d in rows]


async def compute_impact(
    session: AsyncSession,
    org: Organization,
    *,
    overrides: dict[str, Any] | None = None,
    run_id: uuid.UUID | None = None,
) -> ImpactEstimate:
    blueprint = await current_one(session, org, SoftwareBlueprint)
    automations = await current_automations(session, org, blueprint.id)
    previous = await current_one(session, org, ImpactEstimate)
    ids = {str(a.id) for a in automations}
    if overrides is None:
        overrides = {k: v for k, v in (previous.overrides if previous else {}).items() if k in ids}
    findings = await session.scalars(
        scoped(WorkflowInefficiency, org).where(WorkflowInefficiency.is_current.is_(True))
    )
    by_workflow: dict[str, list[dict[str, Any]]] = {}
    for finding in findings:
        by_workflow.setdefault(str(finding.workflow_id), []).extend(finding.assumptions or [])
    inputs = [
        AutomationInput(
            ref=str(a.id),
            name=a.name,
            workflow_status=a.workflow_status,
            current_steps=tuple(a.current_steps or []),
            proposed_steps=tuple(a.proposed_steps or []),
            assumptions=tuple(by_workflow.get(str(a.workflow_id), [])),
        )
        for a in automations
    ]
    result = estimate(
        inputs,
        Blueprint.model_validate(blueprint.content),
        overrides=overrides,
        pricing_texts=await pricing_texts(session, org.workspace_id),
    )
    version = await next_version(session, org, ImpactEstimate)
    await supersede(session, org, ImpactEstimate)
    row = ImpactEstimate(
        workspace_id=org.workspace_id,
        organization_id=org.id,
        blueprint_id=blueprint.id,
        version=version,
        run_id=run_id,
        overrides=overrides,
        workload=result.workload,
        hours_saved=result.hours_saved,
        build_effort=result.build_effort,
        assumptions=result.assumptions,
        price_band=result.price_band,
        price_note=result.price_note,
        rate_card=result.rate_card,
    )
    session.add(row)
    await session.flush()
    return row


async def run_impact(
    session: AsyncSession, org: Organization, run: BuilderRun, deps: BuilderDeps
) -> dict[str, Any]:
    row = await compute_impact(session, org, run_id=run.id)
    run.artifact_version = row.version
    return {
        "hours_saved": row.hours_saved,
        "person_days": {k: row.build_effort.get(k) for k in ("low", "base", "high")},
    }


# --- Stage: proposal (6K) ------------------------------------------------------------------------


async def proposal_inputs(
    session: AsyncSession, org: Organization
) -> tuple[ProposalInputs, SoftwareBlueprint, ImpactEstimate]:
    blueprint = await current_one(session, org, SoftwareBlueprint)
    estimate_row = await current_one(session, org, ImpactEstimate)
    automations = await current_automations(session, org, blueprint.id)
    workflow_ids = {a.workflow_id for a in automations}
    workflows = [w for w in await current_workflows(session, org) if w.id in workflow_ids]
    opportunities = await blueprint_opportunities(session, org, blueprint)
    content = Blueprint.model_validate(blueprint.content)
    names = {str(w.id): w.name for w in workflows}
    inputs = ProposalInputs(
        blueprint_title=content.title,
        blueprint_summary=content.summary,
        modules=tuple(m.name for m in content.modules),
        phases=tuple(p.name for p in content.delivery_phases),
        out_of_scope=tuple(content.out_of_scope),
        workflows=tuple(
            ProposalWorkflow(w.name, w.department, w.status, tuple(w.steps or []))
            for w in workflows
        ),
        automations=tuple(
            ProposalAutomation(
                a.name,
                names.get(str(a.workflow_id), ""),
                a.trigger,
                a.approver,
                tuple(a.proposed_steps or []),
            )
            for a in automations
        ),
        hours_saved=dict(estimate_row.hours_saved or {}),
        assumptions=tuple(estimate_row.assumptions or []),
        opportunities=tuple(o.title for o in opportunities),
    )
    return inputs, blueprint, estimate_row


def lint_context(unconfirmed: Sequence[str]) -> LintContext:
    return LintContext(
        unconfirmed=list(unconfirmed),
        required_sections=list(SECTION_KEYS),
        future_sections=list(FUTURE_SECTIONS),
    )


async def lint_proposal(
    sections: Sequence[dict[str, str]],
    unconfirmed: Sequence[str],
    *,
    llm: LLMClient | None = None,
    facts: Sequence[str] = (),
) -> LintResult:
    result = lint([(s["key"], s["body"]) for s in sections], lint_context(unconfirmed))
    if llm is not None:
        found, usage = await judge(llm, [(s["key"], s["body"]) for s in sections], facts=facts)
        result.violations.extend(found)
        result.judge = True
        result.usage = usage
    return result


async def unconfirmed_names(session: AsyncSession, org: Organization) -> list[str]:
    return [
        w.name
        for w in await current_workflows(session, org)
        if w.status != WorkflowStatus.CONFIRMED.value
    ]


async def run_proposal(
    session: AsyncSession, org: Organization, run: BuilderRun, deps: BuilderDeps
) -> dict[str, Any]:
    ctx = await load_context(session, org)
    inputs, blueprint, estimate_row = await proposal_inputs(session, org)
    language: proposal_agent.Language = "hi" if deps.language == "hi" else "en"

    async def write_and_judge(llm: LLMClient) -> tuple[Any, LintResult]:
        draft = await write_proposal(llm, ctx, inputs, language=language)
        facts = [c.text for c in ctx.usable_claims()]
        judge_llm = llm if deps.settings.guardrail_llm_judge else None
        checked = await lint_proposal(
            draft.sections + draft.one_page, draft.unconfirmed, llm=judge_llm, facts=facts
        )
        return draft, checked

    (draft, checked), _ = await tracked(
        run, deps, proposal_agent.AGENT, proposal_agent.PROMPT, write_and_judge
    )
    previous = await current_one(session, org, SolutionProposal)
    version = await next_version(session, org, SolutionProposal)
    await supersede(session, org, SolutionProposal)
    session.add(
        SolutionProposal(
            workspace_id=org.workspace_id,
            organization_id=org.id,
            blueprint_id=blueprint.id,
            estimate_id=estimate_row.id,
            version=version,
            previous_id=previous.id if previous else None,
            run_id=run.id,
            execution_id=run.execution_id,
            created_by_id=run.created_by_id,
            title=draft.title,
            language=draft.language,
            sections=draft.sections,
            one_page=draft.one_page,
            lint=checked.as_dict(),
            status=ProposalStatus.DRAFT.value,
        )
    )
    run.artifact_version = version
    return {
        "sections": len(draft.sections),
        "violations": len(checked.violations),
        "lint_passed": checked.passed,
    }


RUNNERS: dict[str, Callable[..., Awaitable[dict[str, Any]]]] = {
    Stage.WORKFLOWS.value: run_workflows,
    Stage.INEFFICIENCIES.value: run_inefficiencies,
    Stage.OPPORTUNITIES.value: run_opportunities,
    Stage.BLUEPRINT.value: run_blueprint,
    Stage.AUTOMATION.value: run_automation,
    Stage.IMPACT.value: run_impact,
    Stage.PROPOSAL.value: run_proposal,
}


# --- Running a stage -----------------------------------------------------------------------------


async def execute_stage(session: AsyncSession, run: BuilderRun, deps: BuilderDeps) -> BuilderRun:
    """Run the stage named on ``run`` and record how it ended; expected failures do not raise."""
    if run.status not in ACTIVE:
        return run
    org = await get_scoped(session, Organization, run.organization_id, run.workspace_id)
    if org is None:
        return await finish(session, run, error="The organization no longer exists.")
    reason = await blocked_reason(session, org, run.stage)
    if reason is not None:
        return await finish(session, run, error=reason)
    run.status = RunStatus.RUNNING.value
    run.started_at = datetime.now(UTC)
    await session.commit()
    try:
        summary = await RUNNERS[run.stage](session, org, run, deps)
    except (StageError, LLMError) as exc:
        return await fail_after_rollback(session, run, str(exc))
    except BudgetExceeded:
        return await fail_after_rollback(
            session, run, "The daily AI budget is used up. Try again tomorrow."
        )
    except Exception:
        logger.exception("builder stage %s failed for run %s", run.stage, run.id)
        return await fail_after_rollback(
            session, run, "The stage failed unexpectedly. See the logs."
        )
    run.summary = summary
    return await finish(session, run)


async def fail_after_rollback(session: AsyncSession, run: BuilderRun, error: str) -> BuilderRun:
    """Undo the stage's partial writes, keep the execution link, and record the failure."""
    execution_id = run.execution_id  # read before the rollback expires the row
    await session.rollback()
    await session.refresh(run)
    run.execution_id = run.execution_id or execution_id
    return await finish(session, run, error=error)


async def finish(session: AsyncSession, run: BuilderRun, *, error: str | None = None) -> BuilderRun:
    run.status = RunStatus.FAILED.value if error else RunStatus.SUCCEEDED.value
    run.error = error
    run.finished_at = datetime.now(UTC)
    await session.commit()
    await session.refresh(run)
    return run


# --- Merges --------------------------------------------------------------------------------------


class BuilderRowsMergeHandler:
    """The loser's builder rows of one table move to the winner, and back on revert."""

    def __init__(self, model: Any) -> None:
        self.model = model
        self.table = model.__tablename__

    async def merge(self, ctx: MergeContext) -> dict[str, Any]:
        rows = await ctx.session.scalars(
            scoped_select(self.model, ctx.workspace_id).where(
                self.model.organization_id == ctx.loser.id
            )
        )
        moved = []
        for row in rows:
            row.organization_id = ctx.winner.id
            moved.append(str(row.id))
        await ctx.session.flush()
        return {"moved": moved}

    async def revert(self, ctx: MergeContext, data: dict[str, Any]) -> None:
        for row_id in data.get("moved", []):
            row = await get_scoped(ctx.session, self.model, uuid.UUID(row_id), ctx.workspace_id)
            if row is not None and row.organization_id == ctx.winner.id:
                row.organization_id = ctx.loser.id
        await ctx.session.flush()


for _model in (
    BuilderRun,
    OrganizationWorkflow,
    WorkflowInefficiency,
    SoftwareOpportunity,
    SoftwareBlueprint,
    AutomationWorkflow,
    ImpactEstimate,
    SolutionProposal,
):
    register_merge_handler(BuilderRowsMergeHandler(_model))
