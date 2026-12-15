"""Suppression and consent schemas (8A)."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ChannelName = Literal[
    "email", "whatsapp", "sms", "voice", "form", "linkedin", "messenger", "instagram"
]
SuppressionChannelName = Literal[
    "any", "email", "whatsapp", "sms", "voice", "form", "linkedin", "messenger", "instagram"
]
IdentifierTypeName = Literal["email", "phone", "domain", "organization"]


class SuppressionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    identifier_type: IdentifierTypeName
    value: str = Field(min_length=1, max_length=320)
    channel: SuppressionChannelName = "any"
    reason: str = Field(min_length=1, max_length=2000)
    organization_id: uuid.UUID | None = None


class SuppressionRemove(BaseModel):
    model_config = ConfigDict(extra="forbid")

    reason: str = Field(min_length=1, max_length=2000)


class SuppressionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    channel: str
    identifier_type: str
    value: str
    organization_id: uuid.UUID | None
    reason: str
    source: str
    created_by_id: uuid.UUID | None
    created_at: datetime
    removed_at: datetime | None
    removed_by_id: uuid.UUID | None
    removal_reason: str | None


class SuppressionPage(BaseModel):
    items: list[SuppressionRead]
    total: int
    limit: int
    offset: int


class ConsentCheck(BaseModel):
    model_config = ConfigDict(extra="forbid")

    organization_id: uuid.UUID
    contact_id: uuid.UUID | None = None
    channel: ChannelName


class BlockRead(BaseModel):
    code: str
    message: str
    suppression_id: uuid.UUID | None = None


class ConsentDecisionRead(BaseModel):
    channel: str
    allowed: bool
    address: str | None
    contact_id: uuid.UUID | None
    blocks: list[BlockRead]
