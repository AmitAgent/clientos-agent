"""Observability (15E): error tracking, request metrics and the access log.

**Error tracking.** With ``SENTRY_DSN`` set (Sentry's free tier is enough), unhandled API errors
and jobs that fail for good are sent to Sentry with the request id, environment and release
(``GIT_SHA``). Events are scrubbed before they leave: no request bodies, cookies or auth
headers, and email addresses and phone numbers in messages are masked (the same redaction as the
logs). Without a DSN nothing is sent.

**Access log.** One structured line per request: method, route template, status, duration and
request id (written by ``RequestId``).

**Request counters.** In-process counts by route and status class for ``GET /metrics``.
"""

from __future__ import annotations

import logging
import threading
from collections import Counter
from typing import Any

import sentry_sdk

from app.core.logging import redact

logger = logging.getLogger("app.access")

_lock = threading.Lock()
REQUESTS: Counter[tuple[str, str]] = Counter()  # (method, status class) -> count
DURATIONS_MS: Counter[str] = Counter()  # "sum" and "count"
_enabled = False


def _scrub(event: dict[str, Any], hint: dict[str, Any]) -> dict[str, Any] | None:
    request = event.get("request") or {}
    request.pop("data", None)
    request.pop("cookies", None)
    headers = request.get("headers") or {}
    for name in list(headers):
        if name.lower() in {"authorization", "cookie", "x-workspace-id"}:
            headers[name] = "[redacted]"
    if "query_string" in request:
        request["query_string"] = "[redacted]"
    if isinstance(event.get("message"), str):
        event["message"] = redact(event["message"])
    logentry = event.get("logentry") or {}
    if isinstance(logentry.get("message"), str):
        logentry["message"] = redact(logentry["message"])
    for exc in (event.get("exception") or {}).get("values", []):
        if isinstance(exc.get("value"), str):
            exc["value"] = redact(exc["value"])
        # Local variables can hold message bodies; never send them.
        for frame in (exc.get("stacktrace") or {}).get("frames", []):
            frame.pop("vars", None)
    event.pop("user", None)
    return event


def init_error_tracking(
    dsn: str, environment: str, release: str, transport: Any | None = None
) -> bool:
    """Start Sentry. Returns whether error tracking is on."""
    global _enabled
    if not dsn:
        _enabled = False
        return False
    sentry_sdk.init(
        dsn=dsn,
        environment=environment,
        release=release,
        auto_session_tracking=False,
        traces_sample_rate=0.0,
        before_send=_scrub,  # type: ignore[arg-type]
        transport=transport,
        default_integrations=False,  # errors are captured explicitly, see capture_error
    )
    _enabled = True
    return True


def capture_error(exc: BaseException, **tags: str | None) -> None:
    """Send one exception to the error tracker, with tags such as the request id."""
    if not _enabled:
        return
    with sentry_sdk.new_scope() as scope:
        for key, value in tags.items():
            if value is not None:
                scope.set_tag(key, value)
        sentry_sdk.capture_exception(exc)


def record_request(method: str, route: str, status: int, duration_ms: float) -> None:
    with _lock:
        REQUESTS[(method, f"{status // 100}xx")] += 1
        DURATIONS_MS["sum"] += int(duration_ms)
        DURATIONS_MS["count"] += 1
    level = logging.WARNING if status >= 500 else logging.INFO
    logger.log(
        level,
        "request",
        extra={
            "method": method,
            "route": route,
            "status": status,
            "duration_ms": round(duration_ms, 1),
        },
    )
