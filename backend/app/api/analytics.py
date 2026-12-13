"""Analytics (19A-19D) and the monitoring view (19E).

* ``GET /analytics/campaigns``: funnel, rates, channel, campaign and template breakdowns, daily
  series; filters ``start``, ``end`` (default: the last 30 days), ``channel``, ``campaign_id``.
* ``GET /analytics/costs``, ``POST /analytics/costs/sync``, ``POST /analytics/costs``: the cost
  ledger, its sync from tracked usage, and manual entries (19B).
* ``GET /analytics/quality``: classification accuracy, acceptance rates, estimate accuracy and
  guardrail violations (19C).
* ``GET /analytics/export``: one report as CSV with the same filters (19D).
* ``GET /settings/monitoring``: queue depth, recent job failures, provider circuit breakers and
  today's AI spend against the budget, for this workspace (19E).
"""

from __future__ import annotations

import csv
import io
import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentWorkspace
from app.core.config import get_settings
from app.core.permissions import Authorized
from app.db.session import get_session
from app.models.cost_entry import CostCategory, CostEntry
from app.models.job import Job, JobStatus
from app.services import analytics, costs, system_health

router = APIRouter(tags=["analytics"], dependencies=Authorized)
Session = Annotated[AsyncSession, Depends(get_session)]
Start = Annotated[date | None, Query()]
End = Annotated[date | None, Query()]
Channel = Annotated[str | None, Query(max_length=20)]


class ManualCost(BaseModel):
    model_config = ConfigDict(extra="forbid")

    occurred_on: date
    amount: float = Field(gt=0, le=10_000_000)
    currency: str = Field(default="INR", pattern=r"^[A-Z]{3}$")
    note: str = Field(min_length=3, max_length=500)
    organization_id: uuid.UUID | None = None


@router.get("/analytics/campaigns")
async def campaign_analytics(
    workspace: CurrentWorkspace,
    session: Session,
    start: Start = None,
    end: End = None,
    channel: Channel = None,
    campaign_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    return await analytics.campaigns(
        session,
        workspace.id,
        analytics.period(start, end),
        channel=channel,
        campaign_id=campaign_id,
    )


@router.get("/analytics/quality")
async def quality_analytics(
    workspace: CurrentWorkspace, session: Session, start: Start = None, end: End = None
) -> dict[str, Any]:
    return await analytics.quality(session, workspace.id, analytics.period(start, end))


@router.get("/analytics/costs")
async def cost_analytics(
    workspace: CurrentWorkspace, session: Session, start: Start = None, end: End = None
) -> dict[str, Any]:
    window = analytics.period(start, end)
    return {
        "period": {"start": window.start.isoformat(), "end": window.end.isoformat()},
        **await costs.summary(session, workspace.id, start=window.start, end=window.end),
    }


@router.post("/analytics/costs/sync")
async def sync_costs(workspace: CurrentWorkspace, session: Session) -> dict[str, int]:
    added = await costs.sync(session, workspace.id, get_settings())
    await session.commit()
    return {"added": added}


@router.post("/analytics/costs", status_code=201)
async def add_cost(
    body: ManualCost, workspace: CurrentWorkspace, session: Session
) -> dict[str, Any]:
    row = CostEntry(
        workspace_id=workspace.id,
        occurred_on=body.occurred_on,
        category=CostCategory.MANUAL.value,
        amount=body.amount,
        currency=body.currency,
        source_type="manual",
        organization_id=body.organization_id,
        note=body.note.strip(),
    )
    session.add(row)
    await session.commit()
    return {"id": str(row.id), "category": row.category, "currency": row.currency}


def _csv(rows: list[dict[str, Any]], name: str) -> Response:
    out = io.StringIO()
    if rows:
        writer = csv.DictWriter(out, fieldnames=list(rows[0]), extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: ("" if v is None else v) for k, v in row.items()})
    return Response(
        out.getvalue(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}.csv"'},
    )


@router.get("/analytics/export")
async def export_analytics(
    workspace: CurrentWorkspace,
    session: Session,
    report: Literal["series", "channels", "campaigns", "templates", "costs"] = "series",
    start: Start = None,
    end: End = None,
    channel: Channel = None,
    campaign_id: uuid.UUID | None = None,
) -> Response:
    """The same numbers the page shows, as CSV."""
    window = analytics.period(start, end)
    name = f"clientos-{report}-{window.start.isoformat()}-{window.end.isoformat()}"
    if report == "costs":
        found = await costs.summary(session, workspace.id, start=window.start, end=window.end)
        return _csv(found["by_day"], name)
    data = await analytics.campaigns(
        session, workspace.id, window, channel=channel, campaign_id=campaign_id
    )
    key = {
        "series": "series",
        "channels": "by_channel",
        "campaigns": "by_campaign",
        "templates": "by_template",
    }[report]
    return _csv(data[key], name)


@router.get("/settings/monitoring")
async def monitoring(workspace: CurrentWorkspace, session: Session) -> dict[str, Any]:
    settings = get_settings()
    snap = await system_health.collect(session, settings, workspace_id=workspace.id)
    since = datetime.now(UTC) - timedelta(days=1)
    failures = await session.scalars(
        select(Job)
        .where(
            Job.workspace_id == workspace.id,
            Job.status == JobStatus.FAILED.value,
            Job.finished_at >= since,
        )
        .order_by(Job.finished_at.desc())
        .limit(10)
    )
    budget = float(settings.workspace_daily_ai_budget)
    found = snap.as_dict()
    return {
        **found,
        "recent_failures": [
            {
                "id": str(job.id),
                "type": job.type,
                "error": (job.error or "")[:300],
                "attempts": job.attempts,
                "finished_at": job.finished_at.isoformat() if job.finished_at else None,
            }
            for job in failures
        ],
        "budget": {
            "daily_ai_budget_usd": budget,
            "spent_today_usd": found["ai"]["cost_today_usd"],
            "share": round(found["ai"]["cost_today_usd"] / budget, 4) if budget else None,
        },
        "providers": [{**b, "healthy": b.get("state") != "open"} for b in found["breakers"]],
    }
