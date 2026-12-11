"""Leads (7A, 7B): create, move, assign, annotate, automatic hooks, backfill and merges.

Every change writes one ``lead_activities`` row in the same transaction. Stage moves are checked
by ``lead_stages.check_transition``. Automatic moves only go forward from the stage they expect
(``discovered`` to ``researched``, ``discovered`` or ``researched`` to ``solution_prepared``) and
never touch a lead the owner has moved elsewhere.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.core.events import (
    ORGANIZATION_CREATED,
    PROPOSAL_APPROVED,
    RESEARCH_COMPLETED,
    dispatcher,
)
from app.db.session import get_sessionmaker
from app.models.lead import Lead, LeadActivity, LeadActivityKind
from app.models.organization import Organization
from app.models.organization_research import OrganizationResearch, ResearchStatus
from app.models.workspace import WorkspaceMember
from app.services.lead_stages import LeadStage, check_transition, parse
from app.services.merge import MergeContext, register_merge_handler
from app.services.tenancy import get_scoped, scoped_select

logger = logging.getLogger(__name__)

SYSTEM = "system"


def now() -> datetime:
    return datetime.now(UTC)


def activity(
    session: AsyncSession,
    lead: Lead,
    kind: str,
    *,
    actor_id: uuid.UUID | None = None,
    actor: str = "user",
    **fields: Any,
) -> LeadActivity:
    row = LeadActivity(
        workspace_id=lead.workspace_id,
        lead_id=lead.id,
        kind=kind,
        actor_id=actor_id,
        actor=actor,
        # The clock, not the database's now(): that is fixed for a whole transaction, and one
        # transaction can write several entries (a hook creating a lead then moving it).
        created_at=now(),
        **fields,
    )
    session.add(row)
    return row


async def active_lead(
    session: AsyncSession, workspace_id: uuid.UUID, organization_id: uuid.UUID
) -> Lead | None:
    return await session.scalar(
        scoped_select(Lead, workspace_id).where(
            Lead.organization_id == organization_id, Lead.archived_at.is_(None)
        )
    )


async def default_owner(session: AsyncSession, workspace_id: uuid.UUID) -> uuid.UUID | None:
    """The workspace's only member, if it has exactly one (the single-owner MVP)."""
    members = list(
        await session.scalars(
            select(WorkspaceMember.user_id).where(WorkspaceMember.workspace_id == workspace_id)
        )
    )
    return members[0] if len(members) == 1 else None


async def is_member(session: AsyncSession, workspace_id: uuid.UUID, user_id: uuid.UUID) -> bool:
    found = await session.scalar(
        select(func.count())
        .select_from(WorkspaceMember)
        .where(WorkspaceMember.workspace_id == workspace_id, WorkspaceMember.user_id == user_id)
    )
    return bool(found)


async def create_lead(
    session: AsyncSession,
    org: Organization,
    *,
    stage: str = LeadStage.DISCOVERED.value,
    owner_id: uuid.UUID | None = None,
    source: str | None = None,
    actor_id: uuid.UUID | None = None,
    actor: str = "user",
    reason: str | None = None,
) -> Lead:
    """Add the organization's active lead. 409 when it already has one. Flushes, no commit."""
    if org.merged_into_id is not None:
        raise AppError("organization_merged", "This organization was merged into another.", 409)
    parse(stage)
    if await active_lead(session, org.workspace_id, org.id) is not None:
        raise AppError("lead_exists", "This organization already has an active lead.", 409)
    if owner_id is not None and not await is_member(session, org.workspace_id, owner_id):
        raise AppError("unknown_owner", "The owner must be a member of this workspace.", 422)
    lead = Lead(
        workspace_id=org.workspace_id,
        organization_id=org.id,
        stage=stage,
        owner_id=owner_id
        if owner_id is not None
        else await default_owner(session, org.workspace_id),
        source=source or org.source or "manual",
        stage_reason=reason,
        stage_changed_at=now(),
    )
    session.add(lead)
    try:
        await session.flush()
    except IntegrityError:
        # Another request created the active lead between the check and the insert.
        raise AppError(
            "lead_exists", "This organization already has an active lead.", 409
        ) from None
    activity(
        session,
        lead,
        LeadActivityKind.CREATED,
        to_stage=stage,
        reason=reason,
        actor_id=actor_id,
        actor=actor,
        data={"source": lead.source},
    )
    await session.flush()
    return lead


