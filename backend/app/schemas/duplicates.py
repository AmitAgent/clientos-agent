"""Schemas for duplicate detection (2F)."""

import uuid

from pydantic import BaseModel, ConfigDict

from app.schemas.organization import Opt50, Opt100, Opt500, OrganizationRead, Req300


class DuplicateReasonRead(BaseModel):
    code: str
    message: str


class DuplicateCandidateRead(BaseModel):
    organization: OrganizationRead
    score: int
    reasons: list[DuplicateReasonRead]


class DuplicateResult(BaseModel):
    duplicates: list[DuplicateCandidateRead]


class DuplicateCheckRequest(BaseModel):
    """The fields that matter for duplicate detection, typed the same way as OrganizationCreate."""

    model_config = ConfigDict(extra="forbid")

    name: Req300
    website: Opt500 = None
    phone: Opt50 = None
    city: Opt100 = None
    exclude_id: uuid.UUID | None = None


class ImportDuplicateRead(BaseModel):
    organization_id: uuid.UUID
    organization_name: str
    score: int
    reasons: list[str]


class OrganizationCreated(OrganizationRead):
    """Create response: the organization plus possible duplicates (a warning, never an error)."""

    duplicates: list[DuplicateCandidateRead] = []
