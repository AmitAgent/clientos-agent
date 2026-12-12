"""Human intervention (12B-12G): interventions, handover packets, notifications, preferences and
demos."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class InterventionRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    organization_name: str | None = None
    session_id: uuid.UUID | None
    lead_id: uuid.UUID | None
    communication_log_id: uuid.UUID | None
    reason: str
    urgency: str
    status: str
    title: str
    detail: str
    recommended_action: str | None
    trigger_count: int
    last_triggered_at: datetime
    acknowledged_at: datetime | None
    taken_over_at: datetime | None
    resolved_at: datetime | None
    outcome: str | None
    resolution_note: str | None
    created_at: datetime


class PacketRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    version: int
    packet: dict[str, Any]
    summary: str | None
    next_action: str | None
    built_from_log_id: uuid.UUID | None
    execution_id: uuid.UUID | None
    created_at: datetime


class InterventionDetail(InterventionRead):
    packet: PacketRead | None = None
    ai_paused: bool = False
    lead_stage: str | None = None


class InterventionCounts(BaseModel):
    active: int
    open: int
    high: int


class ResolveBody(BaseModel):
    outcome: Literal[
        "handled",
        "interested",
        "demo_scheduled",
        "not_interested",
        "converted",
        "no_response",
        "other",
    ]
    note: str | None = Field(default=None, max_length=2000)
    lead_stage: str | None = None
    resume_ai: bool = False


class DismissBody(BaseModel):
    note: str | None = Field(default=None, max_length=2000)


class InterventionAction(BaseModel):
    intervention: InterventionRead
    lead: dict[str, Any] = Field(default_factory=dict)


class NotificationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: str
    title: str
    body: str
    link: str | None
    urgency: str
    organization_id: uuid.UUID | None
    intervention_id: uuid.UUID | None
    demo_id: uuid.UUID | None
    deliver_after: datetime
    read_at: datetime | None
    email_status: str
    emailed_at: datetime | None
    created_at: datetime


class NotificationList(BaseModel):
    items: list[NotificationRead]
    unread: int


class PreferencesRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    email_enabled: bool
    email_address: str | None
    email_min_urgency: Literal["low", "normal", "high"]
    quiet_start_hour: int
    quiet_end_hour: int
    timezone: str
    digest: bool


class PreferencesUpdate(BaseModel):
    email_enabled: bool | None = None
    email_address: str | None = Field(default=None, max_length=320)
    email_min_urgency: Literal["low", "normal", "high"] | None = None
    quiet_start_hour: int | None = Field(default=None, ge=0, le=23)
    quiet_end_hour: int | None = Field(default=None, ge=0, le=23)
    timezone: str | None = Field(default=None, max_length=50)
    digest: bool | None = None

    @field_validator("timezone")
    @classmethod
    def known_zone(cls, value: str | None) -> str | None:
        if value is None:
            return value
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"Unknown time zone '{value}'.") from exc
        return value

    @field_validator("email_address")
    @classmethod
    def looks_like_email(cls, value: str | None) -> str | None:
        if value is None:
            return value
        value = value.strip()
        if value and ("@" not in value or " " in value):
            raise ValueError("Enter a valid email address.")
        return value or None


class DemoCreate(BaseModel):
    scheduled_at: datetime
    duration_minutes: int = Field(default=30, ge=10, le=480)
    mode: Literal["online", "in_person", "phone"] = "online"
    location: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=4000)
    contact_id: uuid.UUID | None = None
    intervention_id: uuid.UUID | None = None


class DemoUpdate(BaseModel):
    scheduled_at: datetime | None = None
    duration_minutes: int | None = Field(default=None, ge=10, le=480)
    mode: Literal["online", "in_person", "phone"] | None = None
    location: str | None = Field(default=None, max_length=500)
    notes: str | None = Field(default=None, max_length=4000)
    status: Literal["scheduled", "completed", "cancelled", "no_show"] | None = None


class DemoRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    organization_name: str | None = None
    lead_id: uuid.UUID | None
    contact_id: uuid.UUID | None
    intervention_id: uuid.UUID | None
    scheduled_at: datetime
    duration_minutes: int
    mode: str
    location: str | None
    notes: str | None
    status: str
    sequence: int
    reminder_at: datetime | None
    created_at: datetime


class DemoScheduled(BaseModel):
    demo: DemoRead
    lead: dict[str, Any] = Field(default_factory=dict)
