"""Outreach draft schemas (8F, 8G)."""

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.whatsapp import AssistedTaskRead


class DraftRead(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    organization_name: str
    contact_id: uuid.UUID | None
    campaign_id: uuid.UUID | None
    target_id: uuid.UUID | None
    channel: str
    language: str
    kind: str
    lineage_id: uuid.UUID
    version: int
    is_current: bool
    status: str
    subject: str | None
    body: str
    question: str | None
    facts: list[dict[str, Any]]
    lint: dict[str, Any]
    edited: bool
    approved_by_id: uuid.UUID | None
    approved_at: datetime | None
    rejected_at: datetime | None
    rejection_reason: str | None
    queued_at: datetime | None
    sent_at: datetime | None
    communication_log_id: uuid.UUID | None
    whatsapp_template_id: uuid.UUID | None = None
    template_params: list[str] = []
    session_id: uuid.UUID | None = None
    reply_to_log_id: uuid.UUID | None = None
    origin: str = "ai"
    created_at: datetime
    max_chars: int


class DraftPage(BaseModel):
    items: list[DraftRead]
    total: int
    limit: int
    offset: int


class DraftEdit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    subject: str | None = Field(default=None, max_length=500)
    body: str = Field(min_length=1, max_length=10000)


class DraftReject(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=2000)


class BulkApprove(BaseModel):
    model_config = ConfigDict(extra="forbid")

    draft_ids: list[uuid.UUID] = Field(min_length=1, max_length=200)


class BulkResult(BaseModel):
    draft_id: uuid.UUID
    ok: bool
    code: str | None = None
    message: str | None = None


class GenerateDrafts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_ids: list[uuid.UUID] | None = Field(default=None, max_length=500)


class GenerateStarted(BaseModel):
    job_id: uuid.UUID
    targets: int


class SendDecisionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    draft_id: uuid.UUID | None
    campaign_id: uuid.UUID | None
    organization_id: uuid.UUID
    channel: str
    allowed: bool
    rules: list[dict[str, Any]]
    reason: str | None
    created_at: datetime


class QueueResult(BaseModel):
    draft: DraftRead
    outcome: str  # denied, queued, sent, failed, task
    decision: SendDecisionRead
    # WhatsApp without opt-in (10C): the task the owner sends by hand.
    task: AssistedTaskRead | None = None


class CampaignSendResult(BaseModel):
    attempted: int
    sent: int
    queued: int
    denied: int
    failed: int
    task: int = 0
    results: list[QueueResult]
