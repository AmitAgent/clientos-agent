"""Request hardening (14F): failed-login limits and a request body size cap.

**Login attempts.** ``LoginLimiter`` counts failed logins per email and per client address over a
sliding window (``LOGIN_MAX_ATTEMPTS`` failures in ``LOGIN_WINDOW_SECONDS`` per email, five
times that per address). Past the limit,
``/auth/login`` answers 429 with ``Retry-After`` before checking the password; a successful login
clears the email's failures. Counts live in memory: one API process in the MVP. With several
processes, each counts on its own (the limit is per process), which still bounds guessing.

**Body size.** ``BodySizeLimit`` refuses a request whose declared ``Content-Length`` is above
``MAX_REQUEST_BYTES`` with 413, and stops reading a streamed body once it passes the cap. Uploads
keep their own, lower limits (knowledge uploads, CSV imports).
"""

from __future__ import annotations

import json
import time
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable, MutableMapping
from typing import Any

from app.core.errors import AppError

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


class LoginLimiter:
    # A client address may fail this many times more than one email: offices share an address.
    ADDRESS_FACTOR = 5

    def __init__(
        self,
        max_attempts: int,
        window_seconds: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.max_attempts = max_attempts
        self.window = window_seconds
        self.clock = clock
        self.failures: dict[str, deque[float]] = defaultdict(deque)

    def _recent(self, key: str) -> deque[float]:
        found = self.failures[key]
        cutoff = self.clock() - self.window
        while found and found[0] <= cutoff:
            found.popleft()
        return found

    def check(self, *keys: str) -> None:
        """Raise 429 if any key is past the limit."""
        for key in keys:
            found = self._recent(key)
            limit = self.max_attempts * (self.ADDRESS_FACTOR if key.startswith("ip:") else 1)
            if len(found) >= limit:
                wait = int(found[0] + self.window - self.clock()) + 1
                raise AppError(
                    "too_many_attempts",
                    "Too many failed sign-in attempts. Try again later.",
                    429,
                    headers={"Retry-After": str(max(wait, 1))},
                )

    def failed(self, *keys: str) -> None:
        now = self.clock()
        for key in keys:
            self._recent(key).append(now)

    def succeeded(self, key: str) -> None:
        self.failures.pop(key, None)


class BodySizeLimit:
    """ASGI middleware: 413 for bodies larger than ``max_bytes``."""

    def __init__(self, app: ASGIApp, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers") or [])
        declared = headers.get(b"content-length")
        if declared is not None and declared.isdigit() and int(declared) > self.max_bytes:
            await self._refuse(send)
            return
        seen = 0
        refused = False

        async def limited() -> Message:
            nonlocal seen, refused
            if refused:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                seen += len(message.get("body", b""))
                if seen > self.max_bytes:
                    refused = True
                    await self._refuse(send)
                    return {"type": "http.disconnect"}
            return message

        async def guarded_send(message: Message) -> None:
            if not refused:  # once refused, the app's own answer is dropped
                await send(message)

        try:
            await self.app(scope, limited, guarded_send)
        except Exception:
            if not refused:
                raise

    async def _refuse(self, send: Send) -> None:
        body = json.dumps(
            {"error": {"code": "body_too_large", "message": "The request body is too large."}}
        ).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
