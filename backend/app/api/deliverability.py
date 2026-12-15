"""Deliverability (9H): per sending domain, daily sent / delivered / bounced / complained, the
health verdict (rates over the window, warm-up cap) and the campaigns it paused."""

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentWorkspace
from app.api.settings import sending_domains
from app.core.config import get_settings
from app.core.permissions import Authorized
from app.db.session import get_session
from app.models.campaign import Campaign, CampaignStatus
from app.services import deliverability
from app.services.tenancy import scoped_select

router = APIRouter(prefix="/deliverability", tags=["deliverability"], dependencies=Authorized)
Session = Annotated[AsyncSession, Depends(get_session)]


@router.get("")
async def deliverability_report(
    workspace: CurrentWorkspace,
    session: Session,
    days: Annotated[int, Query(ge=1, le=90)] = 14,
) -> dict[str, Any]:
    settings = get_settings()
    now = datetime.now(UTC)
    domains = []
    for domain in await sending_domains(session, workspace.id):
        health = await deliverability.health(session, workspace.id, domain, settings, now)
        stats = await deliverability.daily_stats(
            session, workspace.id, domain, settings, days=days, now=now
        )
        domains.append(
            {
                **health.as_dict(),
                "days": [
                    {
                        "day": s.day.isoformat(),
                        "sent": s.sent,
                        "delivered": s.delivered,
                        "bounced": s.bounced,
                        "complained": s.complained,
                    }
                    for s in stats
                ],
            }
        )
    paused = await session.scalars(
        scoped_select(Campaign, workspace.id).where(
            Campaign.status == CampaignStatus.PAUSED.value, Campaign.pause_reason.is_not(None)
        )
    )
    return {
        "thresholds": {
            "window_days": settings.deliverability_window_days,
            "min_sample": settings.deliverability_min_sample,
            "bounce_rate_max": settings.deliverability_bounce_rate_max,
            "complaint_rate_max": settings.deliverability_complaint_rate_max,
            "warmup_caps": settings.warmup_cap_list,
        },
        "domains": domains,
        "paused_campaigns": [
            {"id": str(c.id), "name": c.name, "reason": c.pause_reason} for c in paused
        ],
    }
