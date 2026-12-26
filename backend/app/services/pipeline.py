"""Pipeline runs (13E): start, observe and control the organization pipeline graph.

A run is a ``pipeline_runs`` row (what people see and control) plus a LangGraph thread
(``pipeline:<run id>``) whose checkpoints hold the graph's state. Every graph invocation happens in
a ``pipeline_run`` job (``max_tries=1``: a retry is a person's decision, never automatic, because
it may pay for the model again).

Statuses: ``queued`` → ``running`` → one of ``waiting`` (at a human gate), ``paused``,
``failed``, ``budget_exceeded``, ``cancelled`` or ``succeeded``.

Controls:

* **resume** (``waiting``): the person's answer at the gate goes to the graph as
  ``Command(resume=answer)``; the gate node checks its condition and asks again if it is not met.
* **pause** (``queued`` or ``running``): a running graph stops before its next node; a queued one
  does not start. **retry** continues it.
* **cancel** (anything not finished): a running graph stops before its next node; otherwise the
  run is cancelled at once. A cancelled run cannot be continued.
* **retry** (``failed``, ``budget_exceeded``, ``paused``, or ``running`` with no live job left
  after a worker crash): invokes the thread again with no input, so the node that failed or was
  about to run runs again and the nodes before it are not repeated.

Before every node the observer checks, in order: a cancel, a pause, and the workspace's daily AI
budget (3D); any of them stops the run with a clear status. Restarts are idempotent: a job that
runs again continues from the last checkpoint, and nodes skip work their run already finished.

At most ``PIPELINE_MAX_CONCURRENT_RUNS`` runs per workspace are queued or running; one
organization has at most one unfinished run. Each run keeps its history (one entry per node
event), its latest state (ids only) and its cost: the LLM spend recorded for the organization
since the run was created (agent executions, 3D).
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from langgraph.types import Command
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError
from app.graphs.pipeline import build_pipeline_graph
from app.graphs.runtime import (
    GraphContext,
    GraphDeps,
    RunStopped,
    checkpointer,
    config_for,
    short_error,
)
from app.graphs.state import ids_only
from app.models.agent_execution import AgentExecution
from app.models.campaign import Campaign
from app.models.job import Job, JobStatus
from app.models.organization import Organization
from app.models.pipeline_run import (
    ACTIVE_STATUSES,
    FINAL_STATUSES,
    PipelineControl,
    PipelineRun,
    PipelineStatus,
)
from app.models.user import User
from app.services import realtime
from app.services.agent_tracking import BudgetExceeded, spent_today
from app.services.jobs import EnqueueFn, enqueue_job
from app.services.merge import MoveRowsMergeHandler, register_merge_handler
from app.services.products import no_custom_software, product_for
from app.services.tenancy import get_scoped, scoped_select

logger = logging.getLogger(__name__)

PIPELINE_JOB = "pipeline_run"
THREAD_PREFIX = "pipeline:"
MAX_HISTORY = 200
S = PipelineStatus
UNFINISHED = (S.QUEUED, S.RUNNING, S.WAITING, S.PAUSED, S.FAILED, S.BUDGET_EXCEEDED)
STOPPED_STATUS = {
    "cancel": S.CANCELLED.value,
    "pause": S.PAUSED.value,
    "budget": S.BUDGET_EXCEEDED.value,
}


def now() -> datetime:
    return datetime.now(UTC)


# --- Starting and controlling --------------------------------------------------------------------


async def active_count(session: AsyncSession, workspace_id: uuid.UUID) -> int:
    return int(
        await session.scalar(
            select(func.count())
            .select_from(PipelineRun)
            .where(
                PipelineRun.workspace_id == workspace_id, PipelineRun.status.in_(ACTIVE_STATUSES)
            )
        )
        or 0
    )


async def require_capacity(
    session: AsyncSession, workspace_id: uuid.UUID, settings: Settings
) -> None:
    limit = settings.pipeline_max_concurrent_runs
    if await active_count(session, workspace_id) >= limit:
        raise AppError(
            "too_many_runs",
            f"{limit} pipeline run(s) are already queued or running. Wait for one to stop at a "
            "gate or finish.",
            409,
        )


async def unfinished_for(
    session: AsyncSession, workspace_id: uuid.UUID, organization_id: uuid.UUID
) -> PipelineRun | None:
    return await session.scalar(
        scoped_select(PipelineRun, workspace_id)
        .where(
            PipelineRun.organization_id == organization_id,
            PipelineRun.status.in_([s.value for s in UNFINISHED]),
        )
        .order_by(PipelineRun.created_at.desc())
        .limit(1)
    )


async def _queue(
    session: AsyncSession,
    run: PipelineRun,
    payload: dict[str, Any],
    enqueue: EnqueueFn | None,
) -> PipelineRun:
    run.status = S.QUEUED.value
    run.control = None
    run.error = None
    await session.commit()
    job = await enqueue_job(
        session,
        run.workspace_id,
        PIPELINE_JOB,
        {"run_id": str(run.id), **payload},
        max_tries=1,
        enqueue=enqueue,
    )
    run.job_id = job.id
    await session.commit()
    await session.refresh(run)
    await realtime.pipeline_updated(run)
    return run


async def start_run(
    session: AsyncSession,
    org: Organization,
    user: User,
    settings: Settings,
    *,
    campaign_id: uuid.UUID | None = None,
    language: str = "en",
    enqueue: EnqueueFn | None = None,
) -> PipelineRun:
    if org.merged_into_id is not None:
        raise AppError("organization_merged", "This organization was merged; use the other.", 409)
    if org.archived_at is not None:
        raise AppError("organization_archived", "This organization is archived.", 409)
    existing = await unfinished_for(session, org.workspace_id, org.id)
    if existing is not None:
        raise AppError(
            "pipeline_exists",
            f"This organization already has a {existing.status} pipeline run; continue or "
            "cancel it first.",
            409,
        )
    product_key: str | None = None
    if campaign_id is not None:
        campaign = await get_scoped(session, Campaign, campaign_id, org.workspace_id)
        if campaign is None:
            raise AppError("campaign_not_found", "Campaign not found.", 404)
        product_key = campaign.product_key
    if product_key is None:
        product = await product_for(session, org)
        if product is not None:
            raise AppError("product_prospect", no_custom_software(product), 409)
    await require_capacity(session, org.workspace_id, settings)
    run_id = uuid.uuid4()
    run = PipelineRun(
        id=run_id,
        workspace_id=org.workspace_id,
        organization_id=org.id,
        thread_id=f"{THREAD_PREFIX}{run_id}",
        options={
            "campaign_id": str(campaign_id) if campaign_id else None,
            "product_key": product_key,
            "language": language,
        },
        created_by_id=user.id,
        history=[],
        state={},
    )
    session.add(run)
    await session.flush()
    return await _queue(session, run, {}, enqueue)


async def get_run(session: AsyncSession, workspace_id: uuid.UUID, run_id: uuid.UUID) -> PipelineRun:
    run = await get_scoped(session, PipelineRun, run_id, workspace_id)
    if run is None:
        raise AppError("pipeline_run_not_found", "Pipeline run not found.", 404)
    return run


def _require(run: PipelineRun, allowed: set[str], action: str) -> None:
    if run.status not in allowed:
        raise AppError("invalid_state", f"A {run.status} run cannot be {action}.", 409)


async def resume(
    session: AsyncSession,
    run: PipelineRun,
    answer: dict[str, Any],
    settings: Settings,
    *,
    enqueue: EnqueueFn | None = None,
) -> PipelineRun:
    """Answer the gate the run waits at and continue it."""
    _require(run, {S.WAITING.value}, "continued at a gate")
    await require_capacity(session, run.workspace_id, settings)
    _event(run, run.current_node or "gate", "answered", detail=_answer_text(answer))
    return await _queue(session, run, {"resume": answer}, enqueue)


async def _stale(session: AsyncSession, run: PipelineRun) -> bool:
    """A run marked running whose job is gone (the worker died with it)."""
    if run.status != S.RUNNING.value:
        return False
    job = await session.get(Job, run.job_id) if run.job_id else None
    return job is None or job.status in (JobStatus.SUCCEEDED.value, JobStatus.FAILED.value)


async def retry(
    session: AsyncSession,
    run: PipelineRun,
    settings: Settings,
    *,
    enqueue: EnqueueFn | None = None,
) -> PipelineRun:
    """Run the failed (or next) node again."""
    allowed = {S.FAILED.value, S.BUDGET_EXCEEDED.value, S.PAUSED.value}
    if not await _stale(session, run):
        _require(run, allowed, "retried")
    if run.status == S.PAUSED.value and run.gate:
        # Paused while waiting at a gate: it waits again; nothing to run.
        run.status = S.WAITING.value
        await session.commit()
        await realtime.pipeline_updated(run)
        return run
    await require_capacity(session, run.workspace_id, settings)
    _event(run, run.current_node or "run", "retry")
    return await _queue(session, run, {}, enqueue)


async def pause(session: AsyncSession, run: PipelineRun) -> PipelineRun:
    if run.status == S.RUNNING.value:
        run.control = PipelineControl.PAUSE.value
    elif run.status in (S.QUEUED.value, S.WAITING.value):
        run.status = S.PAUSED.value
        _event(run, run.current_node or "run", "paused")
    else:
        _require(run, {S.RUNNING.value, S.QUEUED.value, S.WAITING.value}, "paused")
    await session.commit()
    await realtime.pipeline_updated(run)
    return run


async def cancel(session: AsyncSession, run: PipelineRun) -> PipelineRun:
    if run.status in FINAL_STATUSES:
        raise AppError("invalid_state", f"A {run.status} run cannot be cancelled.", 409)
    if run.status == S.RUNNING.value and not await _stale(session, run):
        run.control = PipelineControl.CANCEL.value
    else:
        run.status = S.CANCELLED.value
        run.control = None
        run.finished_at = now()
        _event(run, run.current_node or "run", "cancelled")
    await session.commit()
    await realtime.pipeline_updated(run)
    return run


# --- History, cost and redaction -----------------------------------------------------------------


def _event(
    run: PipelineRun, node: str, status: str, *, ms: int | None = None, detail: str | None = None
) -> None:
    entry: dict[str, Any] = {"node": node, "status": status, "at": now().isoformat()}
    if ms is not None:
        entry["ms"] = ms
    if detail:
        entry["detail"] = redact(detail)[:500]
    run.history = [*(run.history or []), entry][-MAX_HISTORY:]


def _answer_text(answer: dict[str, Any]) -> str:
    parts = [f"{k}={v}" for k, v in answer.items() if isinstance(v, str | bool | int)]
    for key in ("accept", "reject"):
        if answer.get(key):
            parts.append(f"{key} {len(answer[key])}")
    return ", ".join(parts) or "continue"


_EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
_PHONE = re.compile(r"\+?\d[\d\s().-]{7,}\d")


def redact(text: str | None) -> str:
    """Hide email addresses and phone numbers in text shown on the monitor."""
    if not text:
        return ""
    return _PHONE.sub("[phone]", _EMAIL.sub("[email]", text))


async def refresh_cost(session: AsyncSession, run: PipelineRun) -> None:
    row = (
        await session.execute(
            select(
                func.coalesce(func.sum(AgentExecution.cost_usd), 0),
                func.coalesce(func.sum(AgentExecution.llm_calls), 0),
            ).where(
                AgentExecution.workspace_id == run.workspace_id,
                AgentExecution.entity_id == run.organization_id,
                AgentExecution.created_at >= run.created_at,
            )
        )
    ).one()
    run.cost_usd = Decimal(row[0] or 0)
    run.llm_calls = int(row[1] or 0)


async def run_executions(
    session: AsyncSession, run: PipelineRun, limit: int = 100
) -> list[AgentExecution]:
    """The agent executions counted in the run's cost, newest first."""
    rows = await session.scalars(
        scoped_select(AgentExecution, run.workspace_id)
        .where(
            AgentExecution.entity_id == run.organization_id,
            AgentExecution.created_at >= run.created_at,
        )
        .order_by(AgentExecution.created_at.desc())
        .limit(limit)
    )
    return list(rows)


