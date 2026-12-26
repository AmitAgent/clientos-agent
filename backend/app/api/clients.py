"""Clients, projects, billing and support (18A-18G).

* ``POST /leads/{lead_id}/convert``, ``POST /clients/{client_id}/revert``: conversion (18A).
* ``/clients``: list (search, status), profile, timeline, history notes (18B).
* ``/clients/{client_id}/onboarding``: handover to an existing product; fees follow the billing
  permissions.
* ``/clients/{client_id}/feedback``, ``GET /clients/{client_id}/case-study``: feedback with
  publishing permission; the case study holds only permitted feedback (18C).
* ``/clients/{client_id}/projects``, ``/projects``: projects from proposals, requirements,
  milestones, delivered features (18D).
* ``/clients/{client_id}/invoices``, ``/invoices``: billing, ``billing.view`` and
  ``billing.manage`` only (18E).
* ``/clients/{client_id}/tickets``, ``/support/...``: tickets and renewals (18F).
* ``POST /clients/{client_id}/summary``: the Client Success Agent (18G).
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentMember, CurrentUser, CurrentWorkspace
from app.core.config import get_settings
from app.core.errors import AppError
from app.core.permissions import Authorized, Permission, has_permission
from app.db.session import get_session
from app.integrations.embeddings.base import EmbeddingError
from app.integrations.llm.base import LLMError, get_llm_client
from app.integrations.vector.base import VectorStoreError
from app.models.billing import OPEN_INVOICE, Invoice, InvoiceStatus, Payment
from app.models.builder import SolutionProposal
from app.models.client import Client, ClientContact, RelationshipKind
from app.models.client_feedback import ClientFeedback
from app.models.client_onboarding import ClientOnboarding
from app.models.lead import Lead
from app.models.organization_contact import OrganizationContact
from app.models.project import Project, ProjectMilestone, ProjectRequirement
from app.models.support_ticket import ServiceRenewal, SupportTicket, TicketStatus
from app.schemas import clients as s
from app.services import client_memory, clients, onboarding, projects
from app.services.knowledge import knowledge_deps
from app.services.tenancy import get_scoped, scoped_select

router = APIRouter(tags=["clients"], dependencies=Authorized)
Session = Annotated[AsyncSession, Depends(get_session)]


async def _client(session: AsyncSession, workspace_id: uuid.UUID, client_id: uuid.UUID) -> Client:
    row = await get_scoped(session, Client, client_id, workspace_id)
    if row is None:
        raise AppError("client_not_found", "Client not found.", 404)
    return row


async def _project(
    session: AsyncSession, workspace_id: uuid.UUID, project_id: uuid.UUID
) -> Project:
    row = await get_scoped(session, Project, project_id, workspace_id)
    if row is None:
        raise AppError("project_not_found", "Project not found.", 404)
    return row


# --- Conversion and clients (18A, 18B) ---------------------------------------------------------


@router.post("/leads/{lead_id}/convert", response_model=s.ClientRead, status_code=201)
async def convert_lead(
    lead_id: uuid.UUID,
    body: s.ConvertLead,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
) -> Client:
    lead = await get_scoped(session, Lead, lead_id, workspace.id)
    if lead is None:
        raise AppError("lead_not_found", "Lead not found.", 404)
    client = await clients.convert(
        session, lead, user_id=user.id, note=body.note, proposal_id=body.proposal_id
    )
    await session.commit()
    return client


@router.post("/clients/{client_id}/revert", response_model=s.ClientRead)
async def revert_conversion(
    client_id: uuid.UUID,
    body: s.RevertConversion,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
) -> Client:
    client = await _client(session, workspace.id, client_id)
    await clients.revert(session, client, user_id=user.id, reason=body.reason)
    await session.commit()
    return client


@router.get("/clients", response_model=s.ClientPage)
async def list_clients(
    workspace: CurrentWorkspace,
    session: Session,
    q: Annotated[str | None, Query(max_length=200)] = None,
    status: Annotated[str | None, Query(max_length=20)] = None,
    include_reverted: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> s.ClientPage:
    statement = scoped_select(Client, workspace.id)
    if not include_reverted:
        statement = statement.where(Client.reverted_at.is_(None))
    if status:
        statement = statement.where(Client.status == status)
    if q and q.strip():
        like = f"%{q.strip().replace('%', '').replace('_', '')}%"
        statement = statement.where(or_(Client.name.ilike(like), Client.notes.ilike(like)))
    total = await session.scalar(select(func.count()).select_from(statement.subquery())) or 0
    rows = await session.scalars(
        statement.order_by(Client.converted_at.desc()).limit(limit).offset(offset)
    )
    return s.ClientPage(items=[s.ClientRead.model_validate(r) for r in rows], total=int(total))


@router.get("/clients/{client_id}", response_model=s.ClientDetail)
async def read_client(
    client_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> s.ClientDetail:
    client = await _client(session, workspace.id, client_id)
    contacts = (
        await session.execute(
            select(ClientContact, OrganizationContact)
            .join(OrganizationContact, OrganizationContact.id == ClientContact.contact_id)
            .where(ClientContact.client_id == client.id)
            .order_by(ClientContact.is_primary.desc(), OrganizationContact.name)
        )
    ).all()
    today = projects.today()
    return s.ClientDetail(
        **s.ClientRead.model_validate(client).model_dump(),
        contacts=[
            s.ClientContactRead(
                contact_id=c.id,
                name=c.name,
                role=link.role,
                email=c.email,
                phone=c.phone,
                is_primary=link.is_primary,
            )
            for link, c in contacts
        ],
        projects=await session.scalar(select(func.count()).where(Project.client_id == client.id))
        or 0,
        open_tickets=await session.scalar(
            select(func.count()).where(
                SupportTicket.client_id == client.id,
                SupportTicket.status.not_in(
                    [TicketStatus.RESOLVED.value, TicketStatus.CLOSED.value]
                ),
            )
        )
        or 0,
        upcoming_renewals=await session.scalar(
            select(func.count()).where(
                ServiceRenewal.client_id == client.id,
                ServiceRenewal.cancelled_at.is_(None),
                ServiceRenewal.renews_on >= today,
            )
        )
        or 0,
    )


@router.patch("/clients/{client_id}", response_model=s.ClientRead)
async def update_client(
    client_id: uuid.UUID,
    body: s.ClientUpdate,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
) -> Client:
    client = await _client(session, workspace.id, client_id)
    if body.status is not None:
        await clients.set_status(session, client, body.status, user_id=user.id)
    if body.notes is not None:
        client.notes = body.notes
    await session.commit()
    return client


@router.get("/clients/{client_id}/timeline", response_model=list[s.TimelineItem])
async def client_timeline(
    client_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> list[dict[str, Any]]:
    return await clients.timeline(session, await _client(session, workspace.id, client_id))


@router.post("/clients/{client_id}/history", response_model=s.TimelineItem, status_code=201)
async def add_history(
    client_id: uuid.UUID,
    body: s.HistoryNote,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
) -> s.TimelineItem:
    client = await _client(session, workspace.id, client_id)
    projects.require_live(client)
    entry = clients.record(
        session,
        client,
        RelationshipKind(body.kind).value,
        body.summary.strip(),
        user_id=user.id,
        at=body.occurred_at,
    )
    await session.commit()
    return s.TimelineItem(
        kind=f"history.{entry.kind}",
        at=entry.occurred_at,
        title=entry.summary,
        ref_type="history",
        ref_id=entry.id,
    )


# --- Onboarding to an existing product -----------------------------------------------------------


def _onboarding(row: ClientOnboarding, member: CurrentMember) -> s.OnboardingRead:
    return onboarding.read(row, show_fees=has_permission(member.role, Permission.BILLING_VIEW))


@router.get("/clients/{client_id}/onboarding", response_model=s.OnboardingRead | None)
async def read_onboarding(
    client_id: uuid.UUID, workspace: CurrentWorkspace, member: CurrentMember, session: Session
) -> s.OnboardingRead | None:
    """The client's onboarding, or null when it was not started."""
    row = await onboarding.find(session, await _client(session, workspace.id, client_id))
    return _onboarding(row, member) if row else None