async def move_stage(
    session: AsyncSession,
    lead: Lead,
    target: str,
    reason: str | None = None,
    *,
    actor_id: uuid.UUID | None = None,
    actor: str = "user",
    data: dict[str, Any] | None = None,
) -> Lead:
    """Move the lead if the matrix allows it (AppError otherwise). Flushes, no commit."""
    if lead.archived_at is not None:
        raise AppError("lead_archived", "This lead is archived; it can no longer move.", 409)
    cleaned = check_transition(lead.stage, target, reason)
    previous = lead.stage
    lead.stage = target
    lead.stage_reason = cleaned
    lead.stage_changed_at = now()
    activity(
        session,
        lead,
        LeadActivityKind.STAGE_CHANGED,
        from_stage=previous,
        to_stage=target,
        reason=cleaned,
        actor_id=actor_id,
        actor=actor,
        data=data or {},
    )
    await session.flush()
    return lead


async def set_owner(
    session: AsyncSession, lead: Lead, owner_id: uuid.UUID | None, *, actor_id: uuid.UUID | None
) -> Lead:
    if owner_id == lead.owner_id:
        return lead
    if owner_id is not None and not await is_member(session, lead.workspace_id, owner_id):
        raise AppError("unknown_owner", "The owner must be a member of this workspace.", 422)
    previous = lead.owner_id
    lead.owner_id = owner_id
    activity(
        session,
        lead,
        LeadActivityKind.OWNER_CHANGED,
        actor_id=actor_id,
        data={
            "from": str(previous) if previous else None,
            "to": str(owner_id) if owner_id else None,
        },
    )
    await session.flush()
    return lead


async def add_note(
    session: AsyncSession, lead: Lead, text: str, *, actor_id: uuid.UUID | None
) -> LeadActivity:
    cleaned = text.strip()
    if not cleaned:
        raise AppError("empty_note", "A note cannot be empty.", 422)
    row = activity(session, lead, LeadActivityKind.NOTE, reason=cleaned, actor_id=actor_id)
    await session.flush()
    return row


async def timeline(session: AsyncSession, lead: Lead) -> list[LeadActivity]:
    """Newest first."""
    return list(
        await session.scalars(
            scoped_select(LeadActivity, lead.workspace_id)
            .where(LeadActivity.lead_id == lead.id)
            .order_by(LeadActivity.created_at.desc(), LeadActivity.id.desc())
        )
    )


# --- Automatic hooks (7B) -----------------------------------------------------------------------

SessionFactory = Callable[[], AsyncSession]


def session_factory() -> SessionFactory:
    """Sessions for event hooks. Tests replace this to use their transaction."""
    return get_sessionmaker()


async def _org(
    session: AsyncSession, payload: dict[str, Any]
) -> tuple[uuid.UUID, Organization | None]:
    workspace_id = uuid.UUID(payload["workspace_id"])
    org = await get_scoped(
        session, Organization, uuid.UUID(payload["organization_id"]), workspace_id
    )
    return workspace_id, org


async def ensure_lead(session: AsyncSession, org: Organization) -> Lead | None:
    """The active lead, created at ``discovered`` by the system when missing. None for merged
    organizations."""
    if org.merged_into_id is not None:
        return None
    lead = await active_lead(session, org.workspace_id, org.id)
    if lead is None:
        lead = await create_lead(session, org, actor=SYSTEM)
    return lead


async def on_organization_created(payload: dict[str, Any]) -> None:
    async with session_factory()() as session:
        _, org = await _org(session, payload)
        if org is None or org.merged_into_id is not None:
            return
        if await active_lead(session, org.workspace_id, org.id) is not None:
            return
        try:
            await create_lead(session, org, actor=SYSTEM)
            await session.commit()
        except AppError:
            await session.rollback()


async def _advance(payload: dict[str, Any], path: list[LeadStage], why: str) -> None:
    """Move the lead along ``path`` to its last stage, but only when the lead is on the path
    (it never moves a lead the owner took elsewhere, and never backwards)."""
    async with session_factory()() as session:
        _, org = await _org(session, payload)
        if org is None:
            return
        lead = await ensure_lead(session, org)
        current = parse(lead.stage) if lead is not None else None
        if lead is None or current not in path[:-1]:
            await session.commit()  # a lead created just now is kept
            return
        refs = {
            k: v
            for k, v in payload.items()
            if k.endswith("_id") and k not in ("workspace_id", "organization_id")
        }
        for stage in path[path.index(current) + 1 :]:
            await move_stage(session, lead, stage.value, actor=SYSTEM, data={"why": why, **refs})
        await session.commit()


