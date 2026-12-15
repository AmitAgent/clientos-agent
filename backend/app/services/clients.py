"""Clients (18A-18C, 18H): conversion, the relationship history, the client timeline, feedback.

``convert`` turns a lead that reached Interested, Human intervention or Demo scheduled into a
client: one ``Client`` row pointing at the organization and the lead, every contact linked, a
``converted`` history entry, and the lead moved to Converted. Nothing is copied or moved, so the
lead's activities, the conversation, proposals and demos stay where they were and the timeline
(``timeline``) reads them in place. ``revert`` undoes it by record: the client is marked
reverted (kept, with the reason) and the lead returns to the stage it was converted from.

``active_client`` is what the rest of the system asks to treat clients differently (18H): the
conversation graph routes their messages to the client-success branch, and acquisition campaigns
skip them.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.builder import ProposalStatus, SolutionProposal
from app.models.client import (
    Client,
    ClientContact,
    ClientRelationshipEntry,
    ClientStatus,
    RelationshipKind,
)
from app.models.client_feedback import PUBLISH_SCOPES, ClientFeedback, FeedbackKind
from app.models.communication import CommunicationLog
from app.models.demo import Demo
from app.models.lead import Lead, LeadActivity, LeadActivityKind
from app.models.organization import Organization
from app.models.organization_contact import OrganizationContact
from app.models.project import Project
from app.models.support_ticket import SupportTicket
from app.services import leads
from app.services.lead_stages import LeadStage
from app.services.merge import (
    MergeContext,
    MoveRowsMergeHandler,
    register_merge_handler,
)
from app.services.tenancy import get_scoped, scoped_select

CONVERTIBLE = {
    LeadStage.INTERESTED.value,
    LeadStage.HUMAN_INTERVENTION.value,
    LeadStage.DEMO_SCHEDULED.value,
}
LIVE = (ClientStatus.ACTIVE.value, ClientStatus.PAUSED.value)


def now() -> datetime:
    return datetime.now(UTC)


async def active_client(
    session: AsyncSession, workspace_id: uuid.UUID, organization_id: uuid.UUID
) -> Client | None:
    """The organization's client when it is active or paused (not former, not reverted)."""
    return await session.scalar(
        scoped_select(Client, workspace_id).where(
            Client.organization_id == organization_id,
            Client.reverted_at.is_(None),
            Client.status.in_(LIVE),
        )
    )


async def live_client(
    session: AsyncSession, workspace_id: uuid.UUID, organization_id: uuid.UUID
) -> Client | None:
    return await session.scalar(
        scoped_select(Client, workspace_id).where(
            Client.organization_id == organization_id, Client.reverted_at.is_(None)
        )
    )


def record(
    session: AsyncSession,
    client: Client,
    kind: str,
    summary: str,
    *,
    ref: tuple[str, uuid.UUID] | None = None,
    user_id: uuid.UUID | None = None,
    at: datetime | None = None,
    data: dict[str, Any] | None = None,
) -> ClientRelationshipEntry:
    """Add one entry to the relationship history. The caller flushes."""
    entry = ClientRelationshipEntry(
        workspace_id=client.workspace_id,
        client_id=client.id,
        kind=kind,
        summary=summary[:2000],
        occurred_at=at or now(),
        ref_type=ref[0] if ref else None,
        ref_id=ref[1] if ref else None,
        created_by_id=user_id,
        data=data or {},
    )
    session.add(entry)
    return entry


