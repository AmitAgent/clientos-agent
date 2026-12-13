"""Pipeline runs (13E): start the organization pipeline, read runs, and control them."""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, CurrentWorkspace
from app.core.errors import AppError
from app.core.permissions import Authorized
from app.db.session import get_session
from app.models.organization import Organization
from app.models.pipeline_run import PipelineRun
from app.schemas.agent_execution import AgentExecutionRead
from app.schemas.pipeline import (
    GateAnswer,
    PipelineRunDetail,
    PipelineRunPage,
    PipelineRunRead,
    PipelineStart,
)
from app.services import pipeline
from app.services.agent_tracking import spent_today
from app.services.tenancy import get_scoped, scoped_select

router = APIRouter(tags=["pipeline"], dependencies=Authorized)
Session = Annotated[AsyncSession, Depends(get_session)]
Status = Literal[
    "queued", "running", "waiting", "paused", "failed", "budget_exceeded", "cancelled", "succeeded"
]


async def _name(session: AsyncSession, run: PipelineRun) -> str | None:
    org = await session.get(Organization, run.organization_id)
    return org.name if org else None


async def read(session: AsyncSession, run: PipelineRun) -> PipelineRunRead:
    body = PipelineRunRead.model_validate(run)
    body.organization_name = await _name(session, run)
    return body


async def detail(session: AsyncSession, run: PipelineRun) -> PipelineRunDetail:
    body = PipelineRunDetail.model_validate(run)
    body.organization_name = await _name(session, run)
    items = []
    for row in await pipeline.run_executions(session, run):
        item = AgentExecutionRead.model_validate(row)
        item.error = pipeline.redact(item.error) or None
        items.append(item)
    body.executions = items
    return body


@router.post("/organizations/{org_id}/pipeline", response_model=PipelineRunRead, status_code=202)
async def start_pipeline(
    org_id: uuid.UUID,
    body: PipelineStart,
    request: Request,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
) -> PipelineRunRead:
    org = await get_scoped(session, Organization, org_id, workspace.id)
    if org is None:
        raise AppError("organization_not_found", "Organization not found.", 404)
    run = await pipeline.start_run(
        session,
        org,
        user,
        request.app.state.settings,
        campaign_id=body.campaign_id,
        language=body.language,
    )
    return await read(session, run)


@router.get("/pipeline/runs", response_model=PipelineRunPage)
async def list_runs(
    request: Request,
    workspace: CurrentWorkspace,
    session: Session,
    status: Status | None = None,
    organization_id: uuid.UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> PipelineRunPage:
    statement = scoped_select(PipelineRun, workspace.id)
    if status is not None:
        statement = statement.where(PipelineRun.status == status)
    if organization_id is not None:
        statement = statement.where(PipelineRun.organization_id == organization_id)
    total = await session.scalar(select(func.count()).select_from(statement.subquery()))
    rows = await session.scalars(
        statement.order_by(PipelineRun.created_at.desc(), PipelineRun.id).limit(limit)
    )
    settings = request.app.state.settings
    return PipelineRunPage(
        items=[await read(session, row) for row in rows],
        total=total or 0,
        active=await pipeline.active_count(session, workspace.id),
        limit=limit,
        spent_today_usd=float(await spent_today(session, workspace.id)),
        daily_budget_usd=settings.workspace_daily_ai_budget,
        max_concurrent=settings.pipeline_max_concurrent_runs,
    )


@router.get("/pipeline/runs/{run_id}", response_model=PipelineRunDetail)
async def get_run(
    run_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> PipelineRunDetail:
    return await detail(session, await pipeline.get_run(session, workspace.id, run_id))


@router.post("/pipeline/runs/{run_id}/resume", response_model=PipelineRunRead)
async def resume_run(
    run_id: uuid.UUID,
    body: GateAnswer,
    request: Request,
    workspace: CurrentWorkspace,
    session: Session,
) -> PipelineRunRead:
    run = await pipeline.get_run(session, workspace.id, run_id)
    run = await pipeline.resume(session, run, body.as_answer(), request.app.state.settings)
    return await read(session, run)


@router.post("/pipeline/runs/{run_id}/retry", response_model=PipelineRunRead)
async def retry_run(
    run_id: uuid.UUID, request: Request, workspace: CurrentWorkspace, session: Session
) -> PipelineRunRead:
    run = await pipeline.get_run(session, workspace.id, run_id)
    return await read(session, await pipeline.retry(session, run, request.app.state.settings))


@router.post("/pipeline/runs/{run_id}/pause", response_model=PipelineRunRead)
async def pause_run(
    run_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> PipelineRunRead:
    run = await pipeline.get_run(session, workspace.id, run_id)
    return await read(session, await pipeline.pause(session, run))


@router.post("/pipeline/runs/{run_id}/cancel", response_model=PipelineRunRead)
async def cancel_run(
    run_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> PipelineRunRead:
    run = await pipeline.get_run(session, workspace.id, run_id)
    return await read(session, await pipeline.cancel(session, run))