# --- Running the graph ---------------------------------------------------------------------------


class RunObserver:
    """Checks controls and the budget before every node, and records what happened."""

    def __init__(self, run_id: uuid.UUID) -> None:
        self.run_id = run_id
        self.failure: tuple[str, int, str | None] | None = None

    async def _row(self, session: AsyncSession) -> PipelineRun:
        run = await session.get(PipelineRun, self.run_id, populate_existing=True)
        assert run is not None
        return run

    async def before(self, ctx: GraphContext, name: str) -> None:
        session = ctx.session
        run = await self._row(session)
        if run.control == PipelineControl.CANCEL.value:
            raise RunStopped("cancel", "Cancelled by a person.")
        if run.control == PipelineControl.PAUSE.value:
            raise RunStopped("pause", "Paused by a person.")
        budget = Decimal(str(ctx.deps.settings.workspace_daily_ai_budget))
        spent = await spent_today(session, run.workspace_id)
        if spent >= budget:
            raise RunStopped("budget", str(BudgetExceeded(spent, budget)))
        run.current_node = name
        _event(run, name, "started")
        await session.commit()
        await realtime.pipeline_updated(run)

    async def after(
        self, ctx: GraphContext, name: str, status: str, ms: int, detail: str | None
    ) -> None:
        if status == "failed":
            self.failure = (name, ms, detail)  # recorded after the rollback
            return
        session = ctx.session
        run = await self._row(session)
        _event(run, name, status, ms=ms, detail=detail)
        await refresh_cost(session, run)
        await session.commit()
        await realtime.pipeline_updated(run)


