"""Overview dashboard (14A): the MVP's numbers for the workspace.

Definitions (each a count over the workspace; merged and archived organizations are left out):

* organizations: organizations in the workspace;
* researched: organizations with a finished research run (profile ``last_researched_at``);
* contacted: organizations with at least one outbound message that left (sent, delivered, read,
  bounced or complained);
* messages sent, delivered (delivered or read), bounced, complained, and the delivery, bounce and
  complaint rates over messages sent;
* replies: inbound messages; organizations replied: organizations with at least one;
* interested: leads now at Interested or beyond (human intervention, demo scheduled, converted);
* demos: demos not cancelled (and how many are still upcoming);
* needs you: open interventions, drafts waiting for approval, pipeline runs waiting at a gate;
* the lead funnel (leads per stage) and outbound and inbound messages per day for 14 days.
"""

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from sqlalchemy import Date, cast, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentWorkspace
from app.core.permissions import Authorized
from app.db.session import get_session
from app.models.communication import CommunicationLog, Direction, MessageStatus
from app.models.demo import Demo, DemoStatus
from app.models.intervention import HumanIntervention
from app.models.lead import Lead
from app.models.message_draft import DraftStatus, MessageDraft
from app.models.organization import Organization
from app.models.organization_profile import OrganizationProfile
from app.models.pipeline_run import PipelineRun, PipelineStatus
from app.services.lead_stages import LABELS, LeadStage

router = APIRouter(prefix="/overview", tags=["overview"], dependencies=Authorized)
Session = Annotated[AsyncSession, Depends(get_session)]

S = MessageStatus
LEFT = (S.SENT.value, S.DELIVERED.value, S.READ.value, S.BOUNCED.value, S.COMPLAINED.value)
INTERESTED_OR_BEYOND = (
    LeadStage.INTERESTED.value,
    LeadStage.HUMAN_INTERVENTION.value,
    LeadStage.DEMO_SCHEDULED.value,
    LeadStage.CONVERTED.value,
)
ACTIVE_INTERVENTION = ("open", "acknowledged", "in_progress")
DAYS = 14


