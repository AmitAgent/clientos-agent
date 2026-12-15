"""Analytics (19A, 19C): the outreach funnel, response and interest by channel, campaign and
template, a daily series, and the quality of the agents and the estimates.

Definitions (also in docs/ANALYTICS.md):

* **Contacted**: an organization that got at least one sent outbound message in the period
  (sent, delivered, read; bounced and failed do not count).
* **Replied**: a contacted organization that wrote back after its first message in the period
  (automatic replies excluded).
* **Interested**: a replied organization with a reply classified (or corrected) as interested,
  pricing request, demo request or custom development request.
* **Converted**: a contacted organization that became a client in the period.
* **Response rate** = replied / contacted; **interest rate** = interested / contacted.
* **Classification accuracy** = classified replies whose label the owner did not correct /
  classified replies (rule or model; unclassified ones are not counted).
* **Opportunity acceptance** = accepted / (accepted + rejected) software opportunities.
* **Proposal acceptance** = proposals that became a client's proposal / proposals sent.
* **Estimate accuracy**: per project with both numbers, actual days / estimated days (1.0 is
  exact, above 1 is over the estimate).
* **Guardrail violation rate** = drafts (or proposals) whose checks found at least one violation /
  drafts (or proposals) checked.

Every query is scoped to the workspace and the period (by ``occurred_at``, UTC days).
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.builder import OpportunityStatus, SoftwareOpportunity, SolutionProposal
from app.models.campaign import Campaign, CampaignTarget
from app.models.client import Client
from app.models.communication import CommunicationLog, Direction
from app.models.conversation import MessageClassification
from app.models.message_draft import MessageDraft
from app.models.project import Project
from app.models.sms_template import SmsTemplate
from app.models.whatsapp import WhatsAppTemplate
from app.services.tenancy import scoped_select

CONTACTED = ("sent", "delivered", "read")
INTERESTED = ("interested", "pricing_request", "demo_request", "custom_dev_request")


@dataclass(frozen=True)
class Period:
    start: date
    end: date  # inclusive

    @property
    def since(self) -> datetime:
        return datetime.combine(self.start, time.min, UTC)

    @property
    def until(self) -> datetime:
        return datetime.combine(self.end + timedelta(days=1), time.min, UTC)

    def days(self) -> list[date]:
        return [self.start + timedelta(days=i) for i in range((self.end - self.start).days + 1)]


def period(start: date | None, end: date | None, *, today: date | None = None) -> Period:
    last = end or today or datetime.now(UTC).date()
    first = start or last - timedelta(days=29)
    if first > last:
        first, last = last, first
    return Period(first, min(last, first + timedelta(days=366)))


def rate(part: int, whole: int) -> float | None:
    return round(part / whole, 4) if whole else None


async def _logs(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    window: Period,
    *,
    channel: str | None,
    campaign_id: uuid.UUID | None,
) -> tuple[list[CommunicationLog], list[CommunicationLog]]:
    base = scoped_select(CommunicationLog, workspace_id).where(
        CommunicationLog.occurred_at >= window.since, CommunicationLog.occurred_at < window.until
    )
    if channel:
        base = base.where(CommunicationLog.channel == channel)
    outbound = list(
        await session.scalars(
            base.where(CommunicationLog.direction == Direction.OUTBOUND.value).order_by(
                CommunicationLog.occurred_at
            )
        )
    )
    if campaign_id:
        outbound = [log for log in outbound if log.campaign_id == campaign_id]
    inbound = list(
        await session.scalars(
            base.where(CommunicationLog.direction == Direction.INBOUND.value).order_by(
                CommunicationLog.occurred_at
            )
        )
    )
    inbound = [log for log in inbound if not (log.data or {}).get("auto_reply")]
    return outbound, inbound


async def campaigns(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    window: Period,
    *,
    channel: str | None = None,
    campaign_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    """The funnel, rates, breakdowns and daily series for the period (19A)."""
    outbound, inbound = await _logs(
        session, workspace_id, window, channel=channel, campaign_id=campaign_id
    )
    sent = [log for log in outbound if log.status in CONTACTED]
    first_touch: dict[uuid.UUID, datetime] = {}
    for log in sent:
        first_touch.setdefault(log.organization_id, log.occurred_at)
    replies = [
        log
        for log in inbound
        if log.organization_id in first_touch
        and log.occurred_at >= first_touch[log.organization_id]
    ]
    labels: dict[uuid.UUID, str] = {}
    if replies:
        for found in await session.scalars(
            select(MessageClassification).where(
                MessageClassification.communication_log_id.in_([r.id for r in replies])
            )
        ):
            labels[found.communication_log_id] = found.effective_label
    interested_logs = [r for r in replies if labels.get(r.id) in INTERESTED]
    replied_orgs = {r.organization_id for r in replies}
    interested_orgs = {r.organization_id for r in interested_logs}
    converted_orgs = set(
        await session.scalars(
            select(Client.organization_id).where(
                Client.workspace_id == workspace_id,
                Client.converted_at >= window.since,
                Client.converted_at < window.until,
                Client.organization_id.in_(list(first_touch) or [uuid.uuid4()]),
            )
        )
    )
    target_statement = scoped_select(CampaignTarget, workspace_id).where(
        CampaignTarget.created_at < window.until
    )
    if campaign_id:
        target_statement = target_statement.where(CampaignTarget.campaign_id == campaign_id)
    targets = list(await session.scalars(target_statement))
    contacted = len(first_touch)
    funnel = {
        "targets": len(targets),
        "contacted": contacted,
        "replied": len(replied_orgs),
        "interested": len(interested_orgs),
        "converted": len(converted_orgs),
        "response_rate": rate(len(replied_orgs), contacted),
        "interest_rate": rate(len(interested_orgs), contacted),
        "conversion_rate": rate(len(converted_orgs), contacted),
    }

    # By channel: message counts and the organizations that replied on that channel.
    by_channel: dict[str, dict[str, Any]] = defaultdict(
        lambda: {
            "sent": 0,
            "delivered": 0,
            "failed": 0,
            "bounced": 0,
            "replies": 0,
            "interested": 0,
        }
    )
    for log in outbound:
        row = by_channel[log.channel]
        if log.status in CONTACTED:
            row["sent"] += 1
        if log.status in ("delivered", "read"):
            row["delivered"] += 1
        if log.status == "failed":
            row["failed"] += 1
        if log.status in ("bounced", "complained"):
            row["bounced"] += 1
    for log in replies:
        by_channel[log.channel]["replies"] += 1
    for log in interested_logs:
        by_channel[log.channel]["interested"] += 1
    channels = [
        {"channel": name, **row, "reply_rate": rate(row["replies"], row["sent"])}
        for name, row in sorted(by_channel.items())
    ]

    # By campaign: organizations each campaign contacted, and how many replied or were interested.
    reached: dict[uuid.UUID, set[uuid.UUID]] = defaultdict(set)
    for log in sent:
        if log.campaign_id:
            reached[log.campaign_id].add(log.organization_id)
    names = {
        c.id: c.name
        for c in await session.scalars(
            scoped_select(Campaign, workspace_id).where(
                Campaign.id.in_(list(reached) or [uuid.uuid4()])
            )
        )
    }
    by_campaign = [
        {
            "campaign_id": str(cid),
            "name": names.get(cid, "(deleted)"),
            "contacted": len(orgs),
            "replied": len(orgs & replied_orgs),
            "interested": len(orgs & interested_orgs),
            "response_rate": rate(len(orgs & replied_orgs), len(orgs)),
        }
        for cid, orgs in sorted(reached.items(), key=lambda kv: -len(kv[1]))
    ]

    # By template: WhatsApp templates and SMS DLT templates.
    template_orgs: dict[tuple[str, str], set[uuid.UUID]] = defaultdict(set)
    for log in sent:
        data = log.data or {}
        if data.get("template_id"):
            template_orgs[("whatsapp", str(data["template_id"]))].add(log.organization_id)
        if data.get("dlt_template_id"):
            template_orgs[("sms", str(data["dlt_template_id"]))].add(log.organization_id)
    wa_names = {
        str(t.id): t.name
        for t in await session.scalars(scoped_select(WhatsAppTemplate, workspace_id))
    }
    sms_names = {
        str(t.dlt_template_id): t.name
        for t in await session.scalars(scoped_select(SmsTemplate, workspace_id))
    }
    by_template = [
        {
            "channel": kind,
            "template": (wa_names if kind == "whatsapp" else sms_names).get(key, key),
            "contacted": len(orgs),
            "replied": len(orgs & replied_orgs),
            "response_rate": rate(len(orgs & replied_orgs), len(orgs)),
        }
        for (kind, key), orgs in sorted(template_orgs.items())
    ]

    series: dict[str, dict[str, int]] = {
        d.isoformat(): {"sent": 0, "replies": 0, "interested": 0} for d in window.days()
    }
    for log in sent:
        series[log.occurred_at.astimezone(UTC).date().isoformat()]["sent"] += 1
    for log in replies:
        series[log.occurred_at.astimezone(UTC).date().isoformat()]["replies"] += 1
    for log in interested_logs:
        series[log.occurred_at.astimezone(UTC).date().isoformat()]["interested"] += 1

    return {
        "period": {"start": window.start.isoformat(), "end": window.end.isoformat()},
        "funnel": funnel,
        "by_channel": channels,
        "by_campaign": by_campaign,
        "by_template": by_template,
        "series": [{"day": day, **row} for day, row in series.items()],
    }


async def quality(session: AsyncSession, workspace_id: uuid.UUID, window: Period) -> dict[str, Any]:
    """Agent and builder quality for the period (19C). See the module notes for definitions."""
    classified = [
        row
        for row in await session.scalars(
            scoped_select(MessageClassification, workspace_id).where(
                MessageClassification.created_at >= window.since,
                MessageClassification.created_at < window.until,
            )
        )
        if row.source != "none"
    ]
    corrected = [r for r in classified if r.corrected_label and r.corrected_label != r.label]
    confusion: dict[tuple[str, str], int] = defaultdict(int)
    for row in corrected:
        confusion[(row.label, row.corrected_label or "")] += 1

    opportunities = list(
        await session.scalars(
            scoped_select(SoftwareOpportunity, workspace_id).where(
                SoftwareOpportunity.reviewed_at >= window.since,
                SoftwareOpportunity.reviewed_at < window.until,
            )
        )
    )
    accepted = sum(o.status == OpportunityStatus.ACCEPTED.value for o in opportunities)
    rejected = sum(o.status == OpportunityStatus.REJECTED.value for o in opportunities)

    proposals = list(
        await session.scalars(
            scoped_select(SolutionProposal, workspace_id).where(
                SolutionProposal.created_at >= window.since,
                SolutionProposal.created_at < window.until,
            )
        )
    )
    sent_proposals = [p for p in proposals if p.status == "sent"]
    won = set(
        await session.scalars(
            select(Client.proposal_id).where(
                Client.workspace_id == workspace_id,
                Client.reverted_at.is_(None),
                Client.proposal_id.is_not(None),
            )
        )
    )
    checked_proposals = [p for p in proposals if p.lint]
    violating_proposals = [p for p in checked_proposals if p.lint.get("violations")]

    drafts = [
        d
        for d in await session.scalars(
            scoped_select(MessageDraft, workspace_id).where(
                MessageDraft.created_at >= window.since,
                MessageDraft.created_at < window.until,
            )
        )
        if d.lint and "violations" in d.lint
    ]
    violating_drafts = [d for d in drafts if d.lint.get("violations")]

    estimates = []
    for project in await session.scalars(
        scoped_select(Project, workspace_id).where(
            Project.estimate_days.is_not(None), Project.actual_days.is_not(None)
        )
    ):
        if project.estimate_days:
            estimates.append(
                {
                    "project_id": str(project.id),
                    "name": project.name,
                    "estimate_days": project.estimate_days,
                    "actual_days": project.actual_days,
                    "ratio": round((project.actual_days or 0) / project.estimate_days, 3),
                }
            )
    ratios = [e["ratio"] for e in estimates]
    return {
        "period": {"start": window.start.isoformat(), "end": window.end.isoformat()},
        "classification": {
            "classified": len(classified),
            "corrected": len(corrected),
            "accuracy": rate(len(classified) - len(corrected), len(classified)),
            "corrections": [
                {"from": a, "to": b, "count": n} for (a, b), n in sorted(confusion.items())
            ],
        },
        "opportunities": {
            "accepted": accepted,
            "rejected": rejected,
            "acceptance_rate": rate(accepted, accepted + rejected),
        },
        "proposals": {
            "sent": len(sent_proposals),
            "won": sum(p.id in won for p in proposals),
            "acceptance_rate": rate(sum(p.id in won for p in sent_proposals), len(sent_proposals)),
        },
        "guardrails": {
            "drafts_checked": len(drafts),
            "drafts_with_violations": len(violating_drafts),
            "draft_violation_rate": rate(len(violating_drafts), len(drafts)),
            "proposals_checked": len(checked_proposals),
            "proposals_with_violations": len(violating_proposals),
            "proposal_violation_rate": rate(len(violating_proposals), len(checked_proposals)),
        },
        "estimates": {
            "projects": estimates,
            "mean_ratio": round(sum(ratios) / len(ratios), 3) if ratios else None,
        },
    }