def initial_state(run: PipelineRun) -> dict[str, Any]:
    options = run.options or {}
    return {
        "workspace_id": str(run.workspace_id),
        "organization_id": str(run.organization_id),
        "language": options.get("language") or "en",
        "campaign_id": options.get("campaign_id"),
        "product_key": options.get("product_key"),
        "stage_runs": {},
    }


def pending_interrupts(snapshot: Any) -> list[Any]:
    """Interrupts the graph (or one of its subgraphs) waits on."""
    found = list(getattr(snapshot, "interrupts", ()) or ())
    if found:
        return found
    for task in getattr(snapshot, "tasks", ()) or ():
        found.extend(getattr(task, "interrupts", ()) or ())
        if getattr(task, "state", None) is not None and not isinstance(task.state, dict):
            found.extend(pending_interrupts(task.state))
    return found


def merged_values(snapshot: Any) -> dict[str, Any]:
    """The graph's values with those of a subgraph it is inside (waiting at the subgraph's gate,
    the parent has not received the subgraph's updates yet)."""
    values = dict(getattr(snapshot, "values", None) or {})
    for task in getattr(snapshot, "tasks", ()) or ():
        inner = getattr(task, "state", None)
        if inner is not None and not isinstance(inner, dict):
            values.update(merged_values(inner))
    return values


