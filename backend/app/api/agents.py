"""Agent management (14C): the 13 agents with their configuration and recent use."""

from datetime import UTC, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentWorkspace, audit_action
from app.core.permissions import Authorized
from app.core.prompts import default_registry
from app.db.session import get_session
from app.models.agent_configuration import AgentConfiguration
from app.models.agent_execution import AgentExecution
from app.services import agent_config

router = APIRouter(prefix="/agents", tags=["agents"], dependencies=Authorized)
Session = Annotated[AsyncSession, Depends(get_session)]


class AgentUpdate(BaseModel):
    enabled: bool | None = None
    model_tier: Literal["fast", "smart"] | None = None
    clear_model_tier: bool = False
    temperature: float | None = Field(default=None, ge=0, le=1.5)
    clear_temperature: bool = False
    prompt_versions: dict[str, int] | None = None
    autonomy: Literal["draft_only"] | None = None

    def changes(self) -> dict[str, Any]:
        found: dict[str, Any] = {}
        for key in ("enabled", "model_tier", "temperature", "prompt_versions", "autonomy"):
            value = getattr(self, key)
            if value is not None:
                found[key] = value
        if self.clear_model_tier:
            found["model_tier"] = None
        if self.clear_temperature:
            found["temperature"] = None
        return found


def _view(
    spec: agent_config.AgentSpec, row: AgentConfiguration | None, usage: dict[str, Any]
) -> dict[str, Any]:
    registry = default_registry()
    return {
        "key": spec.key,
        "name": spec.name,
        "description": spec.description,
        "subphases": spec.subphases,
        "available": spec.built,
        "uses_llm": spec.uses_llm,
        "enabled": row.enabled if row else spec.built,
        "model_tier": row.model_tier if row else None,
        "temperature": row.temperature if row else None,
        "autonomy": row.autonomy if row else "draft_only",
        "prompts": [
            {
                "name": name,
                "versions": registry.versions(name),
                "pinned": (row.prompt_versions or {}).get(name) if row else None,
            }
            for name in spec.prompts
        ],
        "usage_7d": usage,
    }


async def _usage(session: AsyncSession, workspace_id: Any) -> dict[str, dict[str, Any]]:
    since = datetime.now(UTC) - timedelta(days=7)
    rows = await session.execute(
        select(
            AgentExecution.agent,
            func.count(),
            func.count().filter(AgentExecution.status == "failed"),
            func.coalesce(func.sum(AgentExecution.cost_usd), 0),
        )
        .where(AgentExecution.workspace_id == workspace_id, AgentExecution.created_at >= since)
        .group_by(AgentExecution.agent)
    )
    per_agent: dict[str, dict[str, Any]] = {}
    for name, runs, failed, cost in rows.all():
        key = next((a.key for a in agent_config.AGENTS if name in a.executions), None)
        if key is None:
            continue
        found = per_agent.setdefault(key, {"runs": 0, "failed": 0, "cost_usd": 0.0})
        found["runs"] += runs
        found["failed"] += failed
        found["cost_usd"] += float(cost)
    return per_agent


@router.get("")
async def list_agents(workspace: CurrentWorkspace, session: Session) -> dict[str, Any]:
    """All 13 agents; built ones get their default configuration on first read."""
    rows = await agent_config.configurations(session, workspace.id, seed=True)
    await session.commit()
    usage = await _usage(session, workspace.id)
    empty = {"runs": 0, "failed": 0, "cost_usd": 0.0}
    return {
        "items": [
            _view(spec, rows.get(spec.key), usage.get(spec.key, empty))
            for spec in agent_config.AGENTS
        ]
    }


@router.patch("/{key}")
async def update_agent(
    key: str, body: AgentUpdate, request: Request, workspace: CurrentWorkspace, session: Session
) -> dict[str, Any]:
    """Change how an agent runs; it applies from the next job."""
    changes = body.changes()
    row = await agent_config.update(session, workspace.id, key, changes)
    await audit_action(
        request, session, "agent.update", target_type="agent", target_id=key, details=changes
    )
    await session.commit()
    usage = await _usage(session, workspace.id)
    return _view(
        agent_config.spec(key), row, usage.get(key, {"runs": 0, "failed": 0, "cost_usd": 0.0})
    )
