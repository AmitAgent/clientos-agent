"""Campaign schemas (8C)."""

import uuid
from datetime import datetime
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.services.student_strength import MAX_STUDENTS

ChannelName = Literal[
    "email", "whatsapp", "sms", "voice", "form", "linkedin", "messenger", "instagram"
]
Language = Literal["en", "hi"]


class CampaignCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    channel: ChannelName
    # An existing product to introduce; leave empty for a custom-software campaign.
    product_key: Literal["institute_os"] | None = None
    language: Language = "en"
    daily_cap: int = Field(default=20, ge=1, le=500)
    window_start_hour: int = Field(default=10, ge=0, le=23)
    window_end_hour: int = Field(default=18, ge=1, le=24)

    @model_validator(mode="after")
    def _window(self) -> Self:
        if self.window_end_hour <= self.window_start_hour:
            raise ValueError("the send window must end after it starts")
        return self


class VoiceScript(BaseModel):
    model_config = ConfigDict(extra="forbid")

    purpose: str | None = Field(default=None, max_length=200)
    questions: list[str] = Field(default_factory=list, max_length=2)
    language: Language = "en"


class CampaignUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    voice_script: VoiceScript | None = None

    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=5000)
    language: Language | None = None
    daily_cap: int | None = Field(default=None, ge=1, le=500)
    window_start_hour: int | None = Field(default=None, ge=0, le=23)
    window_end_hour: int | None = Field(default=None, ge=1, le=24)


class CampaignAction(BaseModel):
    model_config = ConfigDict(extra="forbid")

    action: Literal["activate", "pause", "resume", "complete", "archive"]


class CampaignRead(BaseModel):
    id: uuid.UUID
    name: str
    description: str | None
    channel: str
    product_key: str | None = None
    status: str
    language: str
    daily_cap: int
    window_start_hour: int
    window_end_hour: int
    criteria: dict[str, Any]
    voice_script: dict[str, Any] = {}
    started_at: datetime | None
    paused_at: datetime | None
    completed_at: datetime | None
    pause_reason: str | None = None
    complaint_count: int = 0
    created_at: datetime
    updated_at: datetime
    counts: dict[str, int]
    total_targets: int


class Criteria(BaseModel):
    model_config = ConfigDict(extra="forbid")

    q: str | None = Field(default=None, max_length=200)
    state: str | None = Field(default=None, max_length=100)
    city: str | None = Field(default=None, max_length=100)
    industry: str | None = Field(default=None, max_length=100)
    source: str | None = Field(default=None, max_length=50)
    lead_stages: list[str] | None = None
    # Leaves out organizations known to be smaller; an unknown strength stays in.
    min_students: int | None = Field(default=None, ge=1, le=MAX_STUDENTS)


class TargetsAdd(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_ids: list[uuid.UUID] | None = Field(default=None, max_length=500)
    criteria: Criteria | None = None

    @model_validator(mode="after")
    def _one(self) -> Self:
        if bool(self.organization_ids) == (self.criteria is not None):
            raise ValueError("give either organization_ids or criteria")
        return self


class TargetsAdded(BaseModel):
    added: int
    eligible: int
    skipped: int
    already_in_campaign: list[str]
    unknown: list[str]


class TargetsPreview(BaseModel):
    matching: int
    already_in_campaign: int
    sample: list[str]


class TargetRead(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    organization_name: str
    organization_city: str | None
    contact_id: uuid.UUID | None
    contact_name: str | None
    contact_address: str | None
    status: str
    skip_reason: str | None
    blocks: list[dict[str, Any]]
    checked_at: datetime | None
    sent_at: datetime | None
    draft_id: uuid.UUID | None = None
    draft_status: str | None = None


class TargetPage(BaseModel):
    items: list[TargetRead]
    total: int
    limit: int
    offset: int
