"""Response schemas for agent executions (3D)."""

import uuid
from datetime import datetime

from pydantic import BaseModel, ConfigDict


class AgentExecutionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    agent: str
    status: str
    prompt_name: str | None
    prompt_version: int | None
    prompt_hash: str | None
    provider: str | None
    model: str | None
    tier: str | None
    llm_calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: float
    cost_known: bool
    latency_ms: int
    error_type: str | None
    error: str | None
    entity_type: str | None
    entity_id: uuid.UUID | None
    parent_id: uuid.UUID | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class AgentExecutionPage(BaseModel):
    items: list[AgentExecutionRead]
    total: int
    limit: int
    offset: int
    # Today's (UTC) spend for the workspace and the configured cap, both in USD.
    spent_today_usd: float
    daily_budget_usd: float
