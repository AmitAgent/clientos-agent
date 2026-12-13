"""Run one job attempt and record the outcome. Each status change is pushed to open pages
(``job.updated``, 12D); that push never fails the job."""

import logging
import uuid
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.observability import capture_error
from app.jobs.registry import JobContext, get_handler
from app.models.job import Job, JobStatus
from app.services import agent_config, realtime

logger = logging.getLogger(__name__)

_FINISHED = {JobStatus.SUCCEEDED.value, JobStatus.FAILED.value}


class PermanentJobError(Exception):
    """A failure that retrying cannot fix."""


async def process_job(session: AsyncSession, job_id: uuid.UUID, attempt: int) -> str:
    """Run one attempt. Returns "succeeded", "retry", "failed" or "missing"."""
    job = await session.get(Job, job_id)
    if job is None:
        logger.warning("job %s not found", job_id)
        return "missing"
    if job.status in _FINISHED:
        return job.status  # already done: running it again must not repeat its work

    overrides = await agent_config.load(session, job.workspace_id)  # 14C, applied below
    job.status = JobStatus.RUNNING.value
    job.attempts = attempt
    job.started_at = job.started_at or datetime.now(UTC)
    await session.commit()
    await realtime.job_updated(job)

    handler = get_handler(job.type)
    try:
        if handler is None:
            raise PermanentJobError(f"No handler registered for job type '{job.type}'.")
        with agent_config.applied(overrides):
            result = await handler(JobContext(job, session), job.payload)
        job.status = JobStatus.SUCCEEDED.value
        job.progress = 100
        job.result = result or {}
        job.error = None
        job.finished_at = datetime.now(UTC)
        await session.commit()
        await realtime.job_updated(job)
        return "succeeded"
    except Exception as exc:
        await session.rollback()
        await session.refresh(job)
        job.error = f"{type(exc).__name__}: {exc}"[:2000]
        if isinstance(exc, PermanentJobError) or attempt >= job.max_tries:
            job.status = JobStatus.FAILED.value
            job.finished_at = datetime.now(UTC)
            outcome = "failed"
            capture_error(exc, job_type=job.type, job_id=str(job.id))  # 15E
        else:
            job.status = JobStatus.QUEUED.value
            outcome = "retry"
        await session.commit()
        await realtime.job_updated(job)
        logger.warning("job %s (%s) attempt %s: %s -> %s", job.id, job.type, attempt, exc, outcome)
        return outcome
