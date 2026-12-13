"""Registry of background job handlers.

Add a handler with:

    @job("my_job_type")
    async def my_job(ctx: JobContext, payload: dict) -> dict | None: ...

and import its module in _load_builtin_handlers() below.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.job import Job


@dataclass
class JobContext:
    job: Job
    session: AsyncSession

    async def set_progress(self, percent: int) -> None:
        self.job.progress = max(0, min(100, percent))
        await self.session.commit()


JobHandler = Callable[[JobContext, dict[str, Any]], Awaitable[dict[str, Any] | None]]

_HANDLERS: dict[str, JobHandler] = {}
_loaded = False


def job(name: str) -> Callable[[JobHandler], JobHandler]:
    def decorator(fn: JobHandler) -> JobHandler:
        if name in _HANDLERS:
            raise ValueError(f"job type '{name}' is already registered")
        _HANDLERS[name] = fn
        return fn

    return decorator


def _load_builtin_handlers() -> None:
    global _loaded
    if not _loaded:
        import app.jobs.builder_stage  # noqa: F401
        import app.jobs.deliver_notifications  # noqa: F401
        import app.jobs.discovery  # noqa: F401
        import app.jobs.import_organizations  # noqa: F401
        import app.jobs.ingest_call  # noqa: F401
        import app.jobs.ingest_document  # noqa: F401
        import app.jobs.ingest_email  # noqa: F401
        import app.jobs.outreach_drafts  # noqa: F401
        import app.jobs.pipeline_run  # noqa: F401
        import app.jobs.place_call  # noqa: F401
        import app.jobs.process_inbound  # noqa: F401
        import app.jobs.research_organization  # noqa: F401
        import app.jobs.samples  # noqa: F401
        import app.jobs.send_email  # noqa: F401
        import app.jobs.send_whatsapp  # noqa: F401
        import app.jobs.sync_whatsapp_templates  # noqa: F401

        _loaded = True


def get_handler(name: str) -> JobHandler | None:
    _load_builtin_handlers()
    return _HANDLERS.get(name)


def registered_job_types() -> list[str]:
    _load_builtin_handlers()
    return sorted(_HANDLERS)
