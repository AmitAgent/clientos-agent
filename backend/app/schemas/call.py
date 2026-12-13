import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class CallScriptIn(BaseModel):
    purpose: str | None = Field(default=None, max_length=200)
    questions: list[str] = Field(default_factory=list, max_length=2)
    language: Literal["en", "hi"] = "en"


class CallCreate(BaseModel):
    contact_id: uuid.UUID
    campaign_id: uuid.UUID | None = None
    purpose: Literal["promotional", "service"] = "promotional"
    script: CallScriptIn = Field(default_factory=CallScriptIn)


class CallRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    contact_id: uuid.UUID | None
    campaign_id: uuid.UUID | None
    direction: str
    purpose: str
    to_number: str | None
    status: str
    outcome: str | None
    decision: dict[str, Any]
    callback_at: datetime | None
    duration_seconds: int | None
    started_at: datetime | None
    ended_at: datetime | None
    error: str | None
    created_at: datetime
    organization_name: str | None = None
    contact_name: str | None = None


class Turn(BaseModel):
    speaker: str
    text: str


class CallDetail(CallRead):
    turns: list[Turn] = []
    recording_url: str | None = None
    recording_expires_at: datetime | None = None
    communication_log_id: uuid.UUID | None = None
    state: dict[str, Any] = {}


class CallPage(BaseModel):
    items: list[CallRead]
    total: int


class DndUpdate(BaseModel):
    status: Literal["clear", "registered", "unknown"]


class SimulateIn(BaseModel):
    organization_id: uuid.UUID
    script: CallScriptIn = Field(default_factory=CallScriptIn)
    lines: list[str] = Field(min_length=1, max_length=20)


class SimulateOut(BaseModel):
    turns: list[Turn]
    tools: list[dict[str, Any]]
    outcome: str | None