@router.post("/clients/{client_id}/onboarding", response_model=s.OnboardingRead, status_code=201)
async def start_onboarding(
    client_id: uuid.UUID,
    body: s.OnboardingStart,
    workspace: CurrentWorkspace,
    member: CurrentMember,
    session: Session,
) -> s.OnboardingRead:
    client = await _client(session, workspace.id, client_id)
    row = await onboarding.start(session, client, body.product_key, user_id=member.user_id)
    await session.commit()
    return _onboarding(row, member)


@router.patch("/clients/{client_id}/onboarding", response_model=s.OnboardingRead)
async def update_onboarding(
    client_id: uuid.UUID,
    body: s.OnboardingUpdate,
    workspace: CurrentWorkspace,
    member: CurrentMember,
    session: Session,
) -> s.OnboardingRead:
    client = await _client(session, workspace.id, client_id)
    row = await onboarding.for_change(session, client)
    changes = body.model_dump(exclude_unset=True)
    await onboarding.update(session, client, row, changes, user_id=member.user_id)
    await session.commit()
    return _onboarding(row, member)


@router.patch("/clients/{client_id}/onboarding/fees", response_model=s.OnboardingRead)
async def update_onboarding_fees(
    client_id: uuid.UUID,
    body: s.OnboardingFees,
    workspace: CurrentWorkspace,
    member: CurrentMember,
    session: Session,
) -> s.OnboardingRead:
    """Replace the agreed fees."""
    client = await _client(session, workspace.id, client_id)
    row = await onboarding.for_change(session, client)
    for field, value in body.model_dump().items():
        setattr(row, field, value)
    await session.commit()
    return _onboarding(row, member)


