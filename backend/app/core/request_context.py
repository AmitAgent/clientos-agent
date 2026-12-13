"""Per-request context: the request id (15D), readable anywhere in the request's task."""

from __future__ import annotations

import re
import uuid
from collections.abc import Awaitable, Callable, MutableMapping
from contextvars import ContextVar
from typing import Any

_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)


def current_request_id() -> str | None:
    return _request_id.get()


def set_request_id(value: str | None) -> object:
    return _request_id.set(value)


def reset_request_id(token: object) -> None:
    _request_id.reset(token)  # type: ignore[arg-type]


# --- Request id middleware (15D) ----------------------------------------------------------------


Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

# An incoming X-Request-ID is kept when it looks like an id (from a proxy or the frontend);
# anything else is replaced, so ids cannot carry text into the logs.
_VALID = re.compile(r"^[A-Za-z0-9._-]{8,64}$")
HEADER = b"x-request-id"


class RequestId:
    """ASGI middleware: one id per request, in the context, the logs and the response header."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in {"http", "websocket"}:
            await self.app(scope, receive, send)
            return
        import time

        started_at = time.perf_counter()
        status = 500
        incoming = dict(scope.get("headers") or []).get(HEADER, b"").decode("latin-1")
        request_id = incoming if _VALID.match(incoming) else uuid.uuid4().hex
        token = set_request_id(request_id)

        async def with_header(message: Message) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [
                    *[(k, v) for k, v in message.get("headers", []) if k.lower() != HEADER],
                    (HEADER, request_id.encode()),
                ]
            await send(message)

        started = False

        async def tracking(message: Message) -> None:
            nonlocal started, status
            if message["type"] == "http.response.start":
                started = True
                status = int(message["status"])
            await with_header(message)

        try:
            await self.app(scope, receive, tracking)
        except Exception as exc:
            # Unhandled errors are answered here, inside the request id's context, so the 500
            # (or 503 for a provider outage) carries the id and the log line names it.
            if scope["type"] != "http" or started:
                raise
            from app.core.errors import unhandled_response

            response = unhandled_response(scope.get("path", ""), exc)
            status = response.status_code
            await response(scope, receive, with_header)
        finally:
            if scope["type"] == "http":
                from app.core.observability import record_request

                route = scope.get("route")
                template = getattr(route, "path", None) or "(unmatched)"
                record_request(
                    scope["method"], template, status, (time.perf_counter() - started_at) * 1000
                )
            reset_request_id(token)
