"""Realtime events (12D): push what changed to the open dashboard.

Events go through Redis pub/sub on two channels: one per workspace (``rt:ws:<id>``: job,
agent-execution and message events everyone in the workspace may see) and one per user
(``rt:user:<id>``: their notifications). A browser connection subscribes to its own user channel
and the workspace it signed in to, nothing else, so another workspace receives nothing.

Event types: ``notification.created``, ``job.updated``, ``agent_execution.updated``,
``message.received``, ``pipeline.updated`` (13F: a pipeline run moved to another node or
status). A message is ``{"type", "data", "at"}``; data holds ids and a few fields,
never message bodies, and the page refetches what it shows.

``publish`` never raises: realtime is a convenience, and the page polls when it is down.

Sign-in: a browser cannot set headers on a WebSocket, so it first asks the API for a short-lived
ticket (``POST /realtime/ticket``, signed in as usual), then connects to ``/ws?ticket=``. The
ticket is signed with a key derived from the JWT secret but different from it, so a ticket can
never be used as an API token, and it expires after ``REALTIME_TICKET_SECONDS``.
"""

from __future__ import annotations

import json
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

import jwt
import redis.asyncio as aioredis

from app.core.config import Settings, get_settings
from app.core.errors import AppError
from app.core.events import MESSAGE_RECEIVED, dispatcher

logger = logging.getLogger(__name__)

NOTIFICATION_CREATED = "notification.created"
JOB_UPDATED = "job.updated"
AGENT_EXECUTION_UPDATED = "agent_execution.updated"
PIPELINE_UPDATED = "pipeline.updated"
EVENT_TYPES = (
    NOTIFICATION_CREATED,
    JOB_UPDATED,
    AGENT_EXECUTION_UPDATED,
    MESSAGE_RECEIVED,
    PIPELINE_UPDATED,
)
TICKET_PURPOSE = "realtime"


def workspace_channel(workspace_id: uuid.UUID | str) -> str:
    return f"rt:ws:{workspace_id}"


def user_channel(user_id: uuid.UUID | str) -> str:
    return f"rt:user:{user_id}"


class Broker(Protocol):
    async def publish(self, channel: str, message: str) -> None: ...

    def subscribe(self, channels: list[str]) -> Any: ...


class RedisBroker:
    def __init__(self, url: str) -> None:
        self.url = url
        self._client: aioredis.Redis | None = None

    def client(self) -> aioredis.Redis:
        if self._client is None:
            self._client = aioredis.from_url(self.url, decode_responses=True)
        return self._client

    async def publish(self, channel: str, message: str) -> None:
        await self.client().publish(channel, message)

    @asynccontextmanager
    async def subscribe(self, channels: list[str]) -> AsyncIterator[AsyncIterator[str]]:
        client = aioredis.from_url(self.url, decode_responses=True)
        pubsub = client.pubsub()
        await pubsub.subscribe(*channels)

        async def messages() -> AsyncIterator[str]:
            async for item in pubsub.listen():
                if item.get("type") == "message":
                    yield str(item["data"])

        try:
            yield messages()
        finally:
            await pubsub.unsubscribe()
            await pubsub.aclose()
            await client.aclose()


class RecordingBroker:
    """For tests: keeps what was published."""

    def __init__(self) -> None:
        self.published: list[tuple[str, dict[str, Any]]] = []

    async def publish(self, channel: str, message: str) -> None:
        self.published.append((channel, json.loads(message)))

    def subscribe(self, channels: list[str]) -> Any:  # pragma: no cover - not used in tests
        raise NotImplementedError

    def events(self, event_type: str | None = None) -> list[dict[str, Any]]:
        return [m for _, m in self.published if event_type is None or m["type"] == event_type]


_broker: Broker | None = None


def get_broker() -> Broker:
    global _broker
    if _broker is None:
        _broker = RedisBroker(get_settings().redis_url)
    return _broker


