"""Email owner notifications (12E). Payload ``{"ids": [...]}`` sends those now; an empty payload
sends every deferred notification that is due (the worker's five-minute cron runs that too)."""

import uuid
from typing import Any

from app.jobs.registry import JobContext, job
from app.services.notify import DELIVER_NOTIFICATIONS_JOB, deliver


@job(DELIVER_NOTIFICATIONS_JOB)
async def deliver_notifications(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    ids = [uuid.UUID(i) for i in payload.get("ids") or []]
    return await deliver(ctx.session, ids=ids or None)
