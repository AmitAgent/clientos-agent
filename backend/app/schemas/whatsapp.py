"""WhatsApp templates, unmatched messages and human-assisted tasks (10B-10D)."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class TemplateRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    channel_id: uuid.UUID
    name: str
    language: str
    category: str
    status: str
    body: str
    variables: list[str]
    provider_template_id: str | None
    rejection_reason: str | None
    cost_note: str | None
    submitted_at: datetime | None
    last_synced_at: datetime | None


class TemplateSubmit(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=512)
    language: str = Field(default="en", min_length=2, max_length=15)
    category: Literal["marketing", "utility", "authentication"] = "marketing"
    body: str = Field(min_length=1, max_length=1024)
    variables: list[str] = Field(default_factory=list, max_length=20)
    examples: list[str] = Field(default_factory=list, max_length=20)
    channel_id: uuid.UUID | None = None


class TemplatePatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    variables: list[str] | None = Field(default=None, max_length=20)
    cost_note: str | None = Field(default=None, max_length=2000)


class TemplateChoice(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # None clears the draft's template.
    template_id: uuid.UUID | None
    # Values to use instead of the variable sources, by position (null keeps the source).
    params: list[str | None] | None = Field(default=None, max_length=20)


class TemplateFilled(BaseModel):
    template: TemplateRead | None
    params: list[str]
    preview: str | None
    problems: list[str]


class UnmatchedWhatsAppRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    from_phone: str
    profile_name: str | None
    kind: str
    body: str
    stop_request: bool
    received_at: datetime


class AssistedTaskRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    contact_id: uuid.UUID | None
    draft_id: uuid.UUID | None
    campaign_id: uuid.UUID | None
    channel: str
    status: str
    title: str
    reason: str
    address: str | None
    body: str
    link: str | None
    created_at: datetime
    completed_at: datetime | None
    communication_log_id: uuid.UUID | None
