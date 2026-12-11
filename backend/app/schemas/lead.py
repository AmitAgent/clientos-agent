"""Lead API schemas (7B)."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class LeadOrganization(BaseModel):
    id: uuid.UUID
    name: str
    city: str | None = None
    industry: str | None = None
    website: str | None = None


class LeadRead(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    organization: LeadOrganization
    stage: str
    stage_label: str
    stage_reason: str | None
    stage_changed_at: datetime
    owner_id: uuid.UUID | None
    owner_name: str | None
    source: str
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime


class LeadPage(BaseModel):
    items: list[LeadRead]
    total: int
    limit: int
    offset: int
    # Leads per stage under the same filters, ignoring the stage filter (board column counts).
    counts: dict[str, int]


class LeadCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: uuid.UUID
    stage: str = "discovered"
    owner_id: uuid.UUID | None = None
    source: str | None = Field(default=None, max_length=50)
    reason: str | None = Field(default=None, max_length=2000)


class LeadUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    owner_id: uuid.UUID | None = None


class StageMove(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stage: str = Field(max_length=30)
    reason: str | None = Field(default=None, max_length=2000)


class NoteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=5000)


class LeadActivityRead(BaseModel):
    id: uuid.UUID
    kind: str
    from_stage: str | None
    to_stage: str | None
    reason: str | None
    actor: str
    actor_id: uuid.UUID | None
    actor_name: str | None
    data: dict[str, Any]
    created_at: datetime


class StageInfo(BaseModel):
    stage: str
    label: str
    closed: bool
    to: list[str]
    reason_required_to: list[str]


class OwnerRead(BaseModel):
    id: uuid.UUID
    name: str
    email: str