# --- Feedback (18C) ------------------------------------------------------------------------------


@router.get("/clients/{client_id}/feedback", response_model=list[s.FeedbackRead])
async def list_feedback(
    client_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> list[ClientFeedback]:
    client = await _client(session, workspace.id, client_id)
    return list(
        await session.scalars(
            scoped_select(ClientFeedback, workspace.id)
            .where(ClientFeedback.client_id == client.id)
            .order_by(ClientFeedback.created_at.desc())
        )
    )


@router.post("/clients/{client_id}/feedback", response_model=s.FeedbackRead, status_code=201)
async def add_feedback(
    client_id: uuid.UUID,
    body: s.FeedbackCreate,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
) -> ClientFeedback:
    client = await _client(session, workspace.id, client_id)
    row = ClientFeedback(
        workspace_id=workspace.id,
        client_id=client.id,
        verified_by_id=user.id if body.verified else None,
        **body.model_dump(),
    )
    clients.check_permission_fields(row)
    session.add(row)
    await session.flush()
    if row.kind == "client":
        clients.record(
            session,
            client,
            RelationshipKind.FEEDBACK.value,
            f"Client feedback recorded{f' ({row.rating}/5)' if row.rating else ''}.",
            ref=("feedback", row.id),
            user_id=user.id,
        )
    await session.commit()
    return row


@router.patch("/clients/{client_id}/feedback/{feedback_id}", response_model=s.FeedbackRead)
async def update_feedback(
    client_id: uuid.UUID,
    feedback_id: uuid.UUID,
    body: s.FeedbackUpdate,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
) -> ClientFeedback:
    row = await get_scoped(session, ClientFeedback, feedback_id, workspace.id)
    if row is None or row.client_id != client_id:
        raise AppError("feedback_not_found", "Feedback not found.", 404)
    changes = body.model_dump(exclude_unset=True, exclude={"withdraw_permission"})
    for key, value in changes.items():
        setattr(row, key, value)
    if changes.get("verified"):
        row.verified_by_id = user.id
    if body.withdraw_permission:
        row.publish_permitted = False
        row.permission_withdrawn_at = datetime.now(UTC)
    elif changes.get("publish_permitted"):
        row.permission_withdrawn_at = None
    clients.check_permission_fields(row)
    await session.commit()
    return row


@router.get("/clients/{client_id}/case-study", response_model=s.CaseStudy)
async def case_study(
    client_id: uuid.UUID,
    workspace: CurrentWorkspace,
    session: Session,
    scope: Annotated[str, Query(pattern="^(case_study|website|proposal)$")] = "case_study",
) -> s.CaseStudy:
    """Only verified client feedback with recorded permission for this scope."""
    client = await _client(session, workspace.id, client_id)
    rows = await clients.exportable_feedback(session, client, scope)
    if not rows:
        raise AppError(
            "nothing_permitted",
            "No feedback from this client has permission to be published for this use.",
            409,
        )
    return s.CaseStudy(
        scope=scope,
        feedback_ids=[r.id for r in rows],
        markdown=clients.case_study_markdown(client, rows, date.today()),
    )


# --- Projects (18D) ------------------------------------------------------------------------------


async def _project_detail(session: AsyncSession, project: Project) -> s.ProjectDetail:
    requirements = list(
        await session.scalars(
            scoped_select(ProjectRequirement, project.workspace_id)
            .where(ProjectRequirement.project_id == project.id)
            .order_by(ProjectRequirement.position)
        )
    )
    milestones = list(
        await session.scalars(
            scoped_select(ProjectMilestone, project.workspace_id)
            .where(ProjectMilestone.project_id == project.id)
            .order_by(ProjectMilestone.position)
        )
    )
    delivered = await projects.delivered_features(session, project)
    return s.ProjectDetail(
        **s.ProjectRead.model_validate(project).model_dump(),
        requirements=[s.RequirementRead.model_validate(r) for r in requirements],
        milestones=[s.MilestoneRead.model_validate(m) for m in milestones],
        delivered=[s.RequirementRead.model_validate(r) for r in delivered],
    )


@router.post("/clients/{client_id}/projects", response_model=s.ProjectDetail, status_code=201)
async def create_project(
    client_id: uuid.UUID,
    body: s.ProjectCreate,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
) -> s.ProjectDetail:
    client = await _client(session, workspace.id, client_id)
    if body.proposal_id is not None:
        proposal = await get_scoped(session, SolutionProposal, body.proposal_id, workspace.id)
        if proposal is None:
            raise AppError("proposal_not_found", "Proposal not found.", 404)
        project = await projects.project_from_proposal(
            session, client, proposal, user_id=user.id, name=body.name, start_date=body.start_date
        )
    else:
        projects.require_live(client)
        if not body.name:
            raise AppError("name_required", "Name the project or choose a proposal.", 422)
        project = Project(
            workspace_id=workspace.id,
            client_id=client.id,
            organization_id=client.organization_id,
            name=body.name,
            summary=body.summary or "",
            start_date=body.start_date,
        )
        session.add(project)
        await session.flush()
        clients.record(
            session,
            client,
            RelationshipKind.PROJECT.value,
            f"Project started: {project.name}.",
            ref=("project", project.id),
            user_id=user.id,
        )
    await session.commit()
    return await _project_detail(session, project)


@router.get("/projects", response_model=list[s.ProjectRead])
async def list_projects(
    workspace: CurrentWorkspace,
    session: Session,
    client_id: uuid.UUID | None = None,
    status: Annotated[str | None, Query(max_length=20)] = None,
) -> list[Project]:
    statement = scoped_select(Project, workspace.id)
    if client_id:
        statement = statement.where(Project.client_id == client_id)
    if status:
        statement = statement.where(Project.status == status)
    return list(await session.scalars(statement.order_by(Project.created_at.desc()).limit(200)))


@router.get("/projects/{project_id}", response_model=s.ProjectDetail)
async def read_project(
    project_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> s.ProjectDetail:
    return await _project_detail(session, await _project(session, workspace.id, project_id))


@router.patch("/projects/{project_id}", response_model=s.ProjectDetail)
async def update_project(
    project_id: uuid.UUID, body: s.ProjectUpdate, workspace: CurrentWorkspace, session: Session
) -> s.ProjectDetail:
    project = await _project(session, workspace.id, project_id)
    changes = body.model_dump(exclude_unset=True)
    for key, value in changes.items():
        setattr(project, key, value)
    if changes.get("status") == "delivered" and project.delivered_at is None:
        project.delivered_at = datetime.now(UTC)
        client = await session.get(Client, project.client_id)
        assert client is not None
        clients.record(
            session,
            client,
            RelationshipKind.PROJECT.value,
            f"Project delivered: {project.name}.",
            ref=("project", project.id),
        )
    await session.commit()
    return await _project_detail(session, project)


@router.post(
    "/projects/{project_id}/requirements", response_model=s.RequirementRead, status_code=201
)
async def add_requirement(
    project_id: uuid.UUID, body: s.RequirementCreate, workspace: CurrentWorkspace, session: Session
) -> ProjectRequirement:
    project = await _project(session, workspace.id, project_id)
    position = await session.scalar(
        select(func.coalesce(func.max(ProjectRequirement.position), -1)).where(
            ProjectRequirement.project_id == project.id
        )
    )
    row = ProjectRequirement(
        workspace_id=workspace.id,
        project_id=project.id,
        position=int(position or 0) + 1,
        **body.model_dump(),
    )
    session.add(row)
    await session.commit()
    return row


@router.patch(
    "/projects/{project_id}/requirements/{requirement_id}", response_model=s.RequirementRead
)
async def update_requirement(
    project_id: uuid.UUID,
    requirement_id: uuid.UUID,
    body: s.RequirementUpdate,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
) -> ProjectRequirement:
    project = await _project(session, workspace.id, project_id)
    row = await get_scoped(session, ProjectRequirement, requirement_id, workspace.id)
    if row is None or row.project_id != project.id:
        raise AppError("requirement_not_found", "Requirement not found.", 404)
    changes = body.model_dump(exclude_unset=True, exclude={"status", "actual_days"})
    for key, value in changes.items():
        setattr(row, key, value)
    if body.status is not None and body.status != row.status:
        await projects.set_requirement_status(
            session, project, row, body.status, actual_days=body.actual_days, user_id=user.id
        )
    elif body.actual_days is not None:
        row.actual_days = body.actual_days
    await projects.refresh_actuals(session, project)
    await session.commit()
    return row


@router.post("/projects/{project_id}/milestones", response_model=s.MilestoneRead, status_code=201)
async def add_milestone(
    project_id: uuid.UUID, body: s.MilestoneCreate, workspace: CurrentWorkspace, session: Session
) -> ProjectMilestone:
    project = await _project(session, workspace.id, project_id)
    position = await session.scalar(
        select(func.coalesce(func.max(ProjectMilestone.position), -1)).where(
            ProjectMilestone.project_id == project.id
        )
    )
    row = ProjectMilestone(
        workspace_id=workspace.id,
        project_id=project.id,
        position=int(position or 0) + 1,
        **body.model_dump(),
    )
    session.add(row)
    await session.commit()
    return row


@router.patch("/projects/{project_id}/milestones/{milestone_id}", response_model=s.MilestoneRead)
async def update_milestone(
    project_id: uuid.UUID,
    milestone_id: uuid.UUID,
    body: s.MilestoneUpdate,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
) -> ProjectMilestone:
    project = await _project(session, workspace.id, project_id)
    row = await get_scoped(session, ProjectMilestone, milestone_id, workspace.id)
    if row is None or row.project_id != project.id:
        raise AppError("milestone_not_found", "Milestone not found.", 404)
    for key, value in body.model_dump(exclude_unset=True, exclude={"status"}).items():
        setattr(row, key, value)
    if body.status is not None and body.status != row.status:
        await projects.set_milestone_status(session, project, row, body.status, user_id=user.id)
    await session.commit()
    return row


# --- Billing (18E) -------------------------------------------------------------------------------


async def _invoice_read(session: AsyncSession, invoice: Invoice) -> s.InvoiceRead:
    payments = list(
        await session.scalars(
            select(Payment).where(Payment.invoice_id == invoice.id).order_by(Payment.paid_on)
        )
    )
    client = await session.get(Client, invoice.client_id)
    return s.InvoiceRead(
        **{k: getattr(invoice, k) for k in s.InvoiceRead.model_fields if hasattr(invoice, k)}
        | {
            "paid": sum((p.amount for p in payments), start=0),
            "overdue": invoice.status in OPEN_INVOICE
            and invoice.due_on is not None
            and invoice.due_on < projects.today(),
            "client_name": client.name if client else None,
            "payments": [s.PaymentRead.model_validate(p) for p in payments],
        }
    )


async def _invoice(
    session: AsyncSession, workspace_id: uuid.UUID, invoice_id: uuid.UUID
) -> Invoice:
    row = await get_scoped(session, Invoice, invoice_id, workspace_id)
    if row is None:
        raise AppError("invoice_not_found", "Invoice not found.", 404)
    return row


@router.get("/invoices", response_model=list[s.InvoiceRead])
async def list_invoices(
    workspace: CurrentWorkspace,
    session: Session,
    client_id: uuid.UUID | None = None,
    status: Annotated[str | None, Query(max_length=20)] = None,
) -> list[s.InvoiceRead]:
    statement = scoped_select(Invoice, workspace.id)
    if client_id:
        statement = statement.where(Invoice.client_id == client_id)
    if status:
        statement = statement.where(Invoice.status == status)
    rows = await session.scalars(statement.order_by(Invoice.created_at.desc()).limit(500))
    return [await _invoice_read(session, r) for r in rows]


@router.post("/clients/{client_id}/invoices", response_model=s.InvoiceRead, status_code=201)
async def create_invoice(
    client_id: uuid.UUID,
    body: s.InvoiceCreate,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
) -> s.InvoiceRead:
    client = await _client(session, workspace.id, client_id)
    projects.require_live(client)
    if await session.scalar(
        scoped_select(Invoice, workspace.id).where(Invoice.number == body.number.strip())
    ):
        raise AppError("duplicate_number", f"Invoice {body.number} already exists.", 409)
    if body.project_id is not None:
        project = await _project(session, workspace.id, body.project_id)
        if project.client_id != client.id:
            raise AppError("project_not_found", "Project not found for this client.", 404)
    values = body.model_dump(exclude={"issue"})
    values["number"] = values["number"].strip()
    invoice = Invoice(workspace_id=workspace.id, client_id=client.id, **values)
    if body.issue:
        invoice.status = InvoiceStatus.ISSUED.value
        invoice.issued_on = invoice.issued_on or projects.today()
    session.add(invoice)
    await session.flush()
    clients.record(
        session,
        client,
        RelationshipKind.INVOICE.value,
        f"Invoice {invoice.number} {'issued' if body.issue else 'drafted'}"
        + (f", due {invoice.due_on}" if invoice.due_on else "")
        + ".",
        ref=("invoice", invoice.id),
        user_id=user.id,
    )
    await session.commit()
    return await _invoice_read(session, invoice)


@router.patch("/invoices/{invoice_id}", response_model=s.InvoiceRead)
async def update_invoice(
    invoice_id: uuid.UUID, body: s.InvoiceUpdate, workspace: CurrentWorkspace, session: Session
) -> s.InvoiceRead:
    invoice = await _invoice(session, workspace.id, invoice_id)
    if body.description is not None:
        invoice.description = body.description
    if body.due_on is not None:
        invoice.due_on = body.due_on
        invoice.reminded_at = None  # a new due date earns a new reminder
    if body.action == "issue":
        if invoice.status != InvoiceStatus.DRAFT.value:
            raise AppError("not_draft", "Only a draft invoice can be issued.", 409)
        invoice.status = InvoiceStatus.ISSUED.value
        invoice.issued_on = invoice.issued_on or projects.today()
    elif body.action == "void":
        if invoice.status == InvoiceStatus.PAID.value:
            raise AppError("paid", "A paid invoice cannot be voided.", 409)
        invoice.status = InvoiceStatus.VOID.value
    await session.commit()
    return await _invoice_read(session, invoice)


@router.post("/invoices/{invoice_id}/payments", response_model=s.InvoiceRead, status_code=201)
async def add_payment(
    invoice_id: uuid.UUID,
    body: s.PaymentCreate,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
) -> s.InvoiceRead:
    invoice = await _invoice(session, workspace.id, invoice_id)
    await projects.record_payment(
        session,
        invoice,
        amount=body.amount,
        paid_on=body.paid_on,
        method=body.method,
        reference=body.reference,
        user_id=user.id,
    )
    await session.commit()
    return await _invoice_read(session, invoice)


# --- Support (18F) -------------------------------------------------------------------------------


async def _with_client_name(session: AsyncSession, rows: Any, schema: Any) -> list[Any]:
    names: dict[uuid.UUID, str] = {}
    found = []
    for row in rows:
        if row.client_id not in names:
            client = await session.get(Client, row.client_id)
            names[row.client_id] = client.name if client else ""
        found.append(
            schema.model_validate(row).model_copy(update={"client_name": names[row.client_id]})
        )
    return found


@router.get("/support/tickets", response_model=list[s.TicketRead])
async def list_tickets(
    workspace: CurrentWorkspace,
    session: Session,
    client_id: uuid.UUID | None = None,
    open_only: bool = False,
) -> list[s.TicketRead]:
    statement = scoped_select(SupportTicket, workspace.id)
    if client_id:
        statement = statement.where(SupportTicket.client_id == client_id)
    if open_only:
        statement = statement.where(
            SupportTicket.status.not_in([TicketStatus.RESOLVED.value, TicketStatus.CLOSED.value])
        )
    rows = await session.scalars(statement.order_by(SupportTicket.opened_at.desc()).limit(500))
    return await _with_client_name(session, rows, s.TicketRead)


@router.post("/clients/{client_id}/tickets", response_model=s.TicketRead, status_code=201)
async def create_ticket(
    client_id: uuid.UUID,
    body: s.TicketCreate,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
) -> SupportTicket:
    client = await _client(session, workspace.id, client_id)
    ticket = await projects.open_ticket(session, client, user_id=user.id, **body.model_dump())
    await session.commit()
    return ticket


@router.post("/support/tickets/{ticket_id}/move", response_model=s.TicketRead)
async def move_ticket(
    ticket_id: uuid.UUID,
    body: s.TicketMove,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
) -> SupportTicket:
    ticket = await get_scoped(session, SupportTicket, ticket_id, workspace.id)
    if ticket is None:
        raise AppError("ticket_not_found", "Ticket not found.", 404)
    await projects.move_ticket(
        session, ticket, body.status, resolution=body.resolution, user_id=user.id
    )
    await session.commit()
    return ticket


@router.get("/support/renewals", response_model=list[s.RenewalRead])
async def list_renewals(
    workspace: CurrentWorkspace,
    session: Session,
    client_id: uuid.UUID | None = None,
    include_cancelled: bool = False,
) -> list[s.RenewalRead]:
    statement = scoped_select(ServiceRenewal, workspace.id)
    if client_id:
        statement = statement.where(ServiceRenewal.client_id == client_id)
    if not include_cancelled:
        statement = statement.where(ServiceRenewal.cancelled_at.is_(None))
    rows = await session.scalars(statement.order_by(ServiceRenewal.renews_on).limit(500))
    return await _with_client_name(session, rows, s.RenewalRead)


@router.post("/clients/{client_id}/renewals", response_model=s.RenewalRead, status_code=201)
async def create_renewal(
    client_id: uuid.UUID,
    body: s.RenewalCreate,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
) -> ServiceRenewal:
    client = await _client(session, workspace.id, client_id)
    projects.require_live(client)
    row = ServiceRenewal(workspace_id=workspace.id, client_id=client.id, **body.model_dump())
    session.add(row)
    await session.flush()
    clients.record(
        session,
        client,
        RelationshipKind.RENEWAL.value,
        f"{body.kind.capitalize()} renewal recorded: {body.description}, on {body.renews_on}.",
        ref=("renewal", row.id),
        user_id=user.id,
    )
    await session.commit()
    return row


@router.patch("/support/renewals/{renewal_id}", response_model=s.RenewalRead)
async def update_renewal(
    renewal_id: uuid.UUID, body: s.RenewalUpdate, workspace: CurrentWorkspace, session: Session
) -> ServiceRenewal:
    row = await get_scoped(session, ServiceRenewal, renewal_id, workspace.id)
    if row is None:
        raise AppError("renewal_not_found", "Renewal not found.", 404)
    for key, value in body.model_dump(exclude_unset=True, exclude={"cancel"}).items():
        setattr(row, key, value)
    if body.cancel:
        row.cancelled_at = datetime.now(UTC)
    await session.commit()
    return row


# --- Client memory (18G) -------------------------------------------------------------------------


@router.post("/clients/{client_id}/summary", response_model=s.SummaryRead)
async def summarize_client(
    client_id: uuid.UUID, body: s.SummaryRequest, workspace: CurrentWorkspace, session: Session
) -> s.SummaryRead:
    client = await _client(session, workspace.id, client_id)
    settings = get_settings()
    try:
        llm = get_llm_client(settings)
        deps = knowledge_deps(settings)
    except (LLMError, EmbeddingError, VectorStoreError) as exc:
        raise AppError(
            "not_configured", f"The Client Success Agent is not set up: {exc}", 503
        ) from exc
    try:
        found = await client_memory.client_summary(
            session, client, deps, llm, question=body.question
        )
    except LLMError as exc:
        raise AppError("summary_failed", f"The summary could not be written: {exc}", 502) from exc
    return s.SummaryRead(
        summary=found.summary,
        citations=found.citations,
        suggestions=found.suggestions,
        execution_id=found.execution_id,
    )
