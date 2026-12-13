"""System health numbers (15E) for ``GET /metrics``, alerts and the system monitoring view.

Counts are taken from the database (jobs, executions, messages, interventions), Redis (the ARQ
queue) and the process (requests, circuit breakers). Everything is cheap: indexed counts over
the last day.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core import observability
from app.core.circuit import State, all_breakers
from app.core.config import Settings
from app.models.agent_execution import AgentExecution
from app.models.communication import CommunicationLog, MessageStatus
from app.models.intervention import HumanIntervention, InterventionStatus
from app.models.job import Job, JobStatus
from app.services.agent_tracking import start_of_utc_day


@dataclass
class WorkspaceNumbers:
    workspace_id: uuid.UUID
    ai_cost_today_usd: float = 0.0
    emails_sent_24h: int = 0
    emails_bounced_24h: int = 0

    @property
    def bounce_rate_24h(self) -> float:
        return self.emails_bounced_24h / self.emails_sent_24h if self.emails_sent_24h else 0.0


@dataclass
class Snapshot:
    at: datetime
    jobs_queued: int = 0
    jobs_running: int = 0
    job_failures_1h: int = 0
    job_failures_24h: int = 0
    oldest_queued_seconds: float = 0.0
    arq_queue_depth: int | None = None
    ai_cost_today_usd: float = 0.0
    ai_calls_today: int = 0
    ai_failures_today: int = 0
    emails_sent_24h: int = 0
    emails_bounced_24h: int = 0
    open_interventions: int = 0
    breakers: list[dict[str, Any]] = field(default_factory=list)
    requests: dict[str, int] = field(default_factory=dict)
    workspaces: list[WorkspaceNumbers] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "at": self.at.isoformat(),
            "jobs": {
                "queued": self.jobs_queued,
                "running": self.jobs_running,
                "failures_1h": self.job_failures_1h,
                "failures_24h": self.job_failures_24h,
                "oldest_queued_seconds": round(self.oldest_queued_seconds),
                "arq_queue_depth": self.arq_queue_depth,
            },
            "ai": {
                "cost_today_usd": round(self.ai_cost_today_usd, 4),
                "calls_today": self.ai_calls_today,
                "failures_today": self.ai_failures_today,
            },
            "email": {
                "sent_24h": self.emails_sent_24h,
                "bounced_24h": self.emails_bounced_24h,
                "bounce_rate_24h": round(
                    self.emails_bounced_24h / self.emails_sent_24h if self.emails_sent_24h else 0,
                    4,
                ),
            },
            "open_interventions": self.open_interventions,
            "breakers": self.breakers,
            "requests": self.requests,
        }


async def _arq_depth(settings: Settings) -> int | None:
    try:
        import redis.asyncio as aioredis

        client = aioredis.from_url(
            settings.redis_url, socket_timeout=0.5, socket_connect_timeout=0.5
        )
        try:
            return int(await client.zcard("arq:queue"))
        finally:
            await client.aclose()
    except Exception:
        return None


async def collect(
    session: AsyncSession,
    settings: Settings,
    *,
    workspace_id: uuid.UUID | None = None,
    now: datetime | None = None,
    include_redis: bool = True,
) -> Snapshot:
    """Numbers for the whole system, or one workspace when ``workspace_id`` is given."""
    now = now or datetime.now(UTC)
    snap = Snapshot(at=now)

    def scoped(model: Any, *conditions: Any) -> list[Any]:
        if workspace_id is not None:
            return [model.workspace_id == workspace_id, *conditions]
        return list(conditions)

    row = (
        await session.execute(
            select(
                func.count().filter(Job.status == JobStatus.QUEUED.value),
                func.count().filter(Job.status == JobStatus.RUNNING.value),
                func.count().filter(
                    Job.status == JobStatus.FAILED.value,
                    Job.finished_at >= now - timedelta(hours=1),
                ),
                func.count().filter(
                    Job.status == JobStatus.FAILED.value, Job.finished_at >= now - timedelta(days=1)
                ),
                func.min(case((Job.status == JobStatus.QUEUED.value, Job.created_at))),
            ).where(*scoped(Job))
        )
    ).one()
    snap.jobs_queued, snap.jobs_running, snap.job_failures_1h, snap.job_failures_24h = (
        int(row[0]),
        int(row[1]),
        int(row[2]),
        int(row[3]),
    )
    snap.oldest_queued_seconds = (now - row[4]).total_seconds() if row[4] else 0.0

    day = start_of_utc_day(now)
    cost_rows = (
        await session.execute(
            select(
                AgentExecution.workspace_id,
                func.coalesce(func.sum(AgentExecution.cost_usd), 0),
                func.count(),
                func.count().filter(AgentExecution.status == "failed"),
            )
            .where(*scoped(AgentExecution, AgentExecution.created_at >= day))
            .group_by(AgentExecution.workspace_id)
        )
    ).all()
    per: dict[uuid.UUID, WorkspaceNumbers] = {}
    for ws, cost, calls, failures in cost_rows:
        per.setdefault(ws, WorkspaceNumbers(ws)).ai_cost_today_usd = float(cost)
        snap.ai_cost_today_usd += float(cost)
        snap.ai_calls_today += int(calls)
        snap.ai_failures_today += int(failures)

    since = now - timedelta(days=1)
    mail_rows = (
        await session.execute(
            select(
                CommunicationLog.workspace_id,
                func.count(),
                func.count().filter(CommunicationLog.status == MessageStatus.BOUNCED.value),
            )
            .where(
                *scoped(
                    CommunicationLog,
                    CommunicationLog.channel == "email",
                    CommunicationLog.direction == "outbound",
                    CommunicationLog.sent_at >= since,
                )
            )
            .group_by(CommunicationLog.workspace_id)
        )
    ).all()
    for ws, sent, bounced in mail_rows:
        numbers = per.setdefault(ws, WorkspaceNumbers(ws))
        numbers.emails_sent_24h, numbers.emails_bounced_24h = int(sent), int(bounced)
        snap.emails_sent_24h += int(sent)
        snap.emails_bounced_24h += int(bounced)
    snap.workspaces = list(per.values())

    snap.open_interventions = int(
        await session.scalar(
            select(func.count())
            .select_from(HumanIntervention)
            .where(
                *scoped(
                    HumanIntervention,
                    HumanIntervention.status.in_(
                        [
                            InterventionStatus.OPEN.value,
                            InterventionStatus.ACKNOWLEDGED.value,
                            InterventionStatus.IN_PROGRESS.value,
                        ]
                    ),
                )
            )
        )
        or 0
    )
    snap.breakers = [b.snapshot() for b in all_breakers()]
    snap.requests = {f"{m} {s}": n for (m, s), n in sorted(observability.REQUESTS.items())}
    if include_redis:
        snap.arq_queue_depth = await _arq_depth(settings)
    return snap


def _line(name: str, value: float | int | None, labels: dict[str, str] | None = None) -> str:
    if value is None:
        return ""
    label = ""
    if labels:
        inner = ",".join(f'{k}="{v}"' for k, v in labels.items())
        label = "{" + inner + "}"
    return f"{name}{label} {value}"


def prometheus(snap: Snapshot) -> str:
    """The snapshot in Prometheus text exposition format."""
    out: list[str] = []

    def metric(name: str, kind: str, help_text: str, samples: list[str]) -> None:
        samples = [s for s in samples if s]
        if not samples:
            return
        out.append(f"# HELP {name} {help_text}")
        out.append(f"# TYPE {name} {kind}")
        out.extend(samples)

    metric(
        "clientos_queue_depth",
        "gauge",
        "Jobs waiting to run (database) and in the ARQ Redis queue.",
        [
            _line("clientos_queue_depth", snap.jobs_queued, {"source": "jobs"}),
            _line("clientos_queue_depth", snap.arq_queue_depth, {"source": "arq"}),
        ],
    )
    metric(
        "clientos_jobs_running",
        "gauge",
        "Jobs running now.",
        [_line("clientos_jobs_running", snap.jobs_running)],
    )
    metric(
        "clientos_oldest_queued_job_seconds",
        "gauge",
        "Age of the oldest queued job.",
        [_line("clientos_oldest_queued_job_seconds", round(snap.oldest_queued_seconds))],
    )
    metric(
        "clientos_job_failures",
        "gauge",
        "Jobs that failed for good, by window.",
        [
            _line("clientos_job_failures", snap.job_failures_1h, {"window": "1h"}),
            _line("clientos_job_failures", snap.job_failures_24h, {"window": "24h"}),
        ],
    )
    metric(
        "clientos_ai_cost_usd_today",
        "gauge",
        "AI spend since 00:00 UTC, by workspace.",
        [
            _line(
                "clientos_ai_cost_usd_today", round(snap.ai_cost_today_usd, 6), {"workspace": "all"}
            )
        ]
        + [
            _line(
                "clientos_ai_cost_usd_today",
                round(w.ai_cost_today_usd, 6),
                {"workspace": str(w.workspace_id)},
            )
            for w in snap.workspaces
        ],
    )
    metric(
        "clientos_ai_calls_today",
        "gauge",
        "Agent executions since 00:00 UTC.",
        [_line("clientos_ai_calls_today", snap.ai_calls_today)],
    )
    metric(
        "clientos_emails_24h",
        "gauge",
        "Outbound emails sent and bounced in the last 24 hours.",
        [
            _line("clientos_emails_24h", snap.emails_sent_24h, {"outcome": "sent"}),
            _line("clientos_emails_24h", snap.emails_bounced_24h, {"outcome": "bounced"}),
        ],
    )
    metric(
        "clientos_open_interventions",
        "gauge",
        "Escalations waiting for a person.",
        [_line("clientos_open_interventions", snap.open_interventions)],
    )
    metric(
        "clientos_circuit_open",
        "gauge",
        "1 when a provider's circuit breaker is open (this process).",
        [
            _line(
                "clientos_circuit_open",
                int(b["state"] != State.CLOSED.value),
                {"breaker": b["name"]},
            )
            for b in snap.breakers
        ],
    )
    metric(
        "clientos_http_requests_total",
        "counter",
        "Requests served by this process, by method and status class.",
        [
            _line(
                "clientos_http_requests_total",
                n,
                {"method": key.split(" ")[0], "status": key.split(" ")[1]},
            )
            for key, n in snap.requests.items()
        ],
    )
    return "\n".join(out) + "\n"
