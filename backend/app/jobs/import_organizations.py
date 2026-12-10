"""Background handler for CSV imports (2E)."""

from typing import Any

from app.core.config import get_settings
from app.jobs.registry import JobContext, job
from app.services.csv_import import run_import
from app.services.duplicates import DuplicateConfig


@job("import_organizations")
async def import_organizations(ctx: JobContext, payload: dict[str, Any]) -> dict[str, Any]:
    rows = [(int(item["row"]), dict(item["data"])) for item in payload["rows"]]
    return await run_import(
        ctx.session,
        ctx.job.workspace_id,
        rows,
        str(payload["phone_region"]),
        ctx.set_progress,
        DuplicateConfig.from_settings(get_settings()),
    )
