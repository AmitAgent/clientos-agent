"""Workflow review API (6C): list, add, edit and review an organization's workflows.

Under ``/organizations/{org_id}/workflows``, scoped to the caller's workspace. Confirming needs a
note (who confirmed it and how). Workflows the owner adds are ``source=owner``. Rejected workflows
stay listed here (``include_rejected``) but never reach later builder stages.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.builder import get_org
from app.api.deps import CurrentUser, CurrentWorkspace
from app.core.permissions import Authorized
from app.db.session import get_session
from app.models.builder import OrganizationWorkflow
from app.schemas.builder import WorkflowCreate, WorkflowRead, WorkflowUpdate
from app.services import builder_review as review
from app.services.builder import current_workflows

router = APIRouter(
    prefix="/organizations/{org_id}/workflows", tags=["workflows"], dependencies=Authorized
)

Session = Annotated[AsyncSession, Depends(get_session)]


def read_workflow(row: OrganizationWorkflow) -> WorkflowRead:
    return WorkflowRead.model_validate(row, from_attributes=True)


@router.get("", response_model=list[WorkflowRead])
async def list_workflows(
    org_id: uuid.UUID,
    workspace: CurrentWorkspace,
    session: Session,
    include_rejected: bool = True,
) -> list[WorkflowRead]:
    """Current versions, by department and name."""
    org = await get_org(session, workspace, org_id)
    rows = await current_workflows(session, org, include_rejected=include_rejected)
    return [read_workflow(r) for r in rows]


@router.post("", response_model=WorkflowRead, status_code=201)
async def add_workflow(
    org_id: uuid.UUID,
    body: WorkflowCreate,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> WorkflowRead:
    """Add a workflow the agent missed. With a ``note`` (how the owner knows) it starts
    confirmed; without one it is a hypothesis."""
    org = await get_org(session, workspace, org_id)
    row = await review.add_workflow(session, org, body, user)
    await session.commit()
    await session.refresh(row)
    return read_workflow(row)


@router.get("/{workflow_id}", response_model=WorkflowRead)
async def get_workflow(
    org_id: uuid.UUID, workflow_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> WorkflowRead:
    org = await get_org(session, workspace, org_id)
    return read_workflow(await review.get_workflow(session, org, workflow_id))


@router.get("/{workflow_id}/history", response_model=list[WorkflowRead])
async def workflow_history(
    org_id: uuid.UUID, workflow_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> list[WorkflowRead]:
    """Every version of the workflow, newest first."""
    org = await get_org(session, workspace, org_id)
    row = await review.get_workflow(session, org, workflow_id)
    return [read_workflow(r) for r in await review.workflow_history(session, org, row)]


@router.patch("/{workflow_id}", response_model=WorkflowRead)
async def update_workflow(
    org_id: uuid.UUID,
    workflow_id: uuid.UUID,
    body: WorkflowUpdate,
    user: CurrentUser,
    workspace: CurrentWorkspace,
    session: Session,
) -> WorkflowRead:
    """Confirm (``note`` required), reject or reopen, and/or edit the content. An edit creates a
    new version; the response is the current version."""
    org = await get_org(session, workspace, org_id)
    row = await review.get_workflow(session, org, workflow_id)
    row = await review.update_workflow(session, row, body, user)
    await session.commit()
    await session.refresh(row)
    return read_workflow(row)
