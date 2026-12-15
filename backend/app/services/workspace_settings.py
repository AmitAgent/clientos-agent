"""Workspace settings (14B): send policy overrides, integration status and tests.

**Policy.** The owner may override these send policy settings per workspace; ``effective()``
returns the environment's settings with the overrides applied, and the send policy (8G) evaluates
every draft with them:

    send_daily_cap, send_quiet_start_hour, send_quiet_end_hour, send_timezone,
    send_max_follow_ups, send_first_touch_window_days

Approval stays required and conversation autonomy stays ``draft_only`` in the MVP; neither can be
loosened here.

**Integrations.** ``integrations()`` reports, per integration, whether it is configured, which
provider is selected and a few non-secret details, plus the last test result. Secret values (API
keys, tokens, passwords, the JWT secret) are never returned, not even partly; only whether they are
set. ``run_test()`` runs a cheap check (a query, a ping, a tiny model call, a provider set-up
without a paid call) and stores the result.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError
from app.integrations.llm.base import Message, get_llm_client
from app.models.communication import ChannelStatus, CommunicationChannel
from app.models.workspace_settings import WorkspaceSettings
from app.services.tenancy import scoped_select

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PolicyField:
    key: str
    label: str
    minimum: int | None = None
    maximum: int | None = None


POLICY_FIELDS: tuple[PolicyField, ...] = (
    PolicyField("send_daily_cap", "Messages per day (whole workspace)", 1, 10000),
    PolicyField("send_quiet_start_hour", "Quiet hours start (local hour)", 0, 23),
    PolicyField("send_quiet_end_hour", "Quiet hours end (local hour)", 0, 23),
    PolicyField("send_timezone", "Time zone for quiet hours and daily caps"),
    PolicyField("send_max_follow_ups", "Follow-ups per contact", 0, 10),
    PolicyField("send_first_touch_window_days", "Days before contacting someone again", 1, 365),
)
POLICY_KEYS = {f.key for f in POLICY_FIELDS}


async def get_row(session: AsyncSession, workspace_id: uuid.UUID) -> WorkspaceSettings:
    row = await session.scalar(scoped_select(WorkspaceSettings, workspace_id))
    if row is None:
        row = WorkspaceSettings(workspace_id=workspace_id, policy={}, integration_tests={})
        session.add(row)
        await session.flush()
    return row


async def overrides(session: AsyncSession, workspace_id: uuid.UUID) -> dict[str, Any]:
    policy = await session.scalar(
        select(WorkspaceSettings.policy).where(WorkspaceSettings.workspace_id == workspace_id)
    )
    return {k: v for k, v in (policy or {}).items() if k in POLICY_KEYS}


async def effective(session: AsyncSession, workspace_id: uuid.UUID, settings: Settings) -> Settings:
    """``settings`` with the workspace's policy overrides applied."""
    found = await overrides(session, workspace_id)
    return settings.model_copy(update=found) if found else settings


def policy_view(settings: Settings, found: dict[str, Any]) -> dict[str, Any]:
    return {
        "fields": [
            {
                "key": f.key,
                "label": f.label,
                "value": found.get(f.key, getattr(settings, f.key)),
                "default": getattr(settings, f.key),
                "overridden": f.key in found,
                "min": f.minimum,
                "max": f.maximum,
            }
            for f in POLICY_FIELDS
        ],
        "require_approval": True,
        "autonomy": settings.conversation_autonomy,
        "autonomy_levels": [
            {
                "value": "draft_only",
                "label": "Draft only: every message waits for you",
                "available": True,
            },
            {
                "value": "approve_first_touch",
                "label": "Send replies on their own",
                "available": False,
            },
        ],
    }


def clean_policy(changes: dict[str, Any]) -> dict[str, Any]:
    """Validate a policy edit; None for a key removes the override."""
    cleaned: dict[str, Any] = {}
    for key, value in changes.items():
        field = next((f for f in POLICY_FIELDS if f.key == key), None)
        if field is None:
            raise AppError("invalid_policy", f"{key} cannot be changed here.", 422)
        if value is None:
            cleaned[key] = None
            continue
        if key == "send_timezone":
            try:
                ZoneInfo(str(value))
            except (ZoneInfoNotFoundError, ValueError) as exc:
                raise AppError("invalid_policy", f"Unknown time zone '{value}'.", 422) from exc
            cleaned[key] = str(value)
            continue
        if isinstance(value, bool) or not isinstance(value, int):
            raise AppError("invalid_policy", f"{field.label} must be a whole number.", 422)
        if (field.minimum is not None and value < field.minimum) or (
            field.maximum is not None and value > field.maximum
        ):
            raise AppError(
                "invalid_policy",
                f"{field.label} must be between {field.minimum} and {field.maximum}.",
                422,
            )
        cleaned[key] = value
    return cleaned


