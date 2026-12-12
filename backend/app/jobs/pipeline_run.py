"""Background handler that runs a pipeline run's graph until it stops (13E). Queued with
``max_tries=1``; ``services.pipeline`` decides when to run it again (resume, retry)."""

import uuid
from typing import Any

from app.core.config import get_settings
from app.graphs.runtime import default_deps
from app.jobs.registry import JobContext, job
from app.jobs.runner import PermanentJobError
from app.services.pipeline import PIPELINE_JOB, execute_run


@job(PIPELINE_JOB)
async def pipeline_run(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    try:
        run_id = uuid.UUID(payload["run_id"])
    except (KeyError, ValueError) as exc:
        raise PermanentJobError("The job has no valid run_id.") from exc
    return await execute_run(
        ctx.session, ctx.job.workspace_id, run_id, payload, default_deps(get_settings())
    )
