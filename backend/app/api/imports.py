"""CSV import API (2E): template, dry-run preview, commit as a job, error report."""

import json
import uuid
from collections import Counter
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, CurrentWorkspace
from app.api.organizations import DuplicateSettings, PhoneRegion
from app.core.errors import AppError
from app.core.permissions import Authorized
from app.db.session import get_session
from app.models.job import Job, JobStatus
from app.schemas.duplicates import ImportDuplicateRead
from app.schemas.imports import ImportPreview, ImportRowResult, ImportStarted
from app.services.csv_import import (
    MAX_FILE_BYTES,
    CsvError,
    ParsedCsv,
    analyze,
    errors_csv,
    parse_csv,
    template_csv,
)
from app.services.jobs import enqueue_job
from app.services.tenancy import get_scoped

router = APIRouter(prefix="/imports", tags=["imports"], dependencies=Authorized)

PREVIEW_ROWS = 200
IMPORT_JOB = "import_organizations"

Session = Annotated[AsyncSession, Depends(get_session)]
Upload = Annotated[UploadFile, File()]
MappingForm = Annotated[str | None, Form()]


def _parse_mapping(raw: str | None) -> dict[str, str | None] | None:
    if not raw:
        return None
    try:
        value = json.loads(raw)
    except ValueError as exc:
        raise AppError("invalid_mapping", "The column mapping is not valid JSON.", 422) from exc
    if not isinstance(value, dict) or not all(isinstance(v, str | None) for v in value.values()):
        raise AppError("invalid_mapping", "The column mapping must map names to fields.", 422)
    return value


async def _load(file: UploadFile, mapping: str | None) -> ParsedCsv:
    content = await file.read(MAX_FILE_BYTES + 1)
    if len(content) > MAX_FILE_BYTES:
        raise AppError("file_too_large", "The file is larger than 2 MB.", 413)
    try:
        return parse_csv(content, _parse_mapping(mapping))
    except CsvError as exc:
        raise AppError("invalid_csv", str(exc), 422) from exc


@router.get("/template")
async def download_template(_user: CurrentUser) -> Response:
    return Response(
        content=template_csv(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="organizations-template.csv"'},
    )


@router.post("/preview", response_model=ImportPreview)
async def preview_import(
    file: Upload,
    workspace: CurrentWorkspace,
    session: Session,
    region: PhoneRegion,
    duplicate_config: DuplicateSettings,
    mapping: MappingForm = None,
) -> ImportPreview:
    parsed = await _load(file, mapping)
    results = await analyze(session, workspace.id, parsed.rows, region, duplicate_config)
    counts = Counter(r.status for r in results)
    return ImportPreview(
        headers=parsed.headers,
        mapping=parsed.mapping,
        total_rows=len(results),
        valid=counts["valid"],
        exists=counts["exists"],
        invalid=counts["invalid"],
        possible_duplicates=sum(bool(r.duplicates) for r in results),
        rows=[
            ImportRowResult(
                row=r.row,
                status=r.status,
                message=r.message,
                data=r.data,
                possible_duplicates=[
                    ImportDuplicateRead(
                        organization_id=m.organization_id,
                        organization_name=m.organization_name,
                        score=m.score,
                        reasons=[reason.message for reason in m.reasons],
                    )
                    for m in r.duplicates
                ],
            )
            for r in results[:PREVIEW_ROWS]
        ],
        truncated=len(results) > PREVIEW_ROWS,
    )


@router.post("/commit", response_model=ImportStarted, status_code=202)
async def commit_import(
    file: Upload,
    workspace: CurrentWorkspace,
    session: Session,
    region: PhoneRegion,
    duplicate_config: DuplicateSettings,
    mapping: MappingForm = None,
) -> ImportStarted:
    parsed = await _load(file, mapping)
    results = await analyze(session, workspace.id, parsed.rows, region, duplicate_config)
    if not any(r.status == "valid" for r in results):
        raise AppError("nothing_to_import", "The file has no valid new rows to import.", 422)
    payload = {
        "rows": [{"row": r.row, "data": r.data} for r in results],
        "phone_region": region,
    }
    job = await enqueue_job(session, workspace.id, IMPORT_JOB, payload)
    return ImportStarted(job_id=job.id, total_rows=len(results))


@router.get("/{job_id}/errors")
async def download_errors(
    job_id: uuid.UUID, workspace: CurrentWorkspace, session: Session
) -> Response:
    job = await get_scoped(session, Job, job_id, workspace.id)
    if job is None or job.type != IMPORT_JOB:
        raise AppError("not_found", "Import not found.", 404)
    if job.status != JobStatus.SUCCEEDED.value or job.result is None:
        raise AppError("not_ready", "The import has not finished yet.", 409)
    return Response(
        content=errors_csv(job.result.get("errors", [])),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="organization-import-errors.csv"'},
    )
