import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class SmsTemplateCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=100)
    body: str = Field(min_length=1, max_length=1000)
    category: Literal["promotional", "service", "transactional"] = "promotional"
    dlt_template_id: str | None = Field(default=None, max_length=50)
    status: Literal["pending", "registered", "rejected"] = "pending"
    channel_id: uuid.UUID | None = None


class SmsTemplateUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=100)
    body: str | None = Field(default=None, min_length=1, max_length=1000)
    category: Literal["promotional", "service", "transactional"] | None = None
    dlt_template_id: str | None = Field(default=None, max_length=50)
    status: Literal["pending", "registered", "rejected"] | None = None


class SmsTemplateRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    body: str
    category: str
    dlt_template_id: str | None
    status: str
    channel_id: uuid.UUID | None
    created_at: datetime


class PastedMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contact_id: uuid.UUID
    channel: Literal[
        "linkedin", "form", "email", "whatsapp", "sms", "voice", "messenger", "instagram"
    ] = "linkedin"
    body: str = Field(min_length=1, max_length=10000)
    occurred_at: datetime | None = None


class Recorded(BaseModel):
    results: list[str]
    communication_log_ids: list[uuid.UUID]


class UnmatchedInboundRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    channel: str
    sender: str
    body: str
    stop_request: bool
    received_at: datetime
    resolved_at: datetime | None


class AssignInbound(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contact_id: uuid.UUID
