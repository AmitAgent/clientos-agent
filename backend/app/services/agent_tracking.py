"""Agent execution tracking and the daily AI budget (3D).

    async with track_execution(workspace_id, "org_summary", prompt=rendered,
                               entity=("organization", org.id)) as run:
        llm = run.llm(get_llm_client(settings))
        result = await run_structured(llm, Summary, rendered.messages())

Every LLM call made through ``run.llm(...)`` is counted on one ``agent_executions`` row: calls,
tokens, estimated cost, provider, model and tier. The row is written when the block starts
(status ``running``) and finished when it ends: ``succeeded``, or ``failed`` with the error type
and message, after which the exception propagates unchanged.

Budget: before the block starts, and again before every call, today's spend for the workspace
(UTC day, all executions) plus this run's spend so far is compared with
``WORKSPACE_DAILY_AI_BUDGET``. At or over it, ``BudgetExceeded`` is raised: a run refused at the
start is recorded as ``blocked``; one stopped midway as ``failed``. Calls to a model without a
configured price count as 0 and mark the row ``cost_known=False``. Concurrent runs check the
budget independently, so they can overshoot it by at most the calls already in flight.

Agent Management (14C): when a job runs with a configuration in force (``core/agent_overrides``),
a disabled agent is refused before any call (``AgentDisabled``, recorded as ``blocked``), and the
configured model tier and temperature replace each call's own.

Rows are written through their own sessions (``session_factory``), never the caller's, so the
audit trail survives when the caller's own transaction rolls back.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import agent_overrides
from app.core.config import Settings, get_settings
from app.core.prompts import Prompt, RenderedPrompt
from app.db.session import get_sessionmaker
from app.integrations.llm.base import LLMClient, LLMResponse, Message, Tier
from app.models.agent_execution import AgentExecution, ExecutionStatus
from app.services import realtime

SessionFactory = Callable[[], AsyncSession]
MAX_ERROR_LENGTH = 2000


class AgentDisabled(Exception):
    """The agent is turned off for this workspace (14C)."""

    def __init__(self, name: str) -> None:
        super().__init__(f"The {name} is turned off in Agent Management. Turn it on to run it.")
        self.name = name


class BudgetExceeded(Exception):
    """The workspace has used its daily AI budget."""

    def __init__(self, spent_usd: Decimal, budget_usd: Decimal) -> None:
        super().__init__(
            f"The daily AI budget of ${budget_usd:.2f} is used up "
            f"(${spent_usd:.4f} spent today, UTC). Raise WORKSPACE_DAILY_AI_BUDGET or wait until "
            "tomorrow."
        )
        self.spent_usd = spent_usd
        self.budget_usd = budget_usd


def start_of_utc_day(now: datetime | None = None) -> datetime:
    now = now or datetime.now(UTC)
    return now.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


async def spent_today(
    session: AsyncSession, workspace_id: uuid.UUID, exclude_id: uuid.UUID | None = None
) -> Decimal:
    statement = select(func.coalesce(func.sum(AgentExecution.cost_usd), 0)).where(
        AgentExecution.workspace_id == workspace_id,
        AgentExecution.created_at >= start_of_utc_day(),
    )
    if exclude_id is not None:
        statement = statement.where(AgentExecution.id != exclude_id)
    return Decimal(await session.scalar(statement) or 0)


@dataclass
class ExecutionRun:
    """The handle a ``track_execution`` block works with."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    agent: str
    budget_usd: Decimal
    session_factory: SessionFactory
    llm_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: Decimal = Decimal("0")
    cost_known: bool = True
    provider: str | None = None
    model: str | None = None
    tier: str | None = None
    responses: list[LLMResponse] = field(default_factory=list)
    # From Agent Management (14C); None: each call's own value.
    tier_override: Tier | None = None
    temperature_override: float | None = None

    async def check_budget(self) -> None:
        async with self.session_factory() as session:
            earlier = await spent_today(session, self.workspace_id, exclude_id=self.id)
        spent = earlier + self.cost_usd
        if spent >= self.budget_usd:
            raise BudgetExceeded(spent, self.budget_usd)

    def record(self, response: LLMResponse) -> None:
        self.responses.append(response)
        self.llm_calls += 1
        self.input_tokens += response.usage.input_tokens
        self.output_tokens += response.usage.output_tokens
        if response.cost_usd is None:
            self.cost_known = False
        else:
            self.cost_usd += Decimal(str(response.cost_usd))
        self.provider, self.model, self.tier = response.provider, response.model, response.tier

    def llm(self, client: LLMClient) -> TrackedLLMClient:
        """``client`` with every call counted on this run and budget-checked first."""
        return TrackedLLMClient(client, self)


