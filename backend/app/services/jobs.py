import logging
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from arq import create_pool
from arq.connections import RedisSettings
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.errors import AppError
from app.jobs.registry import registered_job_types
from app.models.job import Job, JobStatus

logger = logging.getLogger(__name__)

EnqueueFn = Callable[[uuid.UUID], Awaitable[None]]


async def _enqueue_with_arq(job_id: uuid.UUID) -> None:
    pool = await create_pool(RedisSettings.from_dsn(get_settings().redis_url))
    try:
        await pool.enqueue_job("run_job", str(job_id), _job_id=str(job_id))
    finally:
        await pool.aclose()


async def enqueue_job(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    job_type: str,
    payload: dict[str, Any] | None = None,
    *,
    max_tries: int | None = None,
    enqueue: EnqueueFn | None = None,
) -> Job:
    """Record a job and hand it to the queue. `enqueue` is injectable for tests."""
    if job_type not in registered_job_types():
        raise AppError("unknown_job_type", f"Unknown job type '{job_type}'.", 400)
    job = Job(
        workspace_id=workspace_id,
        type=job_type,
        payload=payload or {},
        max_tries=max_tries or get_settings().job_max_tries,
    )
    session.add(job)
    await session.commit()
    await session.refresh(job)
    try:
        await (enqueue or _enqueue_with_arq)(job.id)
    except Exception as exc:
        logger.exception("could not queue job %s", job.id)
        job.status = JobStatus.FAILED.value
        job.error = "Could not reach the job queue."
        job.finished_at = datetime.now(UTC)
        await session.commit()
        raise AppError("queue_unavailable", "The job queue is not reachable.", 503) from exc
    return job
