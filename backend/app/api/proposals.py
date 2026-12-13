"""Proposal API (6K, 6O): read, edit, override guardrail findings and change status.

Proposals are created by the builder's proposal stage (``POST /organizations/{id}/builder/
proposal``). Here, under ``/proposals/{id}``, scoped to the caller's workspace:

* ``PATCH`` edits a draft: a new version, linted again.
* ``POST /overrides`` keeps a flagged passage, with the owner's reason (append-only log).
* ``POST /status`` moves it along draft -> approved -> sent, or to archived. Approval is refused
  while any violation is not overridden.
* ``GET /export?format=html|pdf`` downloads it (6L). Only the proposal's text is exported, never
  the owner-only price band.
"""

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from fastapi.responses import HTMLResponse, Response
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, CurrentWorkspace, audit_action
from app.core.errors import AppError
from app.core.events import PROPOSAL_APPROVED, dispatcher
from app.core.permissions import Authorized
from app.db.session import get_session
from app.models.builder import ProposalStatus, SolutionProposal
from app.models.organization import Organization
from app.schemas.builder import (
    LintRead,
    ProposalEdit,
    ProposalOverride,
    ProposalRead,
    ProposalTransition,
)
from app.services import builder_review as review
from app.services import proposal_export

router = APIRouter(prefix="/proposals", tags=["proposals"], dependencies=Authorized)

Session = Annotated[AsyncSession, Depends(get_session)]


async def read_proposal(session: AsyncSession, row: SolutionProposal) -> ProposalRead:
    lint = await review.proposal_lint(session, row)
    values = {
        name: getattr(row, name) for name in ProposalRead.model_fields if name not in {"lint"}
    }
    values["lint"] = LintRead.model_validate(lint.as_dict())
    return ProposalRead.model_validate(values)


@router.get("/{proposal_id}", response_model=ProposalRead)
async def get_proposal(
    proposal_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> ProposalRead:
    row = await review.get_proposal(session, workspace.id, proposal_id)
    return await read_proposal(session, row)


@router.patch("/{proposal_id}", response_model=ProposalRead)
async def edit_proposal(
    proposal_id: uuid.UUID,
    body: ProposalEdit,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> ProposalRead:
    row = await review.get_proposal(session, workspace.id, proposal_id)
    new = await review.edit_proposal(session, row, body, user)
    await session.commit()
    await session.refresh(new)
    return await read_proposal(session, new)


@router.post("/{proposal_id}/overrides", response_model=ProposalRead)
async def override_violation(
    proposal_id: uuid.UUID,
    body: ProposalOverride,
    request: Request,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> ProposalRead:
    row = await review.get_proposal(session, workspace.id, proposal_id)
    await review.override_violation(session, row, body, user)
    await audit_action(
        request,
        session,
        "proposal.override",
        target_type="proposal",
        target_id=row.id,
        details=body.model_dump(mode="json"),
    )
    await session.commit()
    return await read_proposal(session, row)


@router.post("/{proposal_id}/status", response_model=ProposalRead)
async def change_status(
    proposal_id: uuid.UUID,
    body: ProposalTransition,
    request: Request,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> ProposalRead:
    row = await review.get_proposal(session, workspace.id, proposal_id)
    row = await review.transition_proposal(session, row, body.status, user)
    await audit_action(
        request,
        session,
        "proposal.status",
        target_type="proposal",
        target_id=row.id,
        details={"status": str(body.status)},
    )
    await session.commit()
    await session.refresh(row)
    if row.status == ProposalStatus.APPROVED.value:
        # Leads (7B) move to "Solution prepared" when they are still before it.
        await dispatcher.publish(
            PROPOSAL_APPROVED,
            {
                "workspace_id": str(row.workspace_id),
                "organization_id": str(row.organization_id),
                "proposal_id": str(row.id),
            },
        )
    return await read_proposal(session, row)


@router.get("/{proposal_id}/export")
async def export_proposal(
    proposal_id: uuid.UUID,
    request: Request,
    workspace: CurrentWorkspace,
    session: Session,
    format: Literal["html", "pdf"] = "pdf",
) -> Response:
    row = await review.get_proposal(session, workspace.id, proposal_id)
    organization = await session.get(Organization, row.organization_id)
    try:
        html = await proposal_export.proposal_html(session, row)
        if format == "html":
            await audit_action(
                request,
                session,
                "proposal.export",
                target_type="proposal",
                target_id=row.id,
                details={"format": "html"},
            )
            await session.commit()
            return HTMLResponse(html)
        chromium = proposal_export.find_chromium(request.app.state.settings.pdf_chromium_path)
        pdf = await proposal_export.render_pdf(html, chromium)
    except proposal_export.ExportError as exc:
        raise AppError("export_failed", str(exc), 503) from exc
    name = proposal_export.filename(row, organization.name if organization else "", "pdf")
    await audit_action(
        request,
        session,
        "proposal.export",
        target_type="proposal",
        target_id=row.id,
        details={"format": "pdf"},
    )
    await session.commit()
    return Response(
        pdf,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )
