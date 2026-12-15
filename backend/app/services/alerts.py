"""Alerts (15E): tell someone when something is going wrong.

Checked every 15 minutes by the worker (``check_alerts``):

* **Bounce spike:** a workspace's email bounce rate over the last 24 hours above
  ``ALERT_BOUNCE_RATE`` (default 5%), once at least ``ALERT_BOUNCE_MIN_SENT`` emails went out.
  (Deliverability, 9H, also pauses campaigns at its own threshold; this is the warning.)
* **Budget burn:** a workspace's AI spend today at or above ``ALERT_BUDGET_FRACTION`` (default
  80%) of ``WORKSPACE_DAILY_AI_BUDGET``.
* **Job failures:** more than ``ALERT_JOB_FAILURES_PER_HOUR`` jobs failed for good in the last
  hour (system wide).

Each alert goes to the workspace's owners and admins as an in-app notification (high urgency,
so it is emailed too), and to the operators in ``ALERT_EMAILS``. The same alert is sent at most
once per day (per workspace), keyed in Redis.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models.workspace import WorkspaceMember
from app.services import notify
from app.services.system_health import Snapshot, collect

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Alert:
    key: str  # what it is about, for de-duplication
    title: str
    body: str
    workspace_id: uuid.UUID | None = None


def evaluate(snap: Snapshot, settings: Settings) -> list[Alert]:
    alerts: list[Alert] = []
    budget = settings.workspace_daily_ai_budget
    for ws in snap.workspaces:
        if (
            ws.emails_sent_24h >= settings.alert_bounce_min_sent
            and ws.bounce_rate_24h > settings.alert_bounce_rate
        ):
            alerts.append(
                Alert(
                    key="bounce_spike",
                    title=f"Bounce spike: {ws.bounce_rate_24h:.1%} of emails bounced",
                    body=(
                        f"{ws.emails_bounced_24h} of {ws.emails_sent_24h} emails sent in the last "
                        f"24 hours bounced (alert above {settings.alert_bounce_rate:.0%}). Check "
                        "Deliverability and the contact list before sending more."
                    ),
                    workspace_id=ws.workspace_id,
                )
            )
        if budget > 0 and ws.ai_cost_today_usd >= budget * settings.alert_budget_fraction:
            alerts.append(
                Alert(
                    key="budget_burn",
                    title=(f"AI budget: ${ws.ai_cost_today_usd:.2f} of ${budget:.2f} used today"),
                    body=(
                        f"Today's AI spend reached {ws.ai_cost_today_usd / budget:.0%} of the "
                        "daily budget. Agents stop when it is used up and start again at 00:00 UTC."
                    ),
                    workspace_id=ws.workspace_id,
                )
            )
    if snap.job_failures_1h > settings.alert_job_failures_per_hour:
        alerts.append(
            Alert(
                key="job_failures",
                title=f"{snap.job_failures_1h} background jobs failed in the last hour",
                body="Open Agent runs and the error tracker to see why.",
            )
        )
    return alerts


class Deduper(Protocol):
    async def first(self, key: str, ttl_seconds: int) -> bool: ...


class RedisDeduper:
    def __init__(self, url: str) -> None:
        import redis.asyncio as aioredis

        self.client = aioredis.from_url(url, socket_timeout=1, socket_connect_timeout=1)

    async def first(self, key: str, ttl_seconds: int) -> bool:
        return bool(await self.client.set(key, "1", nx=True, ex=ttl_seconds))


class MemoryDeduper:
    def __init__(self) -> None:
        self.seen: set[str] = set()

    async def first(self, key: str, ttl_seconds: int) -> bool:
        if key in self.seen:
            return False
        self.seen.add(key)
        return True


async def _admins(session: AsyncSession, workspace_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        await session.scalars(
            select(WorkspaceMember.user_id).where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.role.in_(["owner", "admin"]),
            )
        )
    )


async def deliver(
    session: AsyncSession,
    alerts: list[Alert],
    settings: Settings,
    deduper: Deduper,
    now: datetime | None = None,
) -> list[Alert]:
    """Send each alert not already sent today. Returns those sent. Commits."""
    from app.services.dispatch import send_owner_email

    day = (now or datetime.now(UTC)).date().isoformat()
    sent: list[Alert] = []
    for alert in alerts:
        scope = str(alert.workspace_id) if alert.workspace_id else "system"
        if not await deduper.first(f"alert:{alert.key}:{scope}:{day}", 26 * 3600):
            continue
        logger.warning("alert", extra={"alert": alert.key, "workspace": scope})
        if alert.workspace_id is not None:
            await notify.notify(
                session,
                alert.workspace_id,
                kind=f"alert_{alert.key}",
                title=alert.title,
                body=alert.body,
                urgency="high",
                user_ids=await _admins(session, alert.workspace_id),
                data={"alert": alert.key},
            )
        for address in settings.alert_email_list:
            try:
                await send_owner_email(
                    to=address,
                    subject=f"[ClientOS alert] {alert.title}",
                    text=f"{alert.body}\n\nWorkspace: {scope}",
                    html=f"<p>{alert.body}</p><p>Workspace: {scope}</p>",
                    settings=settings,
                )
            except Exception as exc:  # an alert email failing must not stop the others
                logger.warning("alert email failed", extra={"error": type(exc).__name__})
        sent.append(alert)
    await session.commit()
    await notify.flush_pending(session)
    return sent


async def check(
    session: AsyncSession, settings: Settings, deduper: Deduper, now: datetime | None = None
) -> list[Alert]:
    snap = await collect(session, settings, now=now, include_redis=False)
    return await deliver(session, evaluate(snap, settings), settings, deduper, now)
