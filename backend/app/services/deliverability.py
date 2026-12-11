"""Deliverability (9H): daily numbers per sending domain, a health gate, auto-pause and warm-up.

Numbers come from outbound email logs (8B) by the domain of their From address, per local day
(``SEND_TIMEZONE``): sent (anything that left), delivered, bounced (hard), complained.

``health`` over the last ``DELIVERABILITY_WINDOW_DAYS``, once at least
``DELIVERABILITY_MIN_SAMPLE`` emails went out:

* bounce rate above ``DELIVERABILITY_BOUNCE_RATE_MAX`` (default 5%) or complaint rate above
  ``DELIVERABILITY_COMPLAINT_RATE_MAX`` (0.1%): unhealthy. ``enforce`` (run after every hard
  bounce or complaint, 9E) pauses the workspace's active email campaigns with the reason.
* warm-up: a new domain may send ``EMAIL_WARMUP_CAPS[day - 1]`` emails on its day N of sending
  (20, 40, 80, ... by default; the last value holds after that). Reaching the cap stops sending
  for the day without pausing anything.

``health_check`` plugs both into the send policy's ``sender_health`` rule (8G).
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import Date, case, cast, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.models.campaign import Campaign, CampaignStatus
from app.models.communication import CommunicationChannel, CommunicationLog, Direction
from app.models.communication import MessageStatus as S
from app.services.send_policy import local, register_health_check

logger = logging.getLogger(__name__)

LEFT = (S.SENT.value, S.DELIVERED.value, S.READ.value, S.BOUNCED.value, S.COMPLAINED.value)
DELIVERED = (S.DELIVERED.value, S.READ.value, S.COMPLAINED.value)


def domain_of(address: str) -> str:
    return address.rsplit("@", 1)[-1].strip().lower()


@dataclass
class DayStats:
    day: date
    sent: int = 0
    delivered: int = 0
    bounced: int = 0
    complained: int = 0


@dataclass
class Health:
    domain: str
    ok: bool
    sent: int
    bounced: int
    complained: int
    bounce_rate: float
    complaint_rate: float
    warmup_day: int
    warmup_cap: int
    sent_today: int
    problems: list[str] = field(default_factory=list)
    # True when a rate is over its limit: campaigns are paused (warm-up only waits).
    pause: bool = False

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _domain_filter(workspace_id: uuid.UUID, domain: str) -> list[Any]:
    return [
        CommunicationLog.workspace_id == workspace_id,
        CommunicationLog.channel == "email",
        CommunicationLog.direction == Direction.OUTBOUND.value,
        CommunicationLog.status.in_(LEFT),
        CommunicationLog.sent_at.is_not(None),
        func.lower(func.split_part(CommunicationLog.sender_address, "@", 2)) == domain,
    ]


async def daily_stats(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    domain: str,
    settings: Settings,
    *,
    days: int,
    now: datetime,
) -> list[DayStats]:
    """One row per local day with sends, oldest first (days without sends are left out)."""
    since = now - timedelta(days=days)
    day = cast(func.timezone(settings.send_timezone, CommunicationLog.sent_at), Date)
    rows = await session.execute(
        select(
            day.label("day"),
            func.count(),
            func.count(case((CommunicationLog.status.in_(DELIVERED), 1))),
            func.count(case((CommunicationLog.status == S.BOUNCED.value, 1))),
            func.count(case((CommunicationLog.status == S.COMPLAINED.value, 1))),
        )
        .where(*_domain_filter(workspace_id, domain), CommunicationLog.sent_at >= since)
        .group_by(day)
        .order_by(day)
    )
    return [DayStats(d, sent, dl, b, c) for d, sent, dl, b, c in rows.all()]


async def health(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    domain: str,
    settings: Settings,
    now: datetime | None = None,
) -> Health:
    now = now or datetime.now(UTC)
    domain = domain.lower()
    stats = await daily_stats(
        session, workspace_id, domain, settings, days=settings.deliverability_window_days, now=now
    )
    sent = sum(s.sent for s in stats)
    bounced = sum(s.bounced for s in stats)
    complained = sum(s.complained for s in stats)
    bounce_rate = bounced / sent if sent else 0.0
    complaint_rate = complained / sent if sent else 0.0

    today = local(now, settings).date()
    sent_today = sum(s.sent for s in stats if s.day == today)
    first = await session.scalar(
        select(func.min(CommunicationLog.sent_at)).where(*_domain_filter(workspace_id, domain))
    )
    warmup_day = (today - local(first, settings).date()).days + 1 if first else 1
    caps = settings.warmup_cap_list
    cap = caps[min(max(warmup_day, 1), len(caps)) - 1]

    problems: list[str] = []
    pause = False
    window = settings.deliverability_window_days
    if sent >= settings.deliverability_min_sample:
        if bounce_rate > settings.deliverability_bounce_rate_max:
            pause = True
            problems.append(
                f"Bounce rate {bounce_rate:.1%} from {domain} over the last {window} days "
                f"(limit {settings.deliverability_bounce_rate_max:.1%})."
            )
        if complaint_rate > settings.deliverability_complaint_rate_max:
            pause = True
            problems.append(
                f"Complaint rate {complaint_rate:.2%} from {domain} over the last {window} days "
                f"(limit {settings.deliverability_complaint_rate_max:.2%})."
            )
    if sent_today >= cap:
        problems.append(
            f"Warm-up: day {warmup_day} of sending from {domain} allows {cap} emails; "
            f"{sent_today} sent today."
        )
    return Health(
        domain=domain,
        ok=not problems,
        sent=sent,
        bounced=bounced,
        complained=complained,
        bounce_rate=round(bounce_rate, 4),
        complaint_rate=round(complaint_rate, 4),
        warmup_day=warmup_day,
        warmup_cap=cap,
        sent_today=sent_today,
        problems=problems,
        pause=pause,
    )


async def enforce(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    sender_address: str,
    settings: Settings,
    now: datetime | None = None,
) -> list[uuid.UUID]:
    """Pause the workspace's active email campaigns when a rate is over its limit. Flushes."""
    result = await health(session, workspace_id, domain_of(sender_address), settings, now)
    if not result.pause:
        return []
    reason = "Paused automatically: " + " ".join(p for p in result.problems if "Warm-up" not in p)
    campaigns = list(
        await session.scalars(
            select(Campaign).where(
                Campaign.workspace_id == workspace_id,
                Campaign.channel == "email",
                Campaign.status == CampaignStatus.ACTIVE.value,
            )
        )
    )
    stamp = now or datetime.now(UTC)
    for campaign in campaigns:
        campaign.status = CampaignStatus.PAUSED.value
        campaign.paused_at = stamp
        campaign.pause_reason = reason
    await session.flush()
    if campaigns:
        logger.warning(
            "campaigns paused for deliverability",
            extra={"workspace_id": str(workspace_id), "campaigns": len(campaigns)},
        )
    return [c.id for c in campaigns]


async def health_check(
    session: AsyncSession, workspace_id: uuid.UUID, channel: CommunicationChannel, now: datetime
) -> tuple[bool, str | None]:
    """The send policy's view (8G ``sender_health``): email channels only."""
    if channel.kind != "email" or not channel.sender_address:
        return True, None
    result = await health(
        session, workspace_id, domain_of(channel.sender_address), get_settings(), now
    )
    return result.ok, " ".join(result.problems) or None


register_health_check(health_check)
