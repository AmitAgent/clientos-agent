"""Human-assisted tasks (10C): messages the owner sends by hand.

* ``GET /tasks?status=open``: newest first.
* ``POST /tasks/{id}/done``: you sent it; it is recorded as a sent message (provider ``manual``),
  the draft and campaign target become sent, and the lead moves to Contacted.
* ``POST /tasks/{id}/dismiss``: not sending it; the draft is approved again.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, CurrentWorkspace
from app.core.errors import AppError
from app.core.permissions import Authorized
from app.db.session import get_session
from app.models.assisted_task import AssistedTask, TaskStatus
from app.schemas.whatsapp import AssistedTaskRead
from app.services import dispatch
from app.services.tenancy import get_scoped, scoped_select

router = APIRouter(prefix="/tasks", tags=["tasks"], dependencies=Authorized)
Session = Annotated[AsyncSession, Depends(get_session)]


async def _task(session: AsyncSession, workspace_id: uuid.UUID, task_id: uuid.UUID) -> AssistedTask:
    task = await get_scoped(session, AssistedTask, task_id, workspace_id)
    if task is None:
        raise AppError("task_not_found", "Task not found.", 404)
    return task


@router.get("", response_model=list[AssistedTaskRead])
async def list_tasks(
    workspace: CurrentWorkspace,
    session: Session,
    status: Annotated[TaskStatus | None, Query()] = TaskStatus.OPEN,
) -> list[AssistedTask]:
    statement = scoped_select(AssistedTask, workspace.id)
    if status is not None:
        statement = statement.where(AssistedTask.status == status.value)
    return list(
        await session.scalars(statement.order_by(AssistedTask.created_at.desc()).limit(200))
    )


@router.post("/{task_id}/done", response_model=AssistedTaskRead)
async def task_done(
    task_id: uuid.UUID, user: CurrentUser, workspace: CurrentWorkspace, session: Session
) -> AssistedTask:
    task = await dispatch.complete_task(session, await _task(session, workspace.id, task_id), user)
    await session.commit()
    await session.refresh(task)
    return task


@router.post("/{task_id}/dismiss", response_model=AssistedTaskRead)
async def task_dismiss(
    task_id: uuid.UUID, user: CurrentUser, workspace: CurrentWorkspace, session: Session
) -> AssistedTask:
    task = await dispatch.dismiss_task(session, await _task(session, workspace.id, task_id), user)
    await session.commit()
    await session.refresh(task)
    return task