async def update_policy(
    session: AsyncSession, workspace_id: uuid.UUID, changes: dict[str, Any]
) -> dict[str, Any]:
    cleaned = clean_policy(changes)
    row = await get_row(session, workspace_id)
    policy = dict(row.policy or {})
    for key, value in cleaned.items():
        if value is None:
            policy.pop(key, None)
        else:
            policy[key] = value
    row.policy = policy
    await session.flush()
    return policy


# --- Integrations --------------------------------------------------------------------------------


def _set(value: Any) -> bool:
    if value is None:
        return False
    secret = value.get_secret_value() if hasattr(value, "get_secret_value") else value
    return bool(str(secret).strip())


async def _channels(
    session: AsyncSession, workspace_id: uuid.UUID, kind: str
) -> list[dict[str, Any]]:
    rows = await session.scalars(
        scoped_select(CommunicationChannel, workspace_id)
        .where(CommunicationChannel.kind == kind)
        .order_by(CommunicationChannel.created_at)
    )
    return [
        {
            "provider": r.provider,
            "status": r.status,
            "sender_name": r.sender_name,
            "sender_address": r.sender_address,
        }
        for r in rows
    ]


async def integrations(
    session: AsyncSession, workspace_id: uuid.UUID, settings: Settings
) -> list[dict[str, Any]]:
    """Every integration with its status; never a secret's value."""
    email = await _channels(session, workspace_id, "email")
    whatsapp = await _channels(session, workspace_id, "whatsapp")
    llm_ready = settings.llm_provider == "fake" or _set(settings.groq_api_key)
    search_ready = settings.search_provider == "fake" or _set(settings.tavily_api_key)
    discovery_ready = settings.discovery_provider == "fake" or _set(settings.google_places_api_key)
    embeddings_ready = settings.embedding_provider == "fake" or _set(settings.embedding_api_key)
    wa_ready = _set(settings.whatsapp_access_token) and bool(settings.whatsapp_phone_number_id)
    active_email = [c for c in email if c["status"] == ChannelStatus.ACTIVE.value]
    items = [
        {
            "key": "database",
            "name": "Database (Postgres)",
            "configured": True,
            "provider": "postgres",
            "details": {},
        },
        {
            "key": "redis",
            "name": "Job queue and realtime (Redis)",
            "configured": bool(settings.redis_url),
            "provider": "redis",
            "details": {},
        },
        {
            "key": "llm",
            "name": "Language model",
            "configured": llm_ready,
            "provider": settings.llm_provider,
            "details": {
                "fast_model": settings.llm_model_fast,
                "smart_model": settings.llm_model_smart,
                "api_key_set": _set(settings.groq_api_key),
            },
        },
        {
            "key": "search",
            "name": "Web search",
            "configured": search_ready,
            "provider": settings.search_provider,
            "details": {"api_key_set": _set(settings.tavily_api_key)},
        },
        {
            "key": "discovery",
            "name": "Organization discovery",
            "configured": discovery_ready,
            "provider": settings.discovery_provider,
            "details": {"api_key_set": _set(settings.google_places_api_key)},
        },
        {
            "key": "knowledge",
            "name": "Knowledge base (vector store and embeddings)",
            "configured": embeddings_ready,
            "provider": f"{settings.vector_store} + {settings.embedding_provider}",
            "details": {
                "embedding_model": settings.embedding_model,
                "api_key_set": _set(settings.embedding_api_key),
            },
        },
        {
            "key": "email",
            "name": "Email",
            "configured": bool(active_email),
            "provider": ", ".join(sorted({c["provider"] for c in email})) or None,
            "details": {
                "channels": email,
                "notify_provider": settings.notify_email_provider,
                "notify_from": settings.notify_from_address,
                "allowed_recipients_set": bool(settings.allowed_recipients.strip()),
            },
        },
        {
            "key": "whatsapp",
            "name": "WhatsApp",
            "configured": wa_ready,
            "provider": "meta" if wa_ready else None,
            "details": {
                "channels": whatsapp,
                "phone_number_id_set": bool(settings.whatsapp_phone_number_id),
                "access_token_set": _set(settings.whatsapp_access_token),
                "app_secret_set": _set(settings.whatsapp_app_secret),
            },
        },
    ]
    row = await session.scalar(scoped_select(WorkspaceSettings, workspace_id))
    tests = (row.integration_tests if row else None) or {}
    for item in items:
        item["last_test"] = tests.get(item["key"])
        item["testable"] = item["key"] in TESTS
    return items