async def convert(
    session: AsyncSession,
    lead: Lead,
    *,
    user_id: uuid.UUID | None,
    note: str | None = None,
    proposal_id: uuid.UUID | None = None,
) -> Client:
    """Convert the lead's organization into a client (see the module notes). Flushes."""
    if lead.archived_at is not None:
        raise AppError("lead_archived", "This lead is archived.", 409)
    if lead.stage not in CONVERTIBLE:
        raise AppError(
            "not_convertible",
            "Only a lead that is Interested, with the owner, or with a demo scheduled can be "
            f"converted; this one is {lead.stage}.",
            409,
        )
    org = await session.get(Organization, lead.organization_id)
    assert org is not None
    if org.merged_into_id is not None:
        raise AppError("organization_merged", "The organization was merged into another.", 409)
    if await live_client(session, lead.workspace_id, org.id) is not None:
        raise AppError("already_client", f"{org.name} is already a client.", 409)
    proposal = None
    if proposal_id is not None:
        proposal = await get_scoped(session, SolutionProposal, proposal_id, lead.workspace_id)
        if proposal is None or proposal.organization_id != org.id:
            raise AppError("proposal_not_found", "Proposal not found for this organization.", 404)
    else:
        proposal = await session.scalar(
            scoped_select(SolutionProposal, lead.workspace_id)
            .where(
                SolutionProposal.organization_id == org.id,
                SolutionProposal.is_current.is_(True),
                SolutionProposal.status.in_(
                    [ProposalStatus.APPROVED.value, ProposalStatus.SENT.value]
                ),
            )
            .order_by(SolutionProposal.version.desc())
        )
    when = now()
    client = Client(
        workspace_id=lead.workspace_id,
        organization_id=org.id,
        lead_id=lead.id,
        name=org.name,
        converted_at=when,
        converted_by_id=user_id,
        converted_from_stage=lead.stage,
        proposal_id=proposal.id if proposal else None,
        notes=(note or "").strip(),
    )
    session.add(client)
    await session.flush()
    contacts = list(
        await session.scalars(
            scoped_select(OrganizationContact, lead.workspace_id)
            .where(
                OrganizationContact.organization_id == org.id,
                OrganizationContact.erased_at.is_(None),
            )
            .order_by(OrganizationContact.is_decision_maker.desc(), OrganizationContact.created_at)
        )
    )
    for position, contact in enumerate(contacts):
        session.add(
            ClientContact(
                workspace_id=lead.workspace_id,
                client_id=client.id,
                contact_id=contact.id,
                role="primary" if position == 0 else "stakeholder",
                is_primary=position == 0,
            )
        )
    record(
        session,
        client,
        RelationshipKind.CONVERTED.value,
        f"{org.name} became a client" + (f": {note.strip()}" if note and note.strip() else "."),
        ref=("lead", lead.id),
        user_id=user_id,
        at=when,
        data={"from_stage": lead.stage, "proposal_id": str(proposal.id) if proposal else None},
    )
    await leads.move_stage(
        session,
        lead,
        LeadStage.CONVERTED.value,
        note,
        actor_id=user_id,
        data={"client_id": str(client.id)},
    )
    await session.flush()
    return client


async def revert(
    session: AsyncSession, client: Client, *, user_id: uuid.UUID | None, reason: str
) -> Client:
    """Undo a conversion by record. Flushes."""
    cleaned = reason.strip()
    if len(cleaned) < 5:
        raise AppError("reason_required", "Give a reason (at least 5 characters).", 422)
    if client.reverted_at is not None:
        raise AppError("already_reverted", "This conversion was already reverted.", 409)
    lead = await session.get(Lead, client.lead_id) if client.lead_id else None
    when = now()
    client.reverted_at = when
    client.revert_reason = cleaned
    client.status = ClientStatus.REVERTED.value
    record(
        session,
        client,
        RelationshipKind.REVERTED.value,
        f"Conversion reverted: {cleaned}",
        ref=("lead", lead.id) if lead else None,
        user_id=user_id,
        at=when,
    )
    if lead is not None and lead.stage == LeadStage.CONVERTED.value:
        # The stage matrix has no way out of Converted; undoing a conversion is the one exception,
        # recorded as its own activity.
        target = client.converted_from_stage or LeadStage.INTERESTED.value
        previous = lead.stage
        lead.stage = target
        lead.stage_reason = f"Conversion reverted: {cleaned}"
        lead.stage_changed_at = when
        leads.activity(
            session,
            lead,
            LeadActivityKind.STAGE_CHANGED,
            from_stage=previous,
            to_stage=target,
            reason=lead.stage_reason,
            actor_id=user_id,
            data={"client_id": str(client.id), "reverted": True},
        )
    await session.flush()
    return client


