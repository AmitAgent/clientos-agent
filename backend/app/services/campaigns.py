"""Campaigns (8C): create, pick targets from organization filters, check eligibility, and move
through draft -> active <-> paused -> completed, or archived.

Eligibility uses the consent gate only (``consent.best_contact``): an eligible target is
``pending`` with the contact chosen; a blocked one is ``skipped`` with the gate's reasons. Each
organization is in a campaign once (unique constraint).
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Select, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.campaign import Campaign, CampaignStatus, CampaignTarget, TargetStatus
from app.models.lead import Lead
from app.models.organization import Organization
from app.models.user import User
from app.services import consent
from app.services.normalization import normalize_name
from app.services.tenancy import get_scoped, scoped_select

MAX_TARGETS_PER_ADD = 500

# action -> (allowed from, to)
ACTIONS: dict[str, tuple[set[str], str]] = {
    "activate": ({CampaignStatus.DRAFT.value}, CampaignStatus.ACTIVE.value),
    "pause": ({CampaignStatus.ACTIVE.value}, CampaignStatus.PAUSED.value),
    "resume": ({CampaignStatus.PAUSED.value}, CampaignStatus.ACTIVE.value),
    "complete": (
        {CampaignStatus.ACTIVE.value, CampaignStatus.PAUSED.value},
        CampaignStatus.COMPLETED.value,
    ),
    "archive": (
        {
            CampaignStatus.DRAFT.value,
            CampaignStatus.PAUSED.value,
            CampaignStatus.COMPLETED.value,
        },
        CampaignStatus.ARCHIVED.value,
    ),
}
EDITABLE = {CampaignStatus.DRAFT.value, CampaignStatus.ACTIVE.value, CampaignStatus.PAUSED.value}
CRITERIA_KEYS = {"q", "state", "city", "industry", "source", "lead_stages", "min_students"}


def now() -> datetime:
    return datetime.now(UTC)


async def get_campaign(
    session: AsyncSession, workspace_id: uuid.UUID, campaign_id: uuid.UUID
) -> Campaign:
    campaign = await get_scoped(session, Campaign, campaign_id, workspace_id)
    if campaign is None:
        raise AppError("campaign_not_found", "Campaign not found.", 404)
    return campaign


def require_editable(campaign: Campaign) -> None:
    if campaign.status not in EDITABLE:
        raise AppError(
            "campaign_closed", f"A {campaign.status} campaign can no longer change.", 409
        )


async def change_status(session: AsyncSession, campaign: Campaign, action: str) -> Campaign:
    if action not in ACTIONS:
        raise AppError("unknown_action", f"Unknown action '{action}'.", 422)
    allowed, target = ACTIONS[action]
    if campaign.status not in allowed:
        raise AppError(
            "illegal_campaign_transition",
            f"A {campaign.status} campaign cannot {action}.",
            409,
        )
    campaign.status = target
    stamp = now()
    if action == "activate":
        campaign.started_at = stamp
    elif action == "pause":
        campaign.paused_at = stamp
        campaign.pause_reason = None  # paused by the owner
    elif action == "resume":
        campaign.paused_at = None
        campaign.pause_reason = None
    elif action == "complete":
        campaign.completed_at = stamp
    await session.flush()
    return campaign


# --- Target selection ---------------------------------------------------------------------------


def _like(text: str) -> str:
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def clean_criteria(criteria: dict[str, Any]) -> dict[str, Any]:
    unknown = set(criteria) - CRITERIA_KEYS
    if unknown:
        raise AppError("invalid_criteria", f"Unknown criteria: {', '.join(sorted(unknown))}.", 422)
    cleaned: dict[str, Any] = {}
    for key, value in criteria.items():
        if key == "lead_stages":
            stages = [str(s) for s in (value or []) if str(s).strip()]
            if stages:
                cleaned[key] = stages
        elif key == "min_students":
            if value is not None:
                cleaned[key] = int(value)
        elif isinstance(value, str) and value.strip():
            cleaned[key] = value.strip()
    return cleaned


def organizations_matching(workspace_id: uuid.UUID, criteria: dict[str, Any]) -> Select:
    """The organization list's filters (2C), plus lead stages. Live organizations only."""
    statement = scoped_select(Organization, workspace_id).where(
        Organization.archived_at.is_(None), Organization.merged_into_id.is_(None)
    )
    for key, column in (
        ("state", Organization.state),
        ("city", Organization.city),
        ("industry", Organization.industry),
        ("source", Organization.source),
    ):
        if key in criteria:
            statement = statement.where(func.lower(column) == criteria[key].lower())
    if "q" in criteria:
        clauses = [
            Organization.name.ilike(_like(criteria["q"]), escape="\\"),
            Organization.normalized_domain.ilike(_like(criteria["q"]), escape="\\"),
        ]
        try:
            clauses.append(
                Organization.normalized_name.like(_like(normalize_name(criteria["q"])), escape="\\")
            )
        except ValueError:
            pass
        statement = statement.where(or_(*clauses))
    if "min_students" in criteria:
        statement = statement.where(
            or_(
                Organization.student_strength.is_(None),
                Organization.student_strength >= criteria["min_students"],
            )
        )
    if "lead_stages" in criteria:
        statement = statement.where(
            Organization.id.in_(
                select(Lead.organization_id).where(
                    Lead.workspace_id == workspace_id,
                    Lead.archived_at.is_(None),
                    Lead.stage.in_(criteria["lead_stages"]),
                )
            )
        )
    return statement


