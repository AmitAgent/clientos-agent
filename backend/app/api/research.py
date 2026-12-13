"""Organization research API (4D-4F): start runs, follow them, read the profile and the claims.

Everything is under ``/organizations/{org_id}/research`` and scoped to the caller's workspace.
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, CurrentWorkspace
from app.core.config import Settings
from app.core.errors import AppError
from app.core.permissions import Authorized
from app.db.session import get_session
from app.integrations.llm.base import LLMError, get_llm_client
from app.jobs.research_organization import RESEARCH_JOB
from app.models.job import Job, JobStatus
from app.models.organization import Organization
from app.models.organization_profile import OrganizationProfile
from app.models.organization_research import OrganizationResearch, ResearchStatus
from app.models.research_claim import ResearchClaim
from app.models.workspace import Workspace
from app.schemas.claims import ClaimRead, ClaimUpdate
from app.schemas.research import (
    NeedsConfirmationItem,
    NeedsConfirmationList,
    ProfileRead,
    ResearchClaimList,
    ResearchOverview,
    ResearchRunDetail,
    ResearchRunRead,
)
from app.services.claims import ORGANIZATION, apply_review
from app.services.jobs import enqueue_job
from app.services.research import ACTIVE, active_research, current_claims
from app.services.research_validation import is_stale, needs_confirmation, refresh_confidence
from app.services.taxonomy import get_taxonomy
from app.services.tenancy import get_scoped, scoped_select

router = APIRouter(
    prefix="/organizations/{org_id}/research", tags=["research"], dependencies=Authorized
)

Session = Annotated[AsyncSession, Depends(get_session)]

RUN_FIELDS = [
    name
    for name in ResearchRunRead.model_fields
    if name
    not in {
        "status",
        "error",
        "progress",
        "status_message",
        "search_cost_usd",
        "llm_cost_usd",
        "total_cost_usd",
    }
]


async def get_org(session: AsyncSession, workspace: Workspace, org_id: uuid.UUID) -> Organization:
    org = await get_scoped(session, Organization, org_id, workspace.id)
    if org is None:
        raise AppError("not_found", "Organization not found.", 404)
    return org


async def get_profile(
    session: AsyncSession, workspace_id: uuid.UUID, org_id: uuid.UUID
) -> OrganizationProfile | None:
    return await session.scalar(
        scoped_select(OrganizationProfile, workspace_id).where(
            OrganizationProfile.organization_id == org_id
        )
    )


def status_message(run: OrganizationResearch, status: str, error: str | None) -> str:
    if status == ResearchStatus.QUEUED.value:
        return "Waiting for the worker to start."
    if status == ResearchStatus.RUNNING.value:
        return "Reading the organization's pages."
    if status == ResearchStatus.FAILED.value:
        return f"Failed: {error or 'unknown error'}"
    pages = f"{run.pages_fetched} of {len(run.pages)} pages read"
    claims = f"{run.claims_count} new claims"
    if run.stop_reason == "budget":
        return f"Stopped early: the daily AI budget ran out. {pages}, {claims}."
    if run.stop_reason == "page_cap":
        return f"Done at the page cap of {run.page_cap}. {pages}, {claims}."
    return f"Done. {pages}, {claims}."


async def read_run(
    session: AsyncSession, run: OrganizationResearch, detail: bool = False
) -> ResearchRunRead:
    """The run as stored, reconciled with its job: a job that failed outside the handler (for
    example a worker crash) shows the run as failed instead of running forever."""
    job = await session.get(Job, run.job_id) if run.job_id else None
    status, error = run.status, run.error
    if status in ACTIVE and job is not None and job.status == JobStatus.FAILED.value:
        status, error = ResearchStatus.FAILED.value, job.error or "The job failed."
    values: dict[str, Any] = {name: getattr(run, name) for name in RUN_FIELDS}
    search_cost, llm_cost = float(run.search_cost_usd), float(run.llm_cost_usd)
    values.update(
        status=status,
        error=error,
        progress=100 if status in ("succeeded", "failed") else (job.progress if job else 0),
        status_message=status_message(run, status, error),
        search_cost_usd=search_cost,
        llm_cost_usd=llm_cost,
        total_cost_usd=round(search_cost + llm_cost, 6),
    )
    if detail:
        return ResearchRunDetail.model_validate({**values, "pages": run.pages})
    return ResearchRunRead.model_validate(values)


COMPUTED_PROFILE_FIELDS = {"industry_label", "sub_industry_label", "stale"}


def read_profile(profile: OrganizationProfile, settings: Settings) -> ProfileRead:
    values = {
        name: getattr(profile, name)
        for name in ProfileRead.model_fields
        if name not in COMPUTED_PROFILE_FIELDS
    }
    industry = get_taxonomy().get(profile.industry)
    sub = industry.sub(profile.sub_industry) if industry else None
    values.update(
        industry_label=industry.label if industry else None,
        sub_industry_label=sub.label if sub else None,
        stale=is_stale(profile, settings.research_stale_after_days),
    )
    return ProfileRead.model_validate(values)


@router.post("", response_model=ResearchRunRead, status_code=202)
async def start_research(
    org_id: uuid.UUID,
    request: Request,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
) -> ResearchRunRead:
    """Start a research run, or run it again. Earlier runs and their claims are kept."""
    org = await get_org(session, workspace, org_id)
    if org.merged_into_id is not None:
        raise AppError(
            "organization_merged", "This organization was merged; research the other one.", 409
        )
    try:  # fail now, not in the worker, when the model provider is not configured
        get_llm_client(request.app.state.settings)
    except LLMError as exc:
        raise AppError("research_unavailable", str(exc), 400) from exc

    active = await active_research(session, workspace.id, org.id)
    if active is not None and (await read_run(session, active)).status in ACTIVE:
        raise AppError(
            "research_running",
            "Research for this organization is already in progress. Wait for it to finish.",
            409,
        )

    run = OrganizationResearch(
        workspace_id=workspace.id,
        organization_id=org.id,
        created_by_id=user.id,
        page_cap=request.app.state.settings.research_max_pages,
    )
    session.add(run)
    await session.commit()
    job = await enqueue_job(
        session, workspace.id, RESEARCH_JOB, {"research_id": str(run.id)}, max_tries=1
    )
    run.job_id = job.id
    await session.commit()
    await session.refresh(run)
    return await read_run(session, run)


@router.get("", response_model=ResearchOverview)
async def research_overview(
    org_id: uuid.UUID, request: Request, workspace: CurrentWorkspace, session: Session
) -> ResearchOverview:
    """The profile, the latest run (and the active one, while research is running) and counts.
    ``profile.stale`` is true once research is older than ``RESEARCH_STALE_AFTER_DAYS``."""
    settings: Settings = request.app.state.settings
    org = await get_org(session, workspace, org_id)
    profile = await get_profile(session, workspace.id, org.id)
    latest = await session.scalar(
        scoped_select(OrganizationResearch, workspace.id)
        .where(OrganizationResearch.organization_id == org.id)
        .order_by(OrganizationResearch.created_at.desc(), OrganizationResearch.id)
        .limit(1)
    )
    latest_read = await read_run(session, latest) if latest is not None else None
    active = latest_read if latest_read is not None and latest_read.status in ACTIVE else None
    claims = await current_claims(
        session, workspace.id, org.id, profile.latest_research_id if profile else None
    )
    return ResearchOverview(
        organization_id=org.id,
        profile=read_profile(profile, settings) if profile else None,
        latest_run=latest_read,
        active_run=active,
        claims_total=len(claims),
        needs_confirmation_count=len(needs_confirmation(claims)),
        stale_after_days=settings.research_stale_after_days,
    )


@router.get("/runs", response_model=list[ResearchRunRead])
async def list_runs(
    org_id: uuid.UUID,
    workspace: CurrentWorkspace,
    session: Session,
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
) -> list[ResearchRunRead]:
    org = await get_org(session, workspace, org_id)
    runs = await session.scalars(
        scoped_select(OrganizationResearch, workspace.id)
        .where(OrganizationResearch.organization_id == org.id)
        .order_by(OrganizationResearch.created_at.desc(), OrganizationResearch.id)
        .limit(limit)
    )
    return [await read_run(session, run) for run in runs]


@router.get("/runs/{run_id}", response_model=ResearchRunDetail)
async def read_research_run(
    org_id: uuid.UUID, run_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> ResearchRunRead:
    org = await get_org(session, workspace, org_id)
    run = await get_scoped(session, OrganizationResearch, run_id, workspace.id)
    if run is None or run.organization_id != org.id:
        raise AppError("not_found", "Research run not found.", 404)
    return await read_run(session, run, detail=True)


@router.get("/claims", response_model=ResearchClaimList)
async def list_current_claims(
    org_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> ResearchClaimList:
    """The claims that describe the organization now (see services.research.current_claims)."""
    org = await get_org(session, workspace, org_id)
    profile = await get_profile(session, workspace.id, org.id)
    rows = await current_claims(
        session, workspace.id, org.id, profile.latest_research_id if profile else None
    )
    return ResearchClaimList(items=[ClaimRead.model_validate(r) for r in rows], total=len(rows))


@router.get("/needs-confirmation", response_model=NeedsConfirmationList)
async def list_needs_confirmation(
    org_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> NeedsConfirmationList:
    """Current claims a person should confirm, reject or edit, with the reasons; flagged first."""
    org = await get_org(session, workspace, org_id)
    profile = await get_profile(session, workspace.id, org.id)
    rows = await current_claims(
        session, workspace.id, org.id, profile.latest_research_id if profile else None
    )
    items = [
        NeedsConfirmationItem(claim=ClaimRead.model_validate(claim), reasons=reasons)
        for claim, reasons in needs_confirmation(rows)
    ]
    return NeedsConfirmationList(items=items, total=len(items))


@router.patch("/claims/{claim_id}", response_model=ClaimRead)
async def review_claim(
    org_id: uuid.UUID,
    claim_id: uuid.UUID,
    body: ClaimUpdate,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> ClaimRead:
    """Confirm, reject, reopen or edit one of the organization's claims. Only a user can confirm
    or reject; the profile's confidence is recomputed. A confirmed or rejected claim keeps its
    review through later research runs."""
    org = await get_org(session, workspace, org_id)
    claim = await get_scoped(session, ResearchClaim, claim_id, workspace.id)
    if claim is None or claim.subject_type != ORGANIZATION or claim.subject_id != org.id:
        raise AppError("not_found", "Claim not found.", 404)
    apply_review(claim, body, user)
    await session.flush()
    profile = await get_profile(session, workspace.id, org.id)
    if profile is not None:
        await refresh_confidence(session, profile, org.id)
    await session.commit()
    await session.refresh(claim)
    return ClaimRead.model_validate(claim)
