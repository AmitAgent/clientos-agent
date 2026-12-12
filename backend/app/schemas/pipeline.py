"""Pipeline runs (13E, 13F)."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.agent_execution import AgentExecutionRead


class PipelineStart(BaseModel):
    """Without a campaign the run ends once the proposal is approved."""

    campaign_id: uuid.UUID | None = None
    language: Literal["en", "hi"] = "en"


class GateAnswer(BaseModel):
    """The answer at a gate: ``{"action": "continue"}``, ``{"action": "retry"}`` (research
    review), ``{"accept": [ids], "reject": [ids]}`` (opportunities), ``{"approve": true}``
    (proposal, draft)."""

    action: Literal["continue", "retry"] = "continue"
    accept: list[uuid.UUID] = Field(default_factory=list, max_length=100)
    reject: list[uuid.UUID] = Field(default_factory=list, max_length=100)
    approve: bool = False

    def as_answer(self) -> dict[str, Any]:
        answer: dict[str, Any] = {"action": self.action}
        if self.accept:
            answer["accept"] = [str(i) for i in self.accept]
        if self.reject:
            answer["reject"] = [str(i) for i in self.reject]
        if self.approve:
            answer["approve"] = True
        return answer


class PipelineEvent(BaseModel):
    node: str
    status: str
    at: datetime
    ms: int | None = None
    detail: str | None = None


class PipelineRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    organization_name: str | None = None
    status: str
    control: str | None
    current_node: str | None
    gate: dict[str, Any] | None
    options: dict[str, Any]
    state: dict[str, Any]
    history: list[PipelineEvent]
    error: str | None
    cost_usd: float
    llm_calls: int
    job_id: uuid.UUID | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class PipelineRunDetail(PipelineRunRead):
    executions: list[AgentExecutionRead] = Field(default_factory=list)


class PipelineRunPage(BaseModel):
    items: list[PipelineRunRead]
    total: int
    active: int
    limit: int
    spent_today_usd: float
    daily_budget_usd: float
    max_concurrent: int