async def set_status(
    session: AsyncSession, client: Client, status: str, *, user_id: uuid.UUID | None
) -> Client:
    if client.reverted_at is not None:
        raise AppError("reverted", "This conversion was reverted.", 409)
    if status not in (ClientStatus.ACTIVE.value, ClientStatus.PAUSED.value, "former"):
        raise AppError("invalid_status", f"Unknown client status {status}.", 422)
    if status != client.status:
        record(
            session,
            client,
            RelationshipKind.NOTE.value,
            f"Status changed from {client.status} to {status}.",
            user_id=user_id,
        )
        client.status = status
    await session.flush()
    return client


# --- Timeline (18B) ------------------------------------------------------------------------------


async def timeline(
    session: AsyncSession, client: Client, *, limit: int = 300
) -> list[dict[str, Any]]:
    """Everything that happened with this client, newest first: the lead's activities and the
    messages from before the conversion, proposals, demos, and the relationship history, projects
    and tickets since."""
    ws, org_id = client.workspace_id, client.organization_id
    items: list[dict[str, Any]] = []

    def add(kind: str, at: datetime | None, title: str, ref: tuple[str, uuid.UUID], **extra: Any):
        if at is not None:
            items.append(
                {
                    "kind": kind,
                    "at": at,
                    "title": title,
                    "ref_type": ref[0],
                    "ref_id": ref[1],
                    **extra,
                }
            )

    for entry in await session.scalars(
        scoped_select(ClientRelationshipEntry, ws).where(
            ClientRelationshipEntry.client_id == client.id
        )
    ):
        add(
            f"history.{entry.kind}",
            entry.occurred_at,
            entry.summary,
            (entry.ref_type or "history", entry.ref_id or entry.id),
        )
    lead_ids = list(
        await session.scalars(
            select(Lead.id).where(Lead.workspace_id == ws, Lead.organization_id == org_id)
        )
    )
    if lead_ids:
        for activity in await session.scalars(
            select(LeadActivity).where(
                LeadActivity.workspace_id == ws, LeadActivity.lead_id.in_(lead_ids)
            )
        ):
            title = (
                f"Lead moved from {activity.from_stage} to {activity.to_stage}"
                if activity.kind == LeadActivityKind.STAGE_CHANGED
                else f"Lead {activity.kind.replace('_', ' ')}"
            )
            add("lead", activity.created_at, title, ("lead_activity", activity.id))
    for log in await session.scalars(
        scoped_select(CommunicationLog, ws).where(CommunicationLog.organization_id == org_id)
    ):
        text = (log.subject or log.body or "").strip().replace("\n", " ")
        add(
            "message",
            log.occurred_at,
            f"{log.direction.capitalize()} {log.channel}: {text[:140]}",
            ("communication_log", log.id),
            channel=log.channel,
            direction=log.direction,
        )
    for proposal in await session.scalars(
        scoped_select(SolutionProposal, ws).where(SolutionProposal.organization_id == org_id)
    ):
        add(
            "proposal",
            proposal.created_at,
            f"Proposal v{proposal.version}: {proposal.title} ({proposal.status})",
            ("proposal", proposal.id),
        )
    for demo in await session.scalars(
        scoped_select(Demo, ws).where(Demo.organization_id == org_id)
    ):
        add(
            "demo",
            demo.scheduled_at,
            f"Demo ({demo.status})",
            ("demo", demo.id),
        )
    for project in await session.scalars(
        scoped_select(Project, ws).where(Project.client_id == client.id)
    ):
        add("project", project.created_at, f"Project: {project.name}", ("project", project.id))
    for ticket in await session.scalars(
        scoped_select(SupportTicket, ws).where(SupportTicket.client_id == client.id)
    ):
        add(
            "ticket",
            ticket.opened_at,
            f"Ticket: {ticket.title} ({ticket.status})",
            ("ticket", ticket.id),
        )
    items.sort(key=lambda i: i["at"], reverse=True)
    return items[:limit]


