"""Request rate limits (15D).

A fixed one-minute window per caller, counted in Redis so every API process shares it. The
caller is the signed-in user (the token's subject) or, without a token, the client address.

Three buckets, each configurable:

* ``expensive`` (``RATE_LIMIT_EXPENSIVE_PER_MINUTE``, default 30): routes that start AI or
  provider work: research, builder stages, draft generation, discovery, pipeline runs, imports,
  knowledge uploads and searches, test emails;
* ``webhook`` (``RATE_LIMIT_WEBHOOK_PER_MINUTE``, default 1200): provider webhooks, per address;
* ``default`` (``RATE_LIMIT_PER_MINUTE``, default 600): everything else.

Past the limit the answer is ``429 rate_limited`` with ``Retry-After`` and ``X-RateLimit-*``
headers. Health checks are never limited. If Redis is unreachable the request is let through
(availability first) and a warning is logged. ``RATE_LIMIT_ENABLED=false`` turns limits off.
"""

from __future__ import annotations

import logging
import re
import time
from collections import defaultdict
from collections.abc import Awaitable, Callable, MutableMapping
from dataclasses import dataclass
from typing import Any, Protocol

import jwt

from app.core.errors import error_body

logger = logging.getLogger(__name__)

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]

WINDOW = 60
EXEMPT = {"/health", "/version", "/health/db", "/metrics"}
EXPENSIVE = [
    re.compile(p)
    for p in (
        r"^POST /organizations/[^/]+/research$",
        r"^POST /organizations/[^/]+/builder/[^/]+$",
        r"^POST /organizations/[^/]+/pipeline$",
        r"^POST /organizations/[^/]+/builder/opportunities/rescore$",
        r"^POST /campaigns/[^/]+/drafts/generate$",
        r"^POST /discovery/runs$",
        r"^POST /imports/(preview|commit)$",
        r"^POST /knowledge/(documents|search)$",
        r"^POST /knowledge/documents/[^/]+/reindex$",
        r"^POST /settings/(test-email|integrations/[^/]+/test)$",
        r"^POST /pipeline/runs/[^/]+/(resume|retry)$",
        r"^POST /conversations/[^/]+/reply$",
    )
]


class Counter(Protocol):
    async def hit(self, key: str, window: int) -> int: ...


class RedisCounter:
    def __init__(self, url: str) -> None:
        import redis.asyncio as aioredis

        self.client = aioredis.from_url(url, socket_timeout=0.5, socket_connect_timeout=0.5)

    async def hit(self, key: str, window: int) -> int:
        pipe = self.client.pipeline()
        pipe.incr(key)
        pipe.expire(key, window, nx=True)
        count, _ = await pipe.execute()
        return int(count)


class MemoryCounter:
    """One process only; for tests and for running without Redis."""

    def __init__(self) -> None:
        self.counts: dict[str, int] = defaultdict(int)

    async def hit(self, key: str, window: int) -> int:
        self.counts[key] += 1
        return self.counts[key]


@dataclass(frozen=True)
class Limits:
    default: int
    expensive: int
    webhook: int


def bucket_for(method: str, path: str) -> str:
    if path.startswith("/webhooks/") or path.startswith("/u/"):
        return "webhook"
    key = f"{method} {path}"
    if any(p.match(key) for p in EXPENSIVE):
        return "expensive"
    return "default"


def caller_of(scope: Scope, secret: str, algorithm: str) -> str:
    headers = dict(scope.get("headers") or [])
    auth = headers.get(b"authorization", b"").decode("latin-1")
    if auth.lower().startswith("bearer "):
        try:
            claims = jwt.decode(auth[7:], secret, algorithms=[algorithm])
            if claims.get("sub"):
                return f"user:{claims['sub']}"
        except jwt.PyJWTError:
            pass
    client = scope.get("client")
    return f"ip:{client[0] if client else 'unknown'}"


class RateLimit:
    """ASGI middleware."""

    def __init__(
        self,
        app: ASGIApp,
        counter: Counter,
        limits: Limits,
        secret: str,
        algorithm: str = "HS256",
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.app = app
        self.counter = counter
        self.limits = limits
        self.secret = secret
        self.algorithm = algorithm
        self.clock = clock

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in EXEMPT or scope["method"] == "OPTIONS":
            await self.app(scope, receive, send)
            return
        bucket = bucket_for(scope["method"], scope["path"])
        limit = getattr(self.limits, bucket)
        now = self.clock()
        window_start = int(now // WINDOW) * WINDOW
        caller = caller_of(scope, self.secret, self.algorithm)
        key = f"ratelimit:{bucket}:{caller}:{window_start}"
        try:
            count = await self.counter.hit(key, WINDOW)
        except Exception as exc:  # Redis down: let the request through
            logger.warning("rate limit check skipped", extra={"error": type(exc).__name__})
            await self.app(scope, receive, send)
            return
        remaining = max(limit - count, 0)
        reset = int(window_start + WINDOW - now) + 1
        headers = [
            (b"x-ratelimit-limit", str(limit).encode()),
            (b"x-ratelimit-remaining", str(remaining).encode()),
            (b"x-ratelimit-reset", str(reset).encode()),
        ]
        if count > limit:
            await self._refuse(scope, send, headers, reset, bucket)
            return

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                message.setdefault("headers", [])
                message["headers"] = list(message["headers"]) + headers
            await send(message)

        await self.app(scope, receive, with_headers)

    async def _refuse(
        self, scope: Scope, send: Send, headers: list[tuple[bytes, bytes]], reset: int, bucket: str
    ) -> None:
        body = error_body(
            "rate_limited",
            "Too many requests. Slow down and try again shortly."
            if bucket != "expensive"
            else "Too many AI or provider requests. Try again in a minute.",
        )
        await send(
            {
                "type": "http.response.start",
                "status": 429,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"retry-after", str(reset).encode()),
                    *headers,
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})
