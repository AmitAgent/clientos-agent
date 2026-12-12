"""Send one queued WhatsApp message (10C). Payload: ``{"log_id": ...}``; the log id is the
idempotency key: however often the job runs, it sends that message at most once
(``dispatch.deliver_whatsapp``)."""

import uuid
from typing import Any

from app.core.config import get_settings
from app.jobs.registry import JobContext, job
from app.jobs.runner import PermanentJobError
from app.services import dispatch


@job(dispatch.SEND_WHATSAPP_JOB)
async def send_whatsapp(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        log_id = uuid.UUID(payload["log_id"])
    except (KeyError, ValueError) as exc:
        raise PermanentJobError("The job has no valid log_id.") from exc
    last = ctx.job.attempts >= ctx.job.max_tries
    # A temporary provider failure raises WhatsAppError and the runner retries.
    return await dispatch.deliver_whatsapp(
        ctx.session, ctx.job.workspace_id, log_id, get_settings(), last_attempt=last
    )
