"""Feed one finished call into the conversation pipeline (16E). Payload ``{"call_id": ...}``;
safe to run twice."""

import uuid
from typing import Any

from app.jobs.process_inbound import conversation_deps
from app.jobs.registry import JobContext, job
from app.jobs.runner import PermanentJobError
from app.services.call_ingest import ingest_call
from app.services.voice import INGEST_CALL_JOB


@job(INGEST_CALL_JOB)
async def ingest_call_job(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        call_id = uuid.UUID(payload["call_id"])
    except (KeyError, ValueError) as exc:
        raise PermanentJobError("The job has no valid call_id.") from exc
    return await ingest_call(ctx.session, ctx.job.workspace_id, call_id, conversation_deps())