def set_broker(broker: Broker | None) -> None:
    """Tests swap in a recording broker; None goes back to Redis."""
    global _broker
    _broker = broker


def envelope(event_type: str, data: dict[str, Any]) -> str:
    return json.dumps(
        {"type": event_type, "data": data, "at": datetime.now(UTC).isoformat()}, default=str
    )


async def publish(
    event_type: str,
    data: dict[str, Any],
    *,
    workspace_id: uuid.UUID | str | None = None,
    user_id: uuid.UUID | str | None = None,
) -> None:
    """Send one event to a workspace or a user. Never raises."""
    channel = user_channel(user_id) if user_id else workspace_channel(workspace_id or "")
    if not user_id and not workspace_id:
        return
    try:
        await get_broker().publish(channel, envelope(event_type, data))
    except Exception as exc:  # realtime is best effort; pages poll when it is down
        logger.warning("realtime publish failed", extra={"type": event_type, "error": str(exc)})


# --- Producers ----------------------------------------------------------------------------------


async def job_updated(job: Any) -> None:
    await publish(
        JOB_UPDATED,
        {
            "id": str(job.id),
            "type": job.type,
            "status": job.status,
            "progress": job.progress,
            "attempts": job.attempts,
        },
        workspace_id=job.workspace_id,
    )


async def execution_updated(execution: Any) -> None:
    await publish(
        AGENT_EXECUTION_UPDATED,
        {
            "id": str(execution.id),
            "agent": execution.agent,
            "status": execution.status,
            "entity_type": execution.entity_type,
            "entity_id": str(execution.entity_id) if execution.entity_id else None,
        },
        workspace_id=execution.workspace_id,
    )


async def pipeline_updated(run: Any) -> None:
    await publish(
        PIPELINE_UPDATED,
        {
            "id": str(run.id),
            "organization_id": str(run.organization_id),
            "status": run.status,
            "current_node": run.current_node,
        },
        workspace_id=run.workspace_id,
    )


async def on_message_received(payload: dict[str, Any]) -> None:
    keys = ("organization_id", "contact_id", "communication_log_id", "session_id", "channel")
    await publish(
        MESSAGE_RECEIVED,
        {k: payload.get(k) for k in keys},
        workspace_id=payload.get("workspace_id"),
    )


def register_realtime_hooks() -> None:
    dispatcher.subscribe(MESSAGE_RECEIVED, on_message_received)


# --- Tickets ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Ticket:
    user_id: uuid.UUID
    workspace_id: uuid.UUID


def _key(settings: Settings) -> str:
    return f"{settings.jwt_secret}:{TICKET_PURPOSE}"


def make_ticket(user_id: uuid.UUID, workspace_id: uuid.UUID, settings: Settings) -> str:
    now = datetime.now(UTC)
    payload = {
        "sub": str(user_id),
        "ws": str(workspace_id),
        "purpose": TICKET_PURPOSE,
        "iat": now,
        "exp": now + timedelta(seconds=settings.realtime_ticket_seconds),
    }
    return jwt.encode(payload, _key(settings), algorithm=settings.jwt_algorithm)


def read_ticket(token: str, settings: Settings) -> Ticket:
    try:
        payload = jwt.decode(
            token,
            _key(settings),
            algorithms=[settings.jwt_algorithm],
            options={"require": ["exp", "sub", "ws", "purpose"]},
        )
        if payload["purpose"] != TICKET_PURPOSE:
            raise ValueError("wrong purpose")
        return Ticket(uuid.UUID(payload["sub"]), uuid.UUID(payload["ws"]))
    except (jwt.InvalidTokenError, ValueError, KeyError) as exc:
        raise AppError("invalid_ticket", "Invalid or expired realtime ticket.", 401) from exc


def socket_url(settings: Settings) -> str:
    base = settings.public_base_url.rstrip("/")
    if base.startswith("https://"):
        return "wss://" + base[len("https://") :] + "/ws"
    return "ws://" + base.removeprefix("http://") + "/ws"
