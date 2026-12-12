"""ARQ worker settings. Start the worker with:  make worker"""

import uuid
from typing import Any

from arq import Retry, cron
from arq.connections import RedisSettings

from app.core.config import get_settings
from app.db.session import get_engine, get_sessionmaker
from app.jobs.runner import process_job
from app.services.identity_resolution import register_conversation_hooks
from app.services.leads import register_lead_hooks
from app.services.notify import deliver
from app.services.realtime import register_realtime_hooks


async def run_job(ctx: dict[str, Any], job_id: str) -> str:
    attempt = int(ctx.get("job_try", 1))
    async with get_sessionmaker()() as session:
        outcome = await process_job(session, uuid.UUID(job_id), attempt)
    if outcome == "retry":
        raise Retry(defer=get_settings().job_retry_delay_seconds * attempt)
    return outcome


async def deliver_due_notifications(ctx: dict[str, Any]) -> dict[str, int]:
    """Deferred owner notifications (quiet hours, demo reminders) whose time has come (12E)."""
    async with get_sessionmaker()() as session:
        return await deliver(session)


async def on_startup(ctx: dict[str, Any]) -> None:
    # Research finishes in the worker; its event moves leads (7B). Inbound email ingested by a
    # job publishes message.received, which queues the conversation pipeline (11A).
    register_lead_hooks()
    register_conversation_hooks()
    register_realtime_hooks()


async def on_shutdown(ctx: dict[str, Any]) -> None:
    await get_engine().dispose()


class WorkerSettings:
    functions = [run_job]
    cron_jobs = [cron(deliver_due_notifications, minute=set(range(0, 60, 5)), run_at_startup=True)]
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    on_startup = on_startup
    on_shutdown = on_shutdown
    max_tries = 10  # the per-job limit in the jobs table is what actually decides
    job_timeout = 600