Check = Callable[[AsyncSession, Settings], Awaitable[str]]


async def _test_database(session: AsyncSession, settings: Settings) -> str:
    await session.execute(text("SELECT 1"))
    return "Postgres answered."


async def _test_redis(session: AsyncSession, settings: Settings) -> str:
    import redis.asyncio as aioredis

    client = aioredis.from_url(settings.redis_url)
    try:
        await client.ping()
    finally:
        await client.aclose()
    return "Redis answered."


async def _test_llm(session: AsyncSession, settings: Settings) -> str:
    client = get_llm_client(settings)
    response = await client.generate(
        [Message(role="user", content="Reply with the single word OK.")],
        tier="fast",
        max_tokens=5,
        temperature=0,
    )
    return f"{response.provider} {response.model} answered."


async def _test_setup(kind: str) -> Check:
    async def check(session: AsyncSession, settings: Settings) -> str:
        if kind == "search":
            from app.integrations.search.base import get_configured_search_provider

            provider = get_configured_search_provider(settings)
            return f"{provider.name} is set up. No search is run, to avoid its cost."
        if kind == "discovery":
            from app.integrations.discovery.base import get_provider

            get_provider(settings.discovery_provider, settings)
            return f"{settings.discovery_provider} is set up. No search is run, to avoid its cost."
        from app.services.knowledge import knowledge_deps

        knowledge_deps(settings)
        return "The vector store and embedding provider are set up."

    return check


TESTS: dict[str, Any] = {
    "database": _test_database,
    "redis": _test_redis,
    "llm": _test_llm,
    "search": "search",
    "discovery": "discovery",
    "knowledge": "knowledge",
}


async def run_test(
    session: AsyncSession, workspace_id: uuid.UUID, key: str, settings: Settings
) -> dict[str, Any]:
    """Run one integration's test and store the result. Never raises for a failed test."""
    found = TESTS.get(key)
    if found is None:
        raise AppError("not_testable", f"There is no test for '{key}'.", 404)
    check: Check = await _test_setup(found) if isinstance(found, str) else found
    started = time.monotonic()
    try:
        message, ok = await check(session, settings), True
    except Exception as exc:  # the result is the point: say what went wrong, safely
        message = f"{type(exc).__name__}: {str(exc)[:300]}"
        ok = False
    return await record_test(session, workspace_id, key, ok, message, started)


async def record_test(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    key: str,
    ok: bool,
    message: str,
    started: float,
) -> dict[str, Any]:
    result = {
        "ok": ok,
        "at": datetime.now(UTC).isoformat(),
        "message": scrub(message),
        "ms": int((time.monotonic() - started) * 1000),
    }
    row = await get_row(session, workspace_id)
    row.integration_tests = {**(row.integration_tests or {}), key: result}
    await session.flush()
    return result


def scrub(message: str, settings: Settings | None = None) -> str:
    """Remove any secret value that might appear in an error message."""
    from app.core.config import get_settings

    settings = settings or get_settings()
    for name in (
        "groq_api_key",
        "tavily_api_key",
        "google_places_api_key",
        "embedding_api_key",
        "qdrant_api_key",
        "smtp_password",
        "whatsapp_access_token",
        "whatsapp_app_secret",
        "whatsapp_verify_token",
    ):
        value = getattr(settings, name, None)
        secret = value.get_secret_value() if value is not None else ""
        if secret and len(secret) >= 4:
            message = message.replace(secret, "[secret]")
    if settings.jwt_secret and len(settings.jwt_secret) >= 8:
        message = message.replace(settings.jwt_secret, "[secret]")
    return message
