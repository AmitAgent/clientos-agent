"""Start the background worker.  Run:  make worker"""

import asyncio
import os

from arq import run_worker

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.observability import init_error_tracking
from app.jobs.worker import WorkerSettings


def serve_health(port: int) -> None:
    """Answer 200 on every GET, in a background thread. Cloud Run (15G) needs a listening port
    to keep the always-on worker instance healthy."""
    import threading
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    class Health(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"worker ok")

        def log_message(self, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("0.0.0.0", port), Health)  # noqa: S104
    threading.Thread(target=server.serve_forever, daemon=True).start()


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    init_error_tracking(  # 15E: failed jobs reach the error tracker
        settings.sentry_dsn.get_secret_value(), settings.app_env, settings.git_sha
    )
    if os.environ.get("WORKER_HEALTH_PORT"):
        serve_health(int(os.environ["WORKER_HEALTH_PORT"]))
    # Newer Python versions no longer create an event loop implicitly, and arq expects one.
    asyncio.set_event_loop(asyncio.new_event_loop())
    run_worker(WorkerSettings)  # type: ignore[arg-type]  # arq types want a base class


if __name__ == "__main__":
    main()