def _rate(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


async def metrics(session: AsyncSession, workspace_id: Any, timezone: str) -> dict[str, Any]:
    live_org = (
        Organization.workspace_id == workspace_id,
        Organization.merged_into_id.is_(None),
        Organization.archived_at.is_(None),
    )
    live_ids = select(Organization.id).where(*live_org)

    async def count(statement: Any) -> int:
        return int(await session.scalar(statement) or 0)

    organizations = await count(select(func.count()).select_from(Organization).where(*live_org))
    researched = await count(
        select(func.count())
        .select_from(OrganizationProfile)
        .where(
            OrganizationProfile.workspace_id == workspace_id,
            OrganizationProfile.last_researched_at.is_not(None),
            OrganizationProfile.organization_id.in_(live_ids),
        )
    )
    outbound = (
        CommunicationLog.workspace_id == workspace_id,
        CommunicationLog.direction == Direction.OUTBOUND.value,
        CommunicationLog.status.in_(LEFT),
    )
    contacted = await count(
        select(func.count(distinct(CommunicationLog.organization_id))).where(
            *outbound, CommunicationLog.organization_id.in_(live_ids)
        )
    )
    by_status = dict(
        (
            await session.execute(
                select(CommunicationLog.status, func.count())
                .where(*outbound)
                .group_by(CommunicationLog.status)
            )
        ).all()
    )
    sent = sum(by_status.values())
    delivered = by_status.get(S.DELIVERED.value, 0) + by_status.get(S.READ.value, 0)
    bounced = by_status.get(S.BOUNCED.value, 0)
    complained = by_status.get(S.COMPLAINED.value, 0)
    inbound = (
        CommunicationLog.workspace_id == workspace_id,
        CommunicationLog.direction == Direction.INBOUND.value,
    )
    replies = await count(select(func.count()).select_from(CommunicationLog).where(*inbound))
    replied_orgs = await count(
        select(func.count(distinct(CommunicationLog.organization_id))).where(*inbound)
    )
    stages = dict(
        (
            await session.execute(
                select(Lead.stage, func.count())
                .where(Lead.workspace_id == workspace_id, Lead.archived_at.is_(None))
                .group_by(Lead.stage)
            )
        ).all()
    )
    interested = sum(stages.get(s, 0) for s in INTERESTED_OR_BEYOND)
    demo_rows = (
        await session.execute(
            select(Demo.status, Demo.scheduled_at).where(
                Demo.workspace_id == workspace_id, Demo.status != DemoStatus.CANCELLED.value
            )
        )
    ).all()
    now = datetime.now(UTC)
    upcoming = len(
        [1 for status, at in demo_rows if status == DemoStatus.SCHEDULED.value and at and at > now]
    )
    open_interventions = await count(
        select(func.count())
        .select_from(HumanIntervention)
        .where(
            HumanIntervention.workspace_id == workspace_id,
            HumanIntervention.status.in_(ACTIVE_INTERVENTION),
        )
    )
    drafts_waiting = await count(
        select(func.count())
        .select_from(MessageDraft)
        .where(
            MessageDraft.workspace_id == workspace_id,
            MessageDraft.is_current.is_(True),
            MessageDraft.status == DraftStatus.PENDING_APPROVAL.value,
        )
    )
    runs_waiting = await count(
        select(func.count())
        .select_from(PipelineRun)
        .where(
            PipelineRun.workspace_id == workspace_id,
            PipelineRun.status == PipelineStatus.WAITING.value,
        )
    )

    since = now - timedelta(days=DAYS - 1)
    day = cast(func.timezone(timezone, CommunicationLog.occurred_at), Date)
    rows = await session.execute(
        select(day, CommunicationLog.direction, func.count())
        .where(
            CommunicationLog.workspace_id == workspace_id,
            CommunicationLog.occurred_at >= since.replace(hour=0, minute=0, second=0),
            (CommunicationLog.direction == Direction.INBOUND.value)
            | CommunicationLog.status.in_(LEFT),
        )
        .group_by(day, CommunicationLog.direction)
    )
    per_day: dict[date, dict[str, int]] = {}
    for d, direction, n in rows.all():
        per_day.setdefault(d, {})[direction] = n
    today = now.date()
    activity = [
        {
            "day": (today - timedelta(days=DAYS - 1 - i)).isoformat(),
            "sent": per_day.get(today - timedelta(days=DAYS - 1 - i), {}).get("outbound", 0),
            "replies": per_day.get(today - timedelta(days=DAYS - 1 - i), {}).get("inbound", 0),
        }
        for i in range(DAYS)
    ]
    return {
        "organizations": organizations,
        "researched": researched,
        "contacted": contacted,
        "messages": {
            "sent": sent,
            "delivered": delivered,
            "bounced": bounced,
            "complained": complained,
            "delivery_rate": _rate(delivered, sent),
            "bounce_rate": _rate(bounced, sent),
            "complaint_rate": _rate(complained, sent),
        },
        "replies": replies,
        "organizations_replied": replied_orgs,
        "interested": interested,
        "demos": {"total": len(demo_rows), "upcoming": upcoming},
        "needs_you": {
            "interventions": open_interventions,
            "drafts": drafts_waiting,
            "pipeline_runs": runs_waiting,
        },
        "funnel": [
            {"stage": s.value, "label": LABELS[s], "count": stages.get(s.value, 0)}
            for s in LeadStage
        ],
        "activity": activity,
    }


@router.get("")
async def overview(
    request: Request, workspace: CurrentWorkspace, session: Session
) -> dict[str, Any]:
    return await metrics(session, workspace.id, request.app.state.settings.send_timezone)
