"""Communication schemas (8B)."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field


class CommunicationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    contact_id: uuid.UUID | None
    session_id: uuid.UUID | None
    channel: str
    direction: str
    status: str
    provider: str | None
    provider_message_id: str | None
    address: str | None
    sender_address: str | None
    subject: str | None
    body: str
    error: str | None
    draft_id: uuid.UUID | None
    campaign_id: uuid.UUID | None
    occurred_at: datetime
    sent_at: datetime | None
    delivered_at: datetime | None
    read_at: datetime | None
    received_at: datetime | None
    data: dict[str, Any]


class CommunicationPage(BaseModel):
    items: list[CommunicationRead]
    total: int
    limit: int
    offset: int


ChannelKind = Literal[
    "email", "whatsapp", "sms", "voice", "form", "linkedin", "messenger", "instagram"
]


class ChannelCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: ChannelKind
    name: str = Field(min_length=1, max_length=200)
    provider: str = Field(default="none", max_length=50)
    sender_address: str | None = Field(default=None, max_length=320)
    sender_name: str | None = Field(default=None, max_length=200)


class ChannelUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=200)
    sender_address: str | None = Field(default=None, max_length=320)
    sender_name: str | None = Field(default=None, max_length=200)
    status: Literal["active", "paused"] | None = None


class ChannelRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    name: str
    provider: str
    sender_address: str | None
    sender_name: str | None
    status: str
    created_at: datetime


class UnmatchedEmailRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    message_id: str
    from_address: str
    to_address: str | None
    subject: str | None
    body: str
    source: str
    auto_reply: bool
    received_at: datetime
    resolved_at: datetime | None
