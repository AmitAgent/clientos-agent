"""Start the background worker.  Run:  make worker"""

import asyncio

from arq import run_worker

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.jobs.worker import WorkerSettings


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    # Newer Python versions no longer create an event loop implicitly, and arq expects one.
    asyncio.set_event_loop(asyncio.new_event_loop())
    run_worker(WorkerSettings)  # type: ignore[arg-type]  # arq types want a base class


if __name__ == "__main__":
    main()
