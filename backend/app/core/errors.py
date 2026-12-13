"""Stable error envelope (15D): ``{"error": {"code", "message", "request_id"}}``.

Every error the API returns has this shape, whatever raised it. ``code`` is a stable
``snake_case`` identifier clients can branch on; ``message`` is for people; ``request_id`` matches
the ``X-Request-ID`` response header and the server logs.

Codes by status (the common ones; feature modules add specific ones such as
``lint_violations`` or ``stage_blocked``):

====  ======================================================================================
400   ``bad_request``, ``invalid_workspace``
401   ``not_authenticated``, ``invalid_token``, ``invalid_credentials``
403   ``forbidden``, ``permission_denied``, ``no_workspace_access``, ``owner_only``
404   ``not_found`` and ``<thing>_not_found``
405   ``method_not_allowed``
409   ``conflict`` and state conflicts (``invalid_transition``, ``last_owner``...)
413   ``body_too_large``
422   ``validation_error`` and field-specific codes
429   ``rate_limited``, ``too_many_attempts`` (both with ``Retry-After``)
500   ``internal_error`` (details only in the logs, under the request id)
503   ``provider_unavailable`` (a provider is failing or its circuit breaker is open;
      ``Retry-After`` set)
====  ======================================================================================
"""

from __future__ import annotations

import json
import logging
import re

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.core.request_context import current_request_id

logger = logging.getLogger(__name__)

CODE_FORMAT = re.compile(r"^[a-z][a-z0-9_]*$")

_STATUS_CODES = {
    400: "bad_request",
    401: "unauthorized",
    403: "forbidden",
    404: "not_found",
    405: "method_not_allowed",
    409: "conflict",
    413: "body_too_large",
    422: "validation_error",
    429: "rate_limited",
    503: "provider_unavailable",
}


class AppError(Exception):
    """Raise this for expected, user-facing errors."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.headers = headers


def error_payload(code: str, message: str) -> dict[str, dict[str, str | None]]:
    return {"error": {"code": code, "message": message, "request_id": current_request_id()}}


def error_body(code: str, message: str) -> bytes:
    """The envelope as bytes, for ASGI middleware that answers before FastAPI."""
    return json.dumps(error_payload(code, message)).encode()


def error_response(status_code: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status_code, content=error_payload(code, message))


async def _app_error_handler(_: Request, exc: AppError) -> JSONResponse:
    response = error_response(exc.status_code, exc.code, exc.message)
    if exc.headers:
        response.headers.update(exc.headers)
    return response


async def _http_error_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    code = _STATUS_CODES.get(exc.status_code, "http_error")
    return error_response(exc.status_code, code, str(exc.detail))


async def _validation_error_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
    parts = []
    for err in exc.errors():
        location = ".".join(str(p) for p in err["loc"])
        parts.append(f"{location}: {err['msg']}")
    return error_response(422, "validation_error", "Invalid request: " + "; ".join(parts))


def _provider_unavailable(exc: Exception) -> bool:
    """A temporary provider failure (an outage or an open circuit breaker)."""
    from app.integrations.email.base import EmailSendError
    from app.integrations.llm.base import LLMUnavailable
    from app.integrations.whatsapp.base import WhatsAppError

    if isinstance(exc, LLMUnavailable):
        return True
    if isinstance(exc, EmailSendError | WhatsAppError):
        return not exc.permanent
    return False


def unhandled_response(path: str, exc: Exception) -> JSONResponse:
    """503 for a temporary provider failure, otherwise a logged 500 that hides the details."""
    if _provider_unavailable(exc):
        logger.warning("provider unavailable", extra={"path": path, "error": str(exc)})
        response = error_response(
            503,
            "provider_unavailable",
            "An outside service we depend on is not responding. Try again in a minute.",
        )
        response.headers["Retry-After"] = "60"
        return response
    logger.error("unhandled error", extra={"path": path}, exc_info=exc)
    from app.core.observability import capture_error

    capture_error(exc, request_id=current_request_id(), path=path)
    return error_response(500, "internal_error", "Internal server error")


async def _unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
    # Reached only when RequestId (the outermost middleware) is not installed.
    return unhandled_response(request.url.path, exc)


def register_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(StarletteHTTPException, _http_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(RequestValidationError, _validation_error_handler)  # type: ignore[arg-type]
    app.add_exception_handler(Exception, _unhandled_error_handler)
