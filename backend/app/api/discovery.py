"""Discovery API (2J): start a run with the configured provider and follow its outcome."""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, CurrentWorkspace
from app.core.errors import AppError
from app.core.permissions import Authorized
from app.db.session import get_session
from app.integrations.discovery.base import DiscoveryError, get_configured_provider
from app.jobs.discovery import DISCOVERY_JOB
from app.models.discovery_run import DiscoveryRun, DiscoveryRunStatus
from app.models.job import Job, JobStatus
from app.schemas.discovery import DiscoveryCriteria, DiscoveryRunDetail, DiscoveryRunRead
from app.services.jobs import enqueue_job
from app.services.tenancy import get_scoped, scoped_select

router = APIRouter(prefix="/discovery", tags=["discovery"], dependencies=Authorized)

Session = Annotated[AsyncSession, Depends(get_session)]
ACTIVE = (DiscoveryRunStatus.QUEUED.value, DiscoveryRunStatus.RUNNING.value)


def status_message(run: DiscoveryRun, status: str, error: str | None) -> str:
    if status == DiscoveryRunStatus.QUEUED.value:
        return "Waiting for the worker to start."
    if status == DiscoveryRunStatus.RUNNING.value:
        return "Searching and checking for duplicates."
    if status == DiscoveryRunStatus.FAILED.value:
        return f"Failed: {error or 'unknown error'}"
    counts = (
        f"{run.results_count} found: {run.created_count} new, "
        f"{run.duplicate_count} duplicates, {run.invalid_count} invalid."
    )
    if run.stop_reason == "cost_cap":
        return (
            f"Stopped early at the cost cap after {run.calls_made} calls "
            f"(~${float(run.estimated_cost_usd):.2f}). {counts}"
        )
    if run.stop_reason == "no_more_results":
        return f"The provider had no more results. {counts}"
    return counts


READ_FIELDS = [
    name
    for name in DiscoveryRunDetail.model_fields
    if name not in {"status", "error", "progress", "status_message", "estimated_cost_usd"}
]


async def _read(
    session: AsyncSession, run: DiscoveryRun, detail: bool
) -> DiscoveryRunRead | DiscoveryRunDetail:
    """The run as stored, reconciled with its job: a job that failed outside the handler (for
    example a worker crash) shows the run as failed instead of running forever."""
    job = await session.get(Job, run.job_id) if run.job_id else None
    status, error = run.status, run.error
    if status in ACTIVE and job is not None and job.status == JobStatus.FAILED.value:
        status, error = DiscoveryRunStatus.FAILED.value, job.error or "The job failed."
    values: dict[str, Any] = {name: getattr(run, name) for name in READ_FIELDS}
    values.update(
        status=status,
        error=error,
        estimated_cost_usd=float(run.estimated_cost_usd),
        progress=100
        if status == DiscoveryRunStatus.SUCCEEDED.value
        else (job.progress if job else 0),
        status_message=status_message(run, status, error),
    )
    if detail:
        return DiscoveryRunDetail.model_validate(values)
    values.pop("results")
    return DiscoveryRunRead.model_validate(values)


@router.post("/runs", response_model=DiscoveryRunRead, status_code=202)
async def start_run(
    criteria: DiscoveryCriteria,
    request: Request,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
) -> DiscoveryRunRead | DiscoveryRunDetail:
    settings = request.app.state.settings
    try:  # fail now, not in the worker, when the provider is unknown or has no API key
        provider = get_configured_provider(settings)
    except DiscoveryError as exc:
        raise AppError("discovery_unavailable", str(exc), 400) from exc

    active = await session.scalar(
        scoped_select(DiscoveryRun, workspace.id).where(DiscoveryRun.status.in_(ACTIVE)).limit(1)
    )
    if active is not None and (await _read(session, active, False)).status in ACTIVE:
        raise AppError(
            "discovery_running",
            "A discovery run is already in progress. Wait for it to finish.",
            409,
        )

    run = DiscoveryRun(
        workspace_id=workspace.id,
        provider=provider.name,
        criteria=criteria.model_dump(mode="json"),
        created_by_id=user.id,
    )
    session.add(run)
    await session.commit()
    job = await enqueue_job(
        session, workspace.id, DISCOVERY_JOB, {"run_id": str(run.id)}, max_tries=1
    )
    run.job_id = job.id
    await session.commit()
    await session.refresh(run)
    return await _read(session, run, False)


@router.get("/runs", response_model=list[DiscoveryRunRead])
async def list_runs(
    workspace: CurrentWorkspace,
    session: Session,
    limit: Annotated[int, Query(ge=1, le=50)] = 10,
) -> list[DiscoveryRunRead | DiscoveryRunDetail]:
    runs = await session.scalars(
        scoped_select(DiscoveryRun, workspace.id)
        .order_by(DiscoveryRun.created_at.desc(), DiscoveryRun.id)
        .limit(limit)
    )
    return [await _read(session, run, False) for run in runs]


@router.get("/runs/{run_id}", response_model=DiscoveryRunDetail)
async def read_run(
    run_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> DiscoveryRunRead | DiscoveryRunDetail:
    run = await get_scoped(session, DiscoveryRun, run_id, workspace.id)
    if run is None:
        raise AppError("not_found", "Discovery run not found.", 404)
    return await _read(session, run, True)
