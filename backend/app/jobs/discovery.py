"""Background handler for discovery runs (2J).

Discovery jobs are queued with ``max_tries=1``: a retry would call the provider, and pay for it,
again. Any failure is written to the run so the dashboard shows it, then the job fails for good.
"""

import logging
import uuid
from datetime import UTC, datetime
from typing import Any

from app.core.config import get_settings
from app.integrations.discovery.base import DiscoveryError, get_provider
from app.jobs.registry import JobContext, job
from app.jobs.runner import PermanentJobError
from app.models.discovery_run import DiscoveryRun, DiscoveryRunStatus
from app.services import agent_config
from app.services.agent_tracking import AgentDisabled
from app.services.discovery import execute_run
from app.services.duplicates import DuplicateConfig
from app.services.tenancy import get_scoped

logger = logging.getLogger(__name__)

DISCOVERY_JOB = "discover_organizations"
FINISHED = {DiscoveryRunStatus.SUCCEEDED.value, DiscoveryRunStatus.FAILED.value}


def summary(run: DiscoveryRun) -> dict[str, Any]:
    return {
        "run_id": str(run.id),
        "status": run.status,
        "found": run.results_count,
        "created": run.created_count,
        "duplicates": run.duplicate_count,
        "invalid": run.invalid_count,
        "stop_reason": run.stop_reason,
    }


@job(DISCOVERY_JOB)
async def discover_organizations(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    session = ctx.session
    run = await get_scoped(
        session, DiscoveryRun, uuid.UUID(payload["run_id"]), ctx.job.workspace_id
    )
    if run is None:
        raise PermanentJobError("The discovery run no longer exists.")
    if run.status in FINISHED:
        return summary(run)  # never call a paid provider twice for one run

    settings = get_settings()
    try:
        agent_config.require_enabled("lead_discovery")  # 14C
        provider = get_provider(run.provider, settings)
        await execute_run(
            session,
            run,
            provider,
            settings.default_phone_region,
            DuplicateConfig.from_settings(settings),
            ctx.set_progress,
        )
    except Exception as exc:
        await session.rollback()
        await session.refresh(run)
        if isinstance(exc, DiscoveryError | AgentDisabled):
            message = str(exc)
        else:
            logger.exception("discovery run %s failed", run.id)
            message = f"Unexpected error ({type(exc).__name__}). Details are in the server log."
        run.status = DiscoveryRunStatus.FAILED.value
        run.error = message[:2000]
        run.finished_at = datetime.now(UTC)
        await session.commit()
        raise PermanentJobError(message) from exc
    return summary(run)
