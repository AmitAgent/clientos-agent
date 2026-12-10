"""Schemas for the CSV import API (2E)."""

import uuid

from pydantic import BaseModel

from app.schemas.duplicates import ImportDuplicateRead


class ImportRowResult(BaseModel):
    row: int
    status: str
    message: str | None
    data: dict[str, str]
    possible_duplicates: list[ImportDuplicateRead] = []


class ImportPreview(BaseModel):
    headers: list[str]
    mapping: dict[str, str | None]
    total_rows: int
    valid: int
    exists: int
    invalid: int
    possible_duplicates: int = 0
    rows: list[ImportRowResult]
    truncated: bool


class ImportStarted(BaseModel):
    job_id: uuid.UUID
    total_rows: int