# --- Feedback (18C) ------------------------------------------------------------------------------


def check_permission_fields(row: ClientFeedback) -> None:
    if row.publish_permitted:
        if row.kind != FeedbackKind.CLIENT.value:
            raise AppError(
                "internal_never_published", "An internal assessment can never be published.", 422
            )
        if not row.verified:
            raise AppError(
                "unverified",
                "Verify where the feedback came from before recording permission.",
                422,
            )
        if row.publish_scope not in PUBLISH_SCOPES or row.permission_date is None:
            raise AppError(
                "permission_incomplete",
                "Permission needs its scope and the date it was given.",
                422,
            )
        if not (row.permission_by or "").strip():
            raise AppError("permission_incomplete", "Record who gave the permission.", 422)


async def exportable_feedback(
    session: AsyncSession, client: Client, scope: str
) -> list[ClientFeedback]:
    """Only verified client feedback with permission for this scope, never internal notes."""
    rows = await session.scalars(
        scoped_select(ClientFeedback, client.workspace_id)
        .where(ClientFeedback.client_id == client.id)
        .order_by(ClientFeedback.created_at)
    )
    return [r for r in rows if r.may_publish(scope)]


def case_study_markdown(client: Client, rows: list[ClientFeedback], on: date) -> str:
    lines = [f"# {client.name}: what the client said", ""]
    for row in rows:
        who = ", ".join(x for x in (row.author_name, row.author_role) if x) or "The client"
        stars = f" ({row.rating}/5)" if row.rating else ""
        lines += [f"> {row.body.strip()}", ">", f"> {who}{stars}", ""]
        lines.append(
            f"_Permission given by {row.permission_by} on {row.permission_date} for "
            f"{row.publish_scope}._"
        )
        lines.append("")
    lines.append(f"Exported {on.isoformat()}.")
    return "\n".join(lines)


# --- Merges ---------------------------------------------------------------------------------------


class ClientsMergeHandler:
    """The loser's clients follow the organization. When both organizations are live clients the
    loser's is reverted (kept for the record, its projects and history still reachable by id)
    and restored on revert."""

    table = "clients"

    async def merge(self, ctx: MergeContext) -> dict[str, Any]:
        winner_live = await live_client(ctx.session, ctx.workspace_id, ctx.winner.id)
        moved, closed = [], []
        for row in await ctx.session.scalars(
            scoped_select(Client, ctx.workspace_id).where(Client.organization_id == ctx.loser.id)
        ):
            if row.reverted_at is None and winner_live is not None:
                row.reverted_at = now()
                row.revert_reason = f"Organization merged into {ctx.winner.name}."
                closed.append({"id": str(row.id), "status": row.status})
                row.status = ClientStatus.REVERTED.value
            row.organization_id = ctx.winner.id
            moved.append(str(row.id))
        await ctx.session.flush()
        return {"moved": moved, "closed": closed}

    async def revert(self, ctx: MergeContext, data: dict[str, Any]) -> None:
        for row_id in data.get("moved", []):
            row = await get_scoped(ctx.session, Client, uuid.UUID(row_id), ctx.workspace_id)
            if row is not None and row.organization_id == ctx.winner.id:
                row.organization_id = ctx.loser.id
        for item in data.get("closed", []):
            row = await get_scoped(ctx.session, Client, uuid.UUID(item["id"]), ctx.workspace_id)
            if row is not None:
                row.reverted_at = None
                row.revert_reason = None
                row.status = item["status"]
        await ctx.session.flush()


register_merge_handler(ClientsMergeHandler())
register_merge_handler(MoveRowsMergeHandler(Project))
