"""Conversations (11A-11G): the unified inbox, a conversation with its messages, classifications
and drafts, and the owner's actions on it."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.communication import CommunicationRead
from app.schemas.draft import DraftRead


class ClassificationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    communication_log_id: uuid.UUID
    label: str
    raw_label: str
    confidence: float
    evidence: str | None
    objection: str | None
    language: str | None
    source: str
    reason: str | None
    needs_review: bool
    corrected_label: str | None
    corrected_at: datetime | None
    actions: list[dict[str, Any]]
    qualification: dict[str, Any]
    created_at: datetime


class MessageRead(CommunicationRead):
    classification: ClassificationRead | None = None


class LastMessage(BaseModel):
    direction: str
    channel: str
    status: str
    preview: str
    occurred_at: datetime


class ConversationSummary(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    organization_name: str
    contact_id: uuid.UUID | None
    contact_name: str | None
    lead_id: uuid.UUID | None
    lead_stage: str | None
    status: str
    ai_paused: bool
    ai_paused_reason: str | None
    needs_attention: bool
    attention_reason: str | None
    last_message_at: datetime | None
    last_inbound_at: datetime | None
    last_message: LastMessage | None
    last_label: str | None
    channels: list[str]
    pending_drafts: int
    created_at: datetime


class ConversationPage(BaseModel):
    items: list[ConversationSummary]
    total: int
    limit: int
    offset: int


class ConversationDetail(ConversationSummary):
    summary: str | None
    memory: dict[str, Any]
    summarized_messages: int
    contact_email: str | None
    contact_phone: str | None
    messages: list[MessageRead]
    drafts: list[DraftRead]


class ConversationUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ai_paused: bool
    reason: str | None = Field(default=None, max_length=500)


class HumanReply(BaseModel):
    """The owner's own message (12F): sent through dispatch, not blocked by the AI pause."""

    model_config = ConfigDict(extra="forbid")

    body: str = Field(min_length=1, max_length=10000)
    subject: str | None = Field(default=None, max_length=500)
    channel: Literal["email", "whatsapp"] | None = None
    send: bool = True


class ClassificationCorrection(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=2, max_length=30)


class UnmatchedAssign(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contact_id: uuid.UUID


class SimulatedInbound(BaseModel):
    """Development only: an inbound message as if a provider delivered it (11G)."""

    model_config = ConfigDict(extra="forbid")

    contact_id: uuid.UUID
    channel: Literal["email", "whatsapp"] = "email"
    body: str = Field(min_length=1, max_length=10000)
    subject: str | None = Field(default=None, max_length=500)
    auto_reply: bool = False


class InboundRecorded(BaseModel):
    communication_log_id: uuid.UUID
    session_id: uuid.UUID | None
