"""Dial one queued call (16B). Payload ``{"call_id": ...}``; the call id is the idempotency key:
however often the job runs, the call is placed at most once (``dispatch.place_call``)."""

import uuid
from typing import Any

from app.core.config import get_settings
from app.jobs.registry import JobContext, job
from app.jobs.runner import PermanentJobError
from app.services import dispatch
from app.services.voice import PLACE_CALL_JOB


@job(PLACE_CALL_JOB)
async def place_call(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        call_id = uuid.UUID(payload["call_id"])
    except (KeyError, ValueError) as exc:
        raise PermanentJobError("The job has no valid call_id.") from exc
    last = ctx.job.attempts >= ctx.job.max_tries
    return await dispatch.place_call(
        ctx.session, ctx.job.workspace_id, call_id, get_settings(), last_attempt=last
    )