async def on_research_completed(payload: dict[str, Any]) -> None:
    if payload.get("status") != ResearchStatus.SUCCEEDED.value:
        return
    await _advance(payload, [LeadStage.DISCOVERED, LeadStage.RESEARCHED], "Research completed")


async def on_proposal_approved(payload: dict[str, Any]) -> None:
    # A proposal needs research (6M), so a lead still at Discovered is moved through Researched.
    await _advance(
        payload,
        [LeadStage.DISCOVERED, LeadStage.RESEARCHED, LeadStage.SOLUTION_PREPARED],
        "Proposal approved",
    )


HOOKS = {
    ORGANIZATION_CREATED: on_organization_created,
    RESEARCH_COMPLETED: on_research_completed,
    PROPOSAL_APPROVED: on_proposal_approved,
}


def register_lead_hooks() -> None:
    """Subscribe the hooks (idempotent). Called by the API app and the worker."""
    for event, handler in HOOKS.items():
        dispatcher.subscribe(event, handler)


# --- Backfill (7B) ------------------------------------------------------------------------------


async def backfill(session: AsyncSession, workspace_id: uuid.UUID) -> dict[str, int]:
    """Give every live organization without an active lead one: ``researched`` when it has a
    succeeded research run, else ``discovered``. Safe to re-run. Commits."""
    has_lead = (
        select(Lead.organization_id)
        .where(Lead.workspace_id == workspace_id, Lead.archived_at.is_(None))
        .scalar_subquery()
    )
    orgs = list(
        await session.scalars(
            scoped_select(Organization, workspace_id).where(
                Organization.merged_into_id.is_(None),
                Organization.id.not_in(has_lead),
            )
        )
    )
    researched = set(
        await session.scalars(
            select(OrganizationResearch.organization_id).where(
                OrganizationResearch.workspace_id == workspace_id,
                OrganizationResearch.status == ResearchStatus.SUCCEEDED.value,
            )
        )
    )
    counts = {"created": 0, "researched": 0}
    for org in orgs:
        stage = LeadStage.RESEARCHED if org.id in researched else LeadStage.DISCOVERED
        await create_lead(session, org, stage=stage.value, actor=SYSTEM)
        counts["created"] += 1
        counts["researched"] += stage == LeadStage.RESEARCHED
    await session.commit()
    return counts


# --- Organization merges (2G) -------------------------------------------------------------------


class LeadsMergeHandler:
    """The loser's leads move to the winner with their timelines. When both have an active lead,
    the winner's stays active and the loser's is archived; revert restores both."""

    table = "leads"

    async def merge(self, ctx: MergeContext) -> dict[str, Any]:
        winner_active = await active_lead(ctx.session, ctx.workspace_id, ctx.winner.id)
        rows = list(
            await ctx.session.scalars(
                scoped_select(Lead, ctx.workspace_id).where(Lead.organization_id == ctx.loser.id)
            )
        )
        moved, archived = [], []
        for lead in rows:
            if lead.archived_at is None and winner_active is not None:
                lead.archived_at = now()
                archived.append(str(lead.id))
                activity(
                    ctx.session,
                    lead,
                    LeadActivityKind.ARCHIVED,
                    actor=SYSTEM,
                    reason="Organization merged into one that already had an active lead.",
                    data={"merge_id": str(ctx.merge.id)},
                )
            lead.organization_id = ctx.winner.id
            moved.append(str(lead.id))
            activity(
                ctx.session,
                lead,
                LeadActivityKind.MERGED,
                actor=SYSTEM,
                data={
                    "merge_id": str(ctx.merge.id),
                    "from_organization_id": str(ctx.loser.id),
                    "to_organization_id": str(ctx.winner.id),
                },
            )
        await ctx.session.flush()
        return {"moved": moved, "archived": archived}

    async def revert(self, ctx: MergeContext, data: dict[str, Any]) -> None:
        archived = set(data.get("archived", []))
        for lead_id in data.get("moved", []):
            lead = await get_scoped(ctx.session, Lead, uuid.UUID(lead_id), ctx.workspace_id)
            if lead is None or lead.organization_id != ctx.winner.id:
                continue
            lead.organization_id = ctx.loser.id
            if lead_id in archived:
                lead.archived_at = None
                activity(ctx.session, lead, LeadActivityKind.RESTORED, actor=SYSTEM)
            activity(
                ctx.session,
                lead,
                LeadActivityKind.MERGED,
                actor=SYSTEM,
                reason="Merge reverted.",
                data={"merge_id": str(ctx.merge.id), "to_organization_id": str(ctx.loser.id)},
            )
        await ctx.session.flush()


register_merge_handler(LeadsMergeHandler())
