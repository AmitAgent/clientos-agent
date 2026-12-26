"""Builder run API (6M) and the stage artifacts (6D-6I).

Everything is under ``/organizations/{org_id}/builder`` and scoped to the caller's workspace.

* ``GET ""`` lists every stage with its status, whether it can run, and whether it is stale.
* ``POST /{stage}`` queues a stage as a job. It is refused (409) while its prerequisite is missing
  or another stage of the organization is running. Re-running writes a new version.
* Artifact reads: ``/inefficiencies``, ``/opportunities``, ``/blueprint``, ``/blueprints``,
  ``/automation``, ``/impact``, ``/proposals``.
* Owner decisions: accept or reject opportunities, set their order, rescore them with other
  weights, and replace impact assumptions with confirmed values.

Workflows have their own router (``api/workflows.py``); proposals once created are under
``/proposals`` (``api/proposals.py``).
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, CurrentWorkspace, audit_action
from app.api.proposals import read_proposal
from app.core.config import Settings
from app.core.errors import AppError
from app.core.permissions import Authorized
from app.db.session import get_session
from app.integrations.llm.base import LLMError, get_llm_client
from app.jobs.builder_stage import BUILDER_JOB, NO_MODEL_STAGES
from app.models.builder import (
    BuilderRun,
    ImpactEstimate,
    RunStatus,
    SoftwareBlueprint,
    SoftwareOpportunity,
    SolutionProposal,
)
from app.models.job import Job, JobStatus
from app.models.organization import Organization
from app.models.workspace import Workspace
from app.schemas.builder import (
    AutomationRead,
    BlueprintRead,
    BuilderOverview,
    BuilderRunRead,
    ImpactOverrides,
    ImpactRead,
    InefficiencyRead,
    OpportunityOrder,
    OpportunityRead,
    OpportunityReview,
    ProposalRead,
    ScoringWeights,
    StageName,
)
from app.services import builder as builder_service
from app.services import builder_review as review
from app.services.builder import (
    ACTIVE,
    blocked_reason,
    compute_impact,
    current_automations,
    current_one,
    current_opportunities,
    current_workflows,
    rescore,
    scoped,
)
from app.services.jobs import enqueue_job
from app.services.opportunity_scoring import Weights
from app.services.products import product_for
from app.services.tenancy import get_scoped

router = APIRouter(
    prefix="/organizations/{org_id}/builder", tags=["builder"], dependencies=Authorized
)

Session = Annotated[AsyncSession, Depends(get_session)]


async def get_org(session: AsyncSession, workspace: Workspace, org_id: uuid.UUID) -> Organization:
    org = await get_scoped(session, Organization, org_id, workspace.id)
    if org is None:
        raise AppError("not_found", "Organization not found.", 404)
    return org


async def read_run(session: AsyncSession, run: BuilderRun) -> BuilderRunRead:
    """The run as stored, reconciled with its job: a job that failed outside the handler (for
    example a worker crash) shows the run as failed instead of running forever."""
    status, error = run.status, run.error
    if status in ACTIVE and run.job_id is not None:
        job = await session.get(Job, run.job_id)
        if job is not None and job.status == JobStatus.FAILED.value:
            status, error = RunStatus.FAILED.value, job.error or "The job failed."
    return BuilderRunRead.model_validate(
        {
            "id": run.id,
            "stage": run.stage,
            "status": status,
            "artifact_version": run.artifact_version,
            "summary": run.summary or {},
            "error": error,
            "created_at": run.created_at,
            "started_at": run.started_at,
            "finished_at": run.finished_at,
        }
    )


# --- Stages --------------------------------------------------------------------------------------


@router.get("", response_model=BuilderOverview)
async def builder_overview(
    org_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> BuilderOverview:
    org = await get_org(session, workspace, org_id)
    product = await product_for(session, org)
    return BuilderOverview(
        organization_id=org.id,
        product=product.name if product else None,
        stages=await review.stage_states(session, org, read_run),
    )


@router.get("/runs", response_model=list[BuilderRunRead])
async def list_runs(
    org_id: uuid.UUID,
    workspace: CurrentWorkspace,
    session: Session,
    stage: StageName | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
) -> list[BuilderRunRead]:
    org = await get_org(session, workspace, org_id)
    statement = scoped(BuilderRun, org)
    if stage is not None:
        statement = statement.where(BuilderRun.stage == stage)
    rows = await session.scalars(
        statement.order_by(BuilderRun.created_at.desc(), BuilderRun.id).limit(limit)
    )
    return [await read_run(session, r) for r in rows]


@router.get("/runs/{run_id}", response_model=BuilderRunRead)
async def get_run(
    org_id: uuid.UUID, run_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> BuilderRunRead:
    org = await get_org(session, workspace, org_id)
    run = await get_scoped(session, BuilderRun, run_id, workspace.id)
    if run is None or run.organization_id != org.id:
        raise AppError("not_found", "Builder run not found.", 404)
    return await read_run(session, run)


@router.post("/{stage}", response_model=BuilderRunRead, status_code=202)
async def start_stage(
    org_id: uuid.UUID,
    stage: StageName,
    request: Request,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
    language: Annotated[str, Query(pattern="^(en|hi)$")] = "en",
) -> BuilderRunRead:
    """Queue one stage. ``language`` applies to the proposal stage (``en`` or ``hi``)."""
    org = await get_org(session, workspace, org_id)
    if org.merged_into_id is not None:
        raise AppError("organization_merged", "This organization was merged; use the other.", 409)
    reason = await blocked_reason(session, org, stage)
    if reason is not None:
        raise AppError("stage_blocked", reason, 409)
    if stage not in NO_MODEL_STAGES:
        try:  # fail now, not in the worker, when the model provider is not configured
            get_llm_client(request.app.state.settings)
        except LLMError as exc:
            raise AppError("builder_unavailable", str(exc), 400) from exc
    active = await review.active_run(session, org)
    if active is not None and (await read_run(session, active)).status in ACTIVE:
        raise AppError(
            "builder_running",
            f"The {active.stage} stage is running for this organization. Wait for it to finish.",
            409,
        )
    run = BuilderRun(
        workspace_id=workspace.id, organization_id=org.id, stage=stage, created_by_id=user.id
    )
    session.add(run)
    await session.commit()
    job = await enqueue_job(
        session,
        workspace.id,
        BUILDER_JOB,
        {"run_id": str(run.id), "language": language},
        max_tries=1,
    )
    run.job_id = job.id
    await session.commit()
    await session.refresh(run)
    return await read_run(session, run)


# --- Inefficiencies (6D) -------------------------------------------------------------------------


@router.get("/inefficiencies", response_model=list[InefficiencyRead])
async def list_inefficiencies(
    org_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> list[InefficiencyRead]:
    """Current findings, best first: findings on confirmed workflows rank above hypothesized."""
    org = await get_org(session, workspace, org_id)
    rows = await builder_service.current_findings(session, org)
    names = {w.id: w.name for w in await current_workflows(session, org, include_rejected=True)}
    return [
        InefficiencyRead.model_validate(
            {
                **{f: getattr(r, f) for f in InefficiencyRead.model_fields if f != "workflow_name"},
                "workflow_name": names.get(r.workflow_id) if r.workflow_id else None,
            }
        )
        for r in rows
    ]


# --- Opportunities (6E, 6F) ----------------------------------------------------------------------


def read_opportunity(row: SoftwareOpportunity) -> OpportunityRead:
    return OpportunityRead.model_validate(row, from_attributes=True)


@router.get("/opportunities", response_model=list[OpportunityRead])
async def list_opportunities(
    org_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> list[OpportunityRead]:
    """Current opportunities in order: the owner's manual order first, then by score. Each has its
    score components and the rationale."""
    org = await get_org(session, workspace, org_id)
    return [read_opportunity(r) for r in await current_opportunities(session, org)]


@router.patch("/opportunities/{opportunity_id}", response_model=OpportunityRead)
async def review_opportunity(
    org_id: uuid.UUID,
    opportunity_id: uuid.UUID,
    body: OpportunityReview,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> OpportunityRead:
    org = await get_org(session, workspace, org_id)
    row = await review.get_opportunity(session, org, opportunity_id)
    review.review_opportunity(row, body, user)
    await session.commit()
    await session.refresh(row)
    return read_opportunity(row)


@router.put("/opportunities/order", response_model=list[OpportunityRead])
async def order_opportunities(
    org_id: uuid.UUID, body: OpportunityOrder, workspace: CurrentWorkspace, session: Session
) -> list[OpportunityRead]:
    """Set a manual order (first is most important); ids not listed follow, by score."""
    org = await get_org(session, workspace, org_id)
    await review.set_order(session, org, body.ids)
    await session.commit()
    return [read_opportunity(r) for r in await current_opportunities(session, org)]


@router.post("/opportunities/rescore", response_model=list[OpportunityRead])
async def rescore_opportunities(
    org_id: uuid.UUID,
    request: Request,
    workspace: CurrentWorkspace,
    session: Session,
    body: ScoringWeights | None = None,
) -> list[OpportunityRead]:
    """Score the current opportunities again, with the given weights or the configured ones."""
    org = await get_org(session, workspace, org_id)
    settings: Settings = request.app.state.settings
    weights = (
        Weights(body.impact, body.effort, body.confidence, body.fit)
        if body is not None
        else Weights.from_settings(settings)
    )
    try:
        await rescore(session, org, weights)
    except ValueError as exc:
        raise AppError("invalid_weights", str(exc), 422) from exc
    await session.commit()
    return [read_opportunity(r) for r in await current_opportunities(session, org)]


# --- Blueprint (6G), automation (6H), impact (6I) ------------------------------------------------


def read_blueprint(row: SoftwareBlueprint) -> BlueprintRead:
    return BlueprintRead.model_validate(row, from_attributes=True)


@router.get("/blueprint", response_model=BlueprintRead)
async def current_blueprint(
    org_id: uuid.UUID,
    workspace: CurrentWorkspace,
    session: Session,
    version: int | None = None,
) -> BlueprintRead:
    org = await get_org(session, workspace, org_id)
    if version is None:
        row = await current_one(session, org, SoftwareBlueprint)
    else:
        row = await session.scalar(
            scoped(SoftwareBlueprint, org).where(SoftwareBlueprint.version == version)
        )
    if row is None:
        raise AppError("not_found", "No blueprint yet.", 404)
    return read_blueprint(row)


@router.get("/blueprints", response_model=list[BlueprintRead])
async def list_blueprints(
    org_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> list[BlueprintRead]:
    org = await get_org(session, workspace, org_id)
    rows = await session.scalars(
        scoped(SoftwareBlueprint, org).order_by(SoftwareBlueprint.version.desc())
    )
    return [read_blueprint(r) for r in rows]


@router.get("/automation", response_model=list[AutomationRead])
async def list_automation(
    org_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> list[AutomationRead]:
    """Current-versus-proposed steps for the current blueprint."""
    org = await get_org(session, workspace, org_id)
    blueprint = await current_one(session, org, SoftwareBlueprint)
    if blueprint is None:
        return []
    return [
        AutomationRead.model_validate(r, from_attributes=True)
        for r in await current_automations(session, org, blueprint.id)
    ]


def read_impact(row: ImpactEstimate) -> ImpactRead:
    return ImpactRead.model_validate(row, from_attributes=True)


@router.get("/impact", response_model=ImpactRead)
async def current_impact(
    org_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> ImpactRead:
    """The current estimate. ``price_band`` is for the owner only; it never reaches a proposal."""
    org = await get_org(session, workspace, org_id)
    row = await current_one(session, org, ImpactEstimate)
    if row is None:
        raise AppError("not_found", "No estimate yet.", 404)
    return read_impact(row)


@router.put("/impact/overrides", response_model=ImpactRead)
async def set_impact_overrides(
    org_id: uuid.UUID,
    body: ImpactOverrides,
    request: Request,
    workspace: CurrentWorkspace,
    session: Session,
) -> ImpactRead:
    """Replace assumptions with values the owner confirmed, per automation, and estimate again
    (a new version). Send an empty object to go back to the assumptions."""
    org = await get_org(session, workspace, org_id)
    reason = await blocked_reason(session, org, "impact")
    if reason is not None:
        raise AppError("stage_blocked", reason, 409)
    blueprint = await current_one(session, org, SoftwareBlueprint)
    known = {str(a.id) for a in await current_automations(session, org, blueprint.id)}
    unknown = [k for k in body.overrides if k not in known]
    if unknown:
        raise AppError("not_found", f"Not current automations: {', '.join(unknown)}.", 404)
    overrides: dict[str, Any] = {
        ref: {name: value.model_dump() for name, value in values.items()}
        for ref, values in body.overrides.items()
    }
    row = await compute_impact(session, org, overrides=overrides)
    await audit_action(
        request,
        session,
        "impact.override",
        target_type="organization",
        target_id=org.id,
        details={"overrides": overrides},
    )
    await session.commit()
    await session.refresh(row)
    return read_impact(row)


# --- Proposals (6K) ------------------------------------------------------------------------------


@router.get("/proposals", response_model=list[ProposalRead])
async def list_proposals(
    org_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> list[ProposalRead]:
    """Every proposal version for the organization, newest first."""
    org = await get_org(session, workspace, org_id)
    rows = await session.scalars(
        scoped(SolutionProposal, org).order_by(SolutionProposal.version.desc())
    )
    return [await read_proposal(session, r) for r in rows]
