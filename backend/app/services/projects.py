"""Projects (18D), invoices (18E) and support (18F) for clients.

``project_from_proposal`` turns an approved or sent proposal into a project: the blueprint's
modules become requirements (with the estimate's person-days for each module, integration and
trigger), the delivery phases become milestones, and the estimate's base becomes the project
estimate. Every change worth remembering is written to the client's relationship history, which
the client memory (18G) indexes.

Billing is recorded by hand. ``remind_overdue`` (worker cron, daily) notifies owners and admins
once per invoice when it passes its due date unpaid; ``remind_renewals`` notifies them
``RENEWAL_NOTICE_DAYS`` before each renewal, once per renewal date.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.billing import OPEN_INVOICE, Invoice, InvoiceStatus, Payment
from app.models.builder import (
    ImpactEstimate,
    ProposalStatus,
    SoftwareBlueprint,
    SolutionProposal,
)
from app.models.client import Client, RelationshipKind
from app.models.project import (
    MilestoneStatus,
    Project,
    ProjectMilestone,
    ProjectRequirement,
    ProjectStatus,
    RequirementStatus,
)
from app.models.support_ticket import TICKET_MOVES, ServiceRenewal, SupportTicket, TicketStatus
from app.models.workspace import WorkspaceMember
from app.services import clients, notify
from app.services.tenancy import get_scoped, scoped_select

RENEWAL_NOTICE_DAYS = 14
BILLING_ROLES = ("owner", "admin")


def now() -> datetime:
    return datetime.now(UTC)


def today() -> date:
    return now().date()


def require_live(client: Client) -> None:
    if client.reverted_at is not None:
        raise AppError("client_reverted", "This conversion was reverted.", 409)


# --- Projects (18D) ------------------------------------------------------------------------------


def _effort_by_name(estimate: ImpactEstimate | None) -> dict[str, float]:
    if estimate is None:
        return {}
    found: dict[str, float] = {}
    for item in (estimate.build_effort or {}).get("items", []):
        days = (item.get("person_days") or {}).get("base")
        if item.get("name") and isinstance(days, (int, float)):
            found[str(item["name"]).strip().lower()] = float(days)
    return found


async def project_from_proposal(
    session: AsyncSession,
    client: Client,
    proposal: SolutionProposal,
    *,
    user_id: uuid.UUID | None,
    name: str | None = None,
    start_date: date | None = None,
) -> Project:
    """See the module notes. Flushes."""
    require_live(client)
    if proposal.organization_id != client.organization_id:
        raise AppError("proposal_not_found", "The proposal is for another organization.", 404)
    if proposal.status not in (ProposalStatus.APPROVED.value, ProposalStatus.SENT.value):
        raise AppError(
            "proposal_not_approved", "Only an approved or sent proposal can start a project.", 409
        )
    blueprint = (
        await session.get(SoftwareBlueprint, proposal.blueprint_id)
        if proposal.blueprint_id
        else None
    )
    estimate = (
        await session.get(ImpactEstimate, proposal.estimate_id) if proposal.estimate_id else None
    )
    content: dict[str, Any] = blueprint.content if blueprint else {}
    effort = _effort_by_name(estimate)
    base = (estimate.build_effort or {}).get("base") if estimate else None
    project = Project(
        workspace_id=client.workspace_id,
        client_id=client.id,
        organization_id=client.organization_id,
        proposal_id=proposal.id,
        blueprint_id=blueprint.id if blueprint else None,
        name=(name or proposal.title)[:200],
        summary=str(content.get("summary", ""))[:4000],
        status=ProjectStatus.PLANNED.value,
        estimate_days=float(base) if isinstance(base, (int, float)) else None,
        start_date=start_date,
    )
    session.add(project)
    await session.flush()
    position = 0
    for kind, key, detail_key in (
        ("module", "modules", "purpose"),
        ("integration", "integrations", "purpose"),
        ("automation", "automation_triggers", "action"),
    ):
        for item in content.get(key, []) or []:
            title = str(item.get("name", "")).strip()
            if not title:
                continue
            session.add(
                ProjectRequirement(
                    workspace_id=client.workspace_id,
                    project_id=project.id,
                    position=position,
                    title=title[:200],
                    detail=str(item.get(detail_key) or item.get("description") or "")[:4000],
                    source=f"blueprint:{kind}",
                    estimate_days=effort.get(title.lower()),
                )
            )
            position += 1
    for index, phase in enumerate(content.get("delivery_phases", []) or []):
        modules = ", ".join(str(m) for m in phase.get("modules", []))
        session.add(
            ProjectMilestone(
                workspace_id=client.workspace_id,
                project_id=project.id,
                position=index,
                title=str(phase.get("name", f"Phase {index + 1}"))[:200],
                goal=(str(phase.get("goal", "")) + (f" Modules: {modules}." if modules else ""))[
                    :4000
                ],
            )
        )
    clients.record(
        session,
        client,
        RelationshipKind.PROJECT.value,
        f"Project started from proposal v{proposal.version}: {project.name}.",
        ref=("project", project.id),
        user_id=user_id,
    )
    await session.flush()
    return project


async def set_requirement_status(
    session: AsyncSession,
    project: Project,
    requirement: ProjectRequirement,
    status: str,
    *,
    actual_days: float | None = None,
    user_id: uuid.UUID | None = None,
) -> ProjectRequirement:
    RequirementStatus(status)
    requirement.status = status
    if actual_days is not None:
        requirement.actual_days = actual_days
    requirement.delivered_at = now() if status == RequirementStatus.DELIVERED.value else None
    if status == RequirementStatus.DELIVERED.value:
        client = await session.get(Client, project.client_id)
        assert client is not None
        clients.record(
            session,
            client,
            RelationshipKind.PROJECT.value,
            f"Delivered in {project.name}: {requirement.title}.",
            ref=("project", project.id),
            user_id=user_id,
        )
    await session.flush()
    return requirement


async def set_milestone_status(
    session: AsyncSession,
    project: Project,
    milestone: ProjectMilestone,
    status: str,
    *,
    user_id: uuid.UUID | None = None,
) -> ProjectMilestone:
    MilestoneStatus(status)
    milestone.status = status
    milestone.completed_at = now() if status == MilestoneStatus.DONE.value else None
    if status == MilestoneStatus.DONE.value:
        client = await session.get(Client, project.client_id)
        assert client is not None
        clients.record(
            session,
            client,
            RelationshipKind.MILESTONE.value,
            f"Milestone done in {project.name}: {milestone.title}.",
            ref=("project", project.id),
            user_id=user_id,
        )
    await session.flush()
    return milestone


async def delivered_features(session: AsyncSession, project: Project) -> list[ProjectRequirement]:
    return list(
        await session.scalars(
            scoped_select(ProjectRequirement, project.workspace_id)
            .where(
                ProjectRequirement.project_id == project.id,
                ProjectRequirement.status == RequirementStatus.DELIVERED.value,
            )
            .order_by(ProjectRequirement.delivered_at, ProjectRequirement.position)
        )
    )


async def refresh_actuals(session: AsyncSession, project: Project) -> None:
    """The project's actual days: the sum of its requirements' actual days, when any are set."""
    total = await session.scalar(
        select(func.sum(ProjectRequirement.actual_days)).where(
            ProjectRequirement.project_id == project.id
        )
    )
    if total is not None:
        project.actual_days = float(total)
    await session.flush()


# --- Billing (18E) -------------------------------------------------------------------------------


async def paid_total(session: AsyncSession, invoice: Invoice) -> Decimal:
    total = await session.scalar(
        select(func.coalesce(func.sum(Payment.amount), 0)).where(Payment.invoice_id == invoice.id)
    )
    return Decimal(total or 0)


async def record_payment(
    session: AsyncSession,
    invoice: Invoice,
    *,
    amount: Decimal,
    paid_on: date,
    method: str,
    reference: str | None,
    user_id: uuid.UUID | None,
) -> Payment:
    if invoice.status in (InvoiceStatus.VOID.value, InvoiceStatus.DRAFT.value):
        raise AppError("invoice_not_open", f"The invoice is {invoice.status}.", 409)
    if amount <= 0:
        raise AppError("invalid_amount", "The amount must be more than zero.", 422)
    already = await paid_total(session, invoice)
    if already + amount > invoice.amount:
        raise AppError(
            "overpaid",
            f"That is more than the {invoice.amount - already} {invoice.currency} still due.",
            422,
        )
    payment = Payment(
        workspace_id=invoice.workspace_id,
        invoice_id=invoice.id,
        amount=amount,
        paid_on=paid_on,
        method=method,
        reference=reference,
    )
    session.add(payment)
    settled = already + amount >= invoice.amount
    invoice.status = InvoiceStatus.PAID.value if settled else InvoiceStatus.PARTLY_PAID.value
    invoice.paid_on = paid_on if settled else None
    client = await session.get(Client, invoice.client_id)
    assert client is not None
    clients.record(
        session,
        client,
        RelationshipKind.PAYMENT.value,
        f"Payment recorded for invoice {invoice.number}"
        + (" (paid in full)." if settled else " (part payment)."),
        ref=("invoice", invoice.id),
        user_id=user_id,
    )
    await session.flush()
    return payment


async def billing_people(session: AsyncSession, workspace_id: uuid.UUID) -> list[uuid.UUID]:
    return list(
        await session.scalars(
            select(WorkspaceMember.user_id).where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.role.in_(BILLING_ROLES),
            )
        )
    )


async def remind_overdue(session: AsyncSession, *, on: date | None = None) -> int:
    """Notify owners and admins once for each issued invoice past its due date. Commits."""
    day = on or today()
    rows = list(
        await session.scalars(
            select(Invoice).where(
                Invoice.status.in_(OPEN_INVOICE),
                Invoice.due_on.is_not(None),
                Invoice.due_on < day,
                Invoice.reminded_at.is_(None),
            )
        )
    )
    for invoice in rows:
        client = await session.get(Client, invoice.client_id)
        assert client is not None
        still_due = invoice.amount - await paid_total(session, invoice)
        await notify.notify(
            session,
            invoice.workspace_id,
            kind="invoice_overdue",
            title=f"Invoice {invoice.number} to {client.name} is overdue",
            body=(
                f"{still_due} {invoice.currency} was due on {invoice.due_on}. Follow up with "
                "the client, or record the payment if it arrived."
            ),
            link=f"/clients/{client.id}?tab=billing",
            urgency="high",
            organization_id=client.organization_id,
            user_ids=await billing_people(session, invoice.workspace_id),
            data={"invoice_id": str(invoice.id)},
        )
        invoice.reminded_at = now()
    await session.commit()
    await notify.flush_pending(session)
    return len(rows)


# --- Support (18F) -------------------------------------------------------------------------------


async def open_ticket(
    session: AsyncSession,
    client: Client,
    *,
    title: str,
    body: str = "",
    priority: str = "normal",
    project_id: uuid.UUID | None = None,
    communication_log_id: uuid.UUID | None = None,
    user_id: uuid.UUID | None = None,
) -> SupportTicket:
    require_live(client)
    if project_id is not None:
        project = await get_scoped(session, Project, project_id, client.workspace_id)
        if project is None or project.client_id != client.id:
            raise AppError("project_not_found", "Project not found for this client.", 404)
    ticket = SupportTicket(
        workspace_id=client.workspace_id,
        client_id=client.id,
        project_id=project_id,
        communication_log_id=communication_log_id,
        title=title[:200],
        body=body,
        priority=priority,
        opened_at=now(),
    )
    session.add(ticket)
    await session.flush()
    clients.record(
        session,
        client,
        RelationshipKind.TICKET.value,
        f"Support ticket opened: {ticket.title}.",
        ref=("ticket", ticket.id),
        user_id=user_id,
    )
    await session.flush()
    return ticket


async def move_ticket(
    session: AsyncSession,
    ticket: SupportTicket,
    status: str,
    *,
    resolution: str | None = None,
    user_id: uuid.UUID | None = None,
) -> SupportTicket:
    if status not in TICKET_MOVES.get(ticket.status, set()):
        raise AppError(
            "illegal_transition", f"A ticket cannot move from {ticket.status} to {status}.", 422
        )
    if status == TicketStatus.RESOLVED.value and not (resolution or ticket.resolution):
        raise AppError("resolution_required", "Say how it was resolved.", 422)
    ticket.status = status
    when = now()
    if resolution:
        ticket.resolution = resolution
    if status == TicketStatus.RESOLVED.value:
        ticket.resolved_at = when
    elif status == TicketStatus.CLOSED.value:
        ticket.closed_at = when
    elif status == TicketStatus.OPEN.value:
        ticket.resolved_at = ticket.closed_at = None
    client = await session.get(Client, ticket.client_id)
    assert client is not None
    summary = f"Ticket {ticket.title}: {status.replace('_', ' ')}"
    if status == TicketStatus.RESOLVED.value:
        summary += f". Resolution: {ticket.resolution}"
    clients.record(
        session,
        client,
        RelationshipKind.TICKET.value,
        summary,
        ref=("ticket", ticket.id),
        user_id=user_id,
    )
    await session.flush()
    return ticket


async def remind_renewals(session: AsyncSession, *, on: date | None = None) -> int:
    """Notify owners and admins of each renewal within RENEWAL_NOTICE_DAYS, once per renewal
    date. Commits."""
    day = on or today()
    rows = list(
        await session.scalars(
            select(ServiceRenewal).where(
                ServiceRenewal.cancelled_at.is_(None),
                ServiceRenewal.renews_on >= day,
                ServiceRenewal.renews_on <= day + timedelta(days=RENEWAL_NOTICE_DAYS),
            )
        )
    )
    sent = 0
    for renewal in rows:
        if renewal.notified_for == renewal.renews_on:
            continue
        client = await session.get(Client, renewal.client_id)
        if client is None or client.reverted_at is not None:
            continue
        days = (renewal.renews_on - day).days
        await notify.notify(
            session,
            renewal.workspace_id,
            kind="renewal_due",
            title=f"{renewal.kind.capitalize()} renewal for {client.name} in {days} days",
            body=f"{renewal.description} renews on {renewal.renews_on}.",
            link=f"/clients/{client.id}?tab=support",
            organization_id=client.organization_id,
            user_ids=await billing_people(session, renewal.workspace_id),
            data={"renewal_id": str(renewal.id)},
        )
        renewal.notified_for = renewal.renews_on
        clients.record(
            session,
            client,
            RelationshipKind.RENEWAL.value,
            f"Renewal reminder: {renewal.description} on {renewal.renews_on}.",
            ref=("renewal", renewal.id),
        )
        sent += 1
    await session.commit()
    await notify.flush_pending(session)
    return sent