async def execute_run(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    run_id: uuid.UUID,
    payload: dict[str, Any],
    deps: GraphDeps,
) -> dict[str, Any]:
    """Invoke the run's graph until it stops at a gate, stops, fails or ends (the job). Commits."""
    run = await get_scoped(session, PipelineRun, run_id, workspace_id)
    if run is None:
        return {"skipped": "missing"}
    if run.status in FINAL_STATUSES or run.status in (S.PAUSED.value, S.WAITING.value):
        return {"skipped": run.status}
    if run.control == PipelineControl.CANCEL.value:
        run.status, run.finished_at, run.control = S.CANCELLED.value, now(), None
        await session.commit()
        await realtime.pipeline_updated(run)
        return {"status": run.status}
    run.status = S.RUNNING.value
    run.started_at = run.started_at or now()
    run.gate = None
    await session.commit()
    await realtime.pipeline_updated(run)

    observer = RunObserver(run.id)
    ctx = GraphContext(session, deps, workspace_id, user_id=run.created_by_id, observer=observer)
    thread, created = run.thread_id, initial_state(run)
    values: dict[str, Any] = {}
    outcome: tuple[str, str | None, dict[str, Any] | None]
    async with checkpointer(deps.settings) as saver:
        graph = build_pipeline_graph(saver)
        config = config_for(ctx, thread)
        snapshot = await graph.aget_state(config, subgraphs=True)
        if not snapshot.values:
            graph_input: Any = created
        elif "resume" in payload and pending_interrupts(snapshot):
            graph_input = Command(resume=payload["resume"])
        else:
            graph_input = None
        try:
            await graph.ainvoke(graph_input, config)
        except RunStopped as stop:
            outcome = (STOPPED_STATUS[stop.kind], str(stop), None)
        except Exception as exc:
            if not observer.failure:
                logger.exception("pipeline run %s failed", run_id)
            outcome = (S.FAILED.value, short_error(exc), None)
        else:
            snapshot = await graph.aget_state(config, subgraphs=True)
            waiting = pending_interrupts(snapshot)
            if waiting:
                outcome = (S.WAITING.value, None, dict(waiting[0].value or {}))
            else:
                outcome = (S.SUCCEEDED.value, None, None)
        try:
            values = merged_values(await graph.aget_state(config, subgraphs=True))
        except Exception:  # the state is for display; never lose the outcome over it
            values = {}

    await session.rollback()
    run = await session.get(PipelineRun, run_id, populate_existing=True)
    assert run is not None
    status, error, gate = outcome
    if observer.failure and status == S.FAILED.value:
        name, ms, detail = observer.failure
        run.current_node = name
        _event(run, name, "failed", ms=ms, detail=detail)
    elif status in (S.PAUSED.value, S.CANCELLED.value, S.BUDGET_EXCEEDED.value):
        _event(run, run.current_node or "run", status, detail=error)
    elif status == S.WAITING.value and gate is not None:
        run.current_node = str(gate.get("gate") or run.current_node)
        _event(run, run.current_node, "waiting", detail=gate.get("error"))
    run.status = status
    run.error = redact(error) if error else None
    run.gate = gate
    run.control = None
    run.state = ids_only(values) if values else run.state
    if status in FINAL_STATUSES:
        run.finished_at = now()
    await refresh_cost(session, run)
    await session.commit()
    await realtime.pipeline_updated(run)
    logger.info("pipeline run", extra={"run_id": str(run.id), "status": status})
    return {"status": status, "node": run.current_node, "error": run.error}


# A merged organization's runs follow it to the winner (and back on revert), like its other rows.
register_merge_handler(MoveRowsMergeHandler(PipelineRun))