async def evaluate(session: AsyncSession, campaign: Campaign, target: CampaignTarget) -> None:
    """Re-run the consent gate for a pending or skipped target."""
    org = await session.get(Organization, target.organization_id)
    assert org is not None
    from app.services.clients import active_client

    if await active_client(session, org.workspace_id, org.id) is not None:
        # 18H: acquisition campaigns never go to active clients.
        target.checked_at = now()
        target.status = TargetStatus.SKIPPED.value
        target.contact_id = None
        target.blocks = [{"code": "active_client", "message": "An active client."}]
        target.skip_reason = "An active client: acquisition campaigns skip clients."
        return
    contact, decision = await consent.best_contact(session, org, campaign.channel)
    target.checked_at = now()
    target.blocks = [b.as_dict() for b in decision.blocks]
    if decision.allowed and contact is not None:
        target.status = TargetStatus.PENDING.value
        target.contact_id = contact.id
        target.skip_reason = None
    else:
        target.status = TargetStatus.SKIPPED.value
        target.contact_id = None
        target.skip_reason = decision.reason


async def add_targets(
    session: AsyncSession,
    campaign: Campaign,
    *,
    organization_ids: list[uuid.UUID] | None = None,
    criteria: dict[str, Any] | None = None,
    user: User | None = None,
) -> dict[str, Any]:
    """Add organizations (by id, or every one matching ``criteria``). Returns counts, the
    organizations already in the campaign and any unknown ids. Flushes, no commit."""
    require_editable(campaign)
    if not organization_ids and criteria is None:
        raise AppError("no_targets", "Give organization ids or criteria.", 422)
    if criteria is not None:
        cleaned = clean_criteria(criteria)
        orgs = list(
            await session.scalars(
                organizations_matching(campaign.workspace_id, cleaned)
                .order_by(Organization.name, Organization.id)
                .limit(MAX_TARGETS_PER_ADD + 1)
            )
        )
        if len(orgs) > MAX_TARGETS_PER_ADD:
            raise AppError(
                "too_many_targets",
                f"More than {MAX_TARGETS_PER_ADD} organizations match; narrow the filters.",
                422,
            )
        campaign.criteria = cleaned
    else:
        ids = list(dict.fromkeys(organization_ids or []))
        if len(ids) > MAX_TARGETS_PER_ADD:
            raise AppError(
                "too_many_targets", f"At most {MAX_TARGETS_PER_ADD} organizations at once.", 422
            )
        orgs = list(
            await session.scalars(
                scoped_select(Organization, campaign.workspace_id).where(Organization.id.in_(ids))
            )
        )
    found = {o.id for o in orgs}
    unknown = [str(i) for i in (organization_ids or []) if i not in found]
    present = set(
        await session.scalars(
            select(CampaignTarget.organization_id).where(
                CampaignTarget.campaign_id == campaign.id,
                CampaignTarget.organization_id.in_(found),
            )
        )
    )
    added = skipped = 0
    for org in orgs:
        if org.id in present:
            continue
        target = CampaignTarget(
            workspace_id=campaign.workspace_id, campaign_id=campaign.id, organization_id=org.id
        )
        session.add(target)
        if org.archived_at is not None or org.merged_into_id is not None:
            target.status = TargetStatus.SKIPPED.value
            target.skip_reason = "The organization is archived or merged."
            target.checked_at = now()
        else:
            await evaluate(session, campaign, target)
        added += 1
        skipped += target.status == TargetStatus.SKIPPED.value
    await session.flush()
    return {
        "added": added,
        "eligible": added - skipped,
        "skipped": skipped,
        "already_in_campaign": sorted(str(i) for i in present),
        "unknown": unknown,
    }


async def recheck(session: AsyncSession, campaign: Campaign) -> dict[str, int]:
    """Re-run the gate for every pending or skipped target (after fixing consent, say)."""
    require_editable(campaign)
    rows = list(
        await session.scalars(
            select(CampaignTarget).where(
                CampaignTarget.campaign_id == campaign.id,
                CampaignTarget.status.in_([TargetStatus.PENDING.value, TargetStatus.SKIPPED.value]),
            )
        )
    )
    changed = 0
    for target in rows:
        before = target.status
        await evaluate(session, campaign, target)
        changed += before != target.status
    await session.flush()
    return {"checked": len(rows), "changed": changed}


async def counts(session: AsyncSession, campaign_ids: list[uuid.UUID]) -> dict[uuid.UUID, dict]:
    result: dict[uuid.UUID, dict[str, int]] = {
        cid: {s.value: 0 for s in TargetStatus} for cid in campaign_ids
    }
    if not campaign_ids:
        return result
    rows = await session.execute(
        select(CampaignTarget.campaign_id, CampaignTarget.status, func.count())
        .where(CampaignTarget.campaign_id.in_(campaign_ids))
        .group_by(CampaignTarget.campaign_id, CampaignTarget.status)
    )
    for campaign_id, status, number in rows:
        result[campaign_id][status] = number
    return result
