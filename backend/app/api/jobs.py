import uuid
from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentWorkspace
from app.core.errors import AppError
from app.core.permissions import Authorized
from app.db.session import get_session
from app.models.job import Job
from app.schemas.job import JobRead
from app.services.tenancy import get_scoped

router = APIRouter(prefix="/jobs", tags=["jobs"], dependencies=Authorized)


@router.get("/{job_id}", response_model=JobRead)
async def read_job(
    job_id: uuid.UUID,
    workspace: CurrentWorkspace,
    session: Annotated[AsyncSession, Depends(get_session)],
) -> JobRead:
    job = await get_scoped(session, Job, job_id, workspace.id)
    if job is None:
        raise AppError("not_found", "Job not found.", 404)
    return JobRead.model_validate(job)