class TrackedLLMClient:
    """An ``LLMClient`` that records each call on an ``ExecutionRun``."""

    def __init__(self, inner: LLMClient, run: ExecutionRun) -> None:
        self.inner = inner
        self.run = run
        self.name = inner.name

    async def generate(
        self,
        messages: Sequence[Message],
        *,
        tier: Tier = "fast",
        max_tokens: int = 1024,
        temperature: float = 0.2,
        json_mode: bool = False,
    ) -> LLMResponse:
        await self.run.check_budget()
        if self.run.temperature_override is not None:
            temperature = self.run.temperature_override
        response = await self.inner.generate(
            messages,
            tier=self.run.tier_override or tier,
            max_tokens=max_tokens,
            temperature=temperature,
            json_mode=json_mode,
        )
        self.run.record(response)
        return response


def _prompt_fields(prompt: Prompt | RenderedPrompt | None) -> dict[str, object]:
    if prompt is None:
        return {}
    return {
        "prompt_name": prompt.name,
        "prompt_version": prompt.version,
        "prompt_hash": prompt.hash,
    }


def _error_text(exc: BaseException) -> str:
    return (str(exc) or type(exc).__name__)[:MAX_ERROR_LENGTH]


@asynccontextmanager
async def track_execution(
    workspace_id: uuid.UUID,
    agent: str,
    *,
    prompt: Prompt | RenderedPrompt | None = None,
    entity: tuple[str, uuid.UUID] | None = None,
    parent_id: uuid.UUID | None = None,
    settings: Settings | None = None,
    session_factory: SessionFactory | None = None,
) -> AsyncIterator[ExecutionRun]:
    settings = settings or get_settings()
    factory = session_factory or get_sessionmaker()
    budget = Decimal(str(settings.workspace_daily_ai_budget))
    entity_type, entity_id = entity if entity else (None, None)

    async with factory() as session:
        execution = AgentExecution(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            agent=agent,
            entity_type=entity_type,
            entity_id=entity_id,
            parent_id=parent_id,
            started_at=datetime.now(UTC),
            **_prompt_fields(prompt),
        )
        configured = agent_overrides.for_execution(agent)
        if configured is not None and not configured.enabled:
            disabled = AgentDisabled(configured.name)
            execution.status = ExecutionStatus.BLOCKED.value
            execution.error_type = AgentDisabled.__name__
            execution.error = str(disabled)
            execution.finished_at = execution.started_at
            session.add(execution)
            await session.commit()
            raise disabled
        spent = await spent_today(session, workspace_id)
        if spent >= budget:
            execution.status = ExecutionStatus.BLOCKED.value
            execution.error_type = BudgetExceeded.__name__
            execution.error = str(BudgetExceeded(spent, budget))
            execution.finished_at = execution.started_at
            session.add(execution)
            await session.commit()
            raise BudgetExceeded(spent, budget)
        session.add(execution)
        await session.commit()
    await realtime.execution_updated(execution)

    run = ExecutionRun(execution.id, workspace_id, agent, budget, factory)
    if configured is not None:
        run.tier_override = configured.tier  # type: ignore[assignment]
        run.temperature_override = configured.temperature
    started = time.monotonic()
    status, error_type, error = ExecutionStatus.SUCCEEDED, None, None
    try:
        yield run
    except BaseException as exc:
        status, error_type, error = ExecutionStatus.FAILED, type(exc).__name__, _error_text(exc)
        raise
    finally:
        async with factory() as session:
            row = await session.get(AgentExecution, run.id)
            if row is not None:
                row.status = status.value
                row.error_type, row.error = error_type, error
                row.llm_calls = run.llm_calls
                row.input_tokens, row.output_tokens = run.input_tokens, run.output_tokens
                row.cost_usd, row.cost_known = run.cost_usd, run.cost_known
                row.provider, row.model, row.tier = run.provider, run.model, run.tier
                row.latency_ms = int((time.monotonic() - started) * 1000)
                row.finished_at = datetime.now(UTC)
                await session.commit()
                await realtime.execution_updated(row)
