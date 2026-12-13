"""Agent execution log (3D): every recorded agent run of the workspace, newest first."""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentWorkspace
from app.core.permissions import Authorized
from app.db.session import get_session
from app.models.agent_execution import AgentExecution
from app.schemas.agent_execution import AgentExecutionPage, AgentExecutionRead
from app.services.agent_tracking import spent_today
from app.services.tenancy import scoped_select

router = APIRouter(prefix="/agent-executions", tags=["agent-executions"], dependencies=Authorized)

Session = Annotated[AsyncSession, Depends(get_session)]


@router.get("", response_model=AgentExecutionPage)
async def list_agent_executions(
    request: Request,
    workspace: CurrentWorkspace,
    session: Session,
    agent: Annotated[str | None, Query(max_length=100)] = None,
    status: Literal["running", "succeeded", "failed", "blocked"] | None = None,
    entity_type: Annotated[str | None, Query(max_length=50)] = None,
    entity_id: uuid.UUID | None = None,
    parent_id: uuid.UUID | None = None,
    since: datetime | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 25,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AgentExecutionPage:
    statement = scoped_select(AgentExecution, workspace.id)
    filters = (
        (AgentExecution.agent, agent),
        (AgentExecution.status, status),
        (AgentExecution.entity_type, entity_type),
        (AgentExecution.entity_id, entity_id),
        (AgentExecution.parent_id, parent_id),
    )
    for column, value in filters:
        if value is not None:
            statement = statement.where(column == value)
    if since is not None:
        statement = statement.where(AgentExecution.created_at >= since)

    total = await session.scalar(select(func.count()).select_from(statement.subquery()))
    rows = await session.scalars(
        statement.order_by(
            AgentExecution.created_at.desc(),
            AgentExecution.started_at.desc().nulls_last(),
            AgentExecution.id,
        )
        .limit(limit)
        .offset(offset)
    )
    return AgentExecutionPage(
        items=[AgentExecutionRead.model_validate(row) for row in rows],
        total=total or 0,
        limit=limit,
        offset=offset,
        spent_today_usd=float(await spent_today(session, workspace.id)),
        daily_budget_usd=request.app.state.settings.workspace_daily_ai_budget,
    )
