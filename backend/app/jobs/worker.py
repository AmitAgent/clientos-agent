"""ARQ worker settings. Start the worker with:  make worker"""

import uuid
from typing import Any

from arq import Retry, cron
from arq.connections import RedisSettings

from app.core.config import get_settings
from app.db.session import get_engine, get_sessionmaker
from app.jobs.runner import process_job
from app.services import alerts, audit, privacy, voice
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


async def purge_audit_log(ctx: dict[str, Any]) -> int:
    """Remove audit entries past AUDIT_RETENTION_DAYS (15B)."""
    async with get_sessionmaker()() as session:
        removed = await audit.purge_expired(session, get_settings().audit_retention_days)
        await session.commit()
    return removed


async def purge_declined_personal_data(ctx: dict[str, Any]) -> int:
    """Erase contacts of organizations declined past DECLINED_RETENTION_DAYS (15C)."""
    async with get_sessionmaker()() as session:
        report = await privacy.purge_declined(session, get_settings().declined_retention_days)
        await session.commit()
    return len(report)


async def purge_call_recordings(ctx: dict[str, Any]) -> int:
    """Forget call recordings past VOICE_RECORDING_RETENTION_DAYS (16E)."""
    async with get_sessionmaker()() as session:
        return await voice.purge_recordings(session)


async def billing_and_renewal_reminders(ctx: dict[str, Any]) -> int:
    """Overdue invoices (18E) and renewals due within two weeks (18F), once each."""
    from app.services import projects

    async with get_sessionmaker()() as session:
        overdue = await projects.remind_overdue(session)
    async with get_sessionmaker()() as session:
        renewals = await projects.remind_renewals(session)
    return overdue + renewals


async def sync_cost_ledger(ctx: dict[str, Any]) -> int:
    """Bring every workspace's cost ledger up to date (19B)."""
    from sqlalchemy import select

    from app.models.workspace import Workspace
    from app.services import costs

    settings = get_settings()
    added = 0
    async with get_sessionmaker()() as session:
        for workspace_id in list(await session.scalars(select(Workspace.id))):
            added += await costs.sync(session, workspace_id, settings)
            await session.commit()
    return added


async def check_alerts(ctx: dict[str, Any]) -> int:
    """Bounce spikes, AI budget burn and job failures (15E)."""
    settings = get_settings()
    async with get_sessionmaker()() as session:
        sent = await alerts.check(session, settings, alerts.RedisDeduper(settings.redis_url))
    return len(sent)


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
    cron_jobs = [
        cron(deliver_due_notifications, minute=set(range(0, 60, 5)), run_at_startup=True),
        cron(purge_audit_log, hour={2}, minute={15}),
        cron(purge_declined_personal_data, hour={2}, minute={45}),
        cron(check_alerts, minute={0, 15, 30, 45}),
        cron(purge_call_recordings, hour={3}, minute={5}),
        cron(billing_and_renewal_reminders, hour={3}, minute={30}),  # 09:00 in India
        cron(sync_cost_ledger, hour={3}, minute={45}),
    ]
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url)
    on_startup = on_startup
    on_shutdown = on_shutdown
    max_tries = 10  # the per-job limit in the jobs table is what actually decides
    job_timeout = 600
