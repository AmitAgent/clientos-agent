"""Request and response schemas for organizations and contacts (2B)."""

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from app.services.student_strength import MAX_STUDENTS


def _blank_to_none(value: Any) -> Any:
    if isinstance(value, str):
        value = value.strip()
        return value or None
    return value


Opt50 = Annotated[Annotated[str, Field(max_length=50)] | None, BeforeValidator(_blank_to_none)]
Opt100 = Annotated[Annotated[str, Field(max_length=100)] | None, BeforeValidator(_blank_to_none)]
Opt200 = Annotated[Annotated[str, Field(max_length=200)] | None, BeforeValidator(_blank_to_none)]
Opt255 = Annotated[Annotated[str, Field(max_length=255)] | None, BeforeValidator(_blank_to_none)]
Opt300 = Annotated[Annotated[str, Field(max_length=300)] | None, BeforeValidator(_blank_to_none)]
Opt320 = Annotated[Annotated[str, Field(max_length=320)] | None, BeforeValidator(_blank_to_none)]
Opt500 = Annotated[Annotated[str, Field(max_length=500)] | None, BeforeValidator(_blank_to_none)]
Opt1000 = Annotated[Annotated[str, Field(max_length=1000)] | None, BeforeValidator(_blank_to_none)]
Opt5000 = Annotated[Annotated[str, Field(max_length=5000)] | None, BeforeValidator(_blank_to_none)]
OptStudents = Annotated[
    Annotated[int, Field(ge=1, le=MAX_STUDENTS)] | None, BeforeValidator(_blank_to_none)
]
OptDate = Annotated[date | None, BeforeValidator(_blank_to_none)]
Req50 = Annotated[str, BeforeValidator(_blank_to_none), Field(min_length=1, max_length=50)]
ConsentBasisName = Literal["unknown", "consent", "existing_relationship", "legitimate_interest"]
Req300 = Annotated[str, BeforeValidator(_blank_to_none), Field(min_length=1, max_length=300)]


class OrganizationCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Req300
    industry: Opt100 = None
    website: Opt500 = None
    contact_form_url: Opt500 = None
    phone: Opt50 = None
    country: Opt100 = None
    state: Opt100 = None
    city: Opt100 = None
    address: Opt1000 = None
    source: Req50 = "manual"
    source_ref: Opt255 = None
    notes: Opt5000 = None
    student_strength: OptStudents = None
    student_strength_source: Opt500 = None
    student_strength_verified_at: OptDate = None


class OrganizationUpdate(BaseModel):
    """Only the fields that are sent are changed. An explicit null clears an optional field."""

    model_config = ConfigDict(extra="forbid")

    name: Opt300 = None
    industry: Opt100 = None
    website: Opt500 = None
    contact_form_url: Opt500 = None
    phone: Opt50 = None
    country: Opt100 = None
    state: Opt100 = None
    city: Opt100 = None
    address: Opt1000 = None
    source: Opt50 = None
    source_ref: Opt255 = None
    notes: Opt5000 = None
    student_strength: OptStudents = None
    student_strength_source: Opt500 = None
    student_strength_verified_at: OptDate = None

    @model_validator(mode="after")
    def _required_fields_not_null(self) -> Self:
        for field in ("name", "source"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be empty")
        return self


class OrganizationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    normalized_name: str
    industry: str | None
    website: str | None
    contact_form_url: str | None = None
    normalized_domain: str | None
    country: str | None
    state: str | None
    city: str | None
    address: str | None
    phone_e164: str | None
    source: str
    source_ref: str | None
    notes: str | None
    student_strength: int | None = None
    student_strength_source: str | None = None
    student_strength_verified_at: date | None = None
    archived_at: datetime | None
    merged_into_id: uuid.UUID | None = None
    merged_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class OrganizationPage(BaseModel):
    items: list[OrganizationRead]
    total: int
    limit: int
    offset: int


class ContactCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Opt200 = None
    role: Opt200 = None
    email: Opt320 = None
    phone: Opt50 = None
    linkedin_url: Opt500 = None
    source: Req50 = "manual"
    is_publicly_listed: bool = False
    is_decision_maker: bool = False
    consent_basis: ConsentBasisName = "unknown"
    email_opt_in: bool | None = None
    whatsapp_opt_in: bool | None = None
    sms_opt_in: bool | None = None
    voice_opt_in: bool | None = None

    @model_validator(mode="after")
    def _needs_a_way_to_identify(self) -> Self:
        if not (self.name or self.email or self.phone):
            raise ValueError("a contact needs at least a name, email or phone")
        return self


class ContactUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: Opt200 = None
    role: Opt200 = None
    email: Opt320 = None
    phone: Opt50 = None
    linkedin_url: Opt500 = None
    source: Opt50 = None
    is_publicly_listed: bool | None = None
    is_decision_maker: bool | None = None
    consent_basis: ConsentBasisName | None = None
    # null clears an opt-in or opt-out (back to "not asked").
    email_opt_in: bool | None = None
    whatsapp_opt_in: bool | None = None
    sms_opt_in: bool | None = None
    voice_opt_in: bool | None = None
    # A person checked that the email or phone is this organization's.
    verified: Literal[True] | None = None

    @model_validator(mode="after")
    def _required_fields_not_null(self) -> Self:
        for field in ("source", "is_publicly_listed", "is_decision_maker", "consent_basis"):
            if field in self.model_fields_set and getattr(self, field) is None:
                raise ValueError(f"{field} cannot be empty")
        return self


class ContactRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    organization_id: uuid.UUID
    name: str | None
    role: str | None
    email: str | None
    phone: str | None
    source: str
    source_url: str | None = None
    verification_status: str = "not_checked"
    verification_note: str | None = None
    verified_at: datetime | None = None
    is_publicly_listed: bool
    is_decision_maker: bool
    email_validity: str
    email_validity_reason: str | None = None
    email_role_account: bool = False
    email_checked_at: datetime | None = None
    consent_basis: str = "unknown"
    email_opt_in: bool | None = None
    whatsapp_opt_in: bool | None = None
    sms_opt_in: bool | None = None
    voice_opt_in: bool | None = None
    erased_at: datetime | None = None
    dnd_status: str = "unknown"
    dnd_checked_at: datetime | None = None
    linkedin_url: str | None = None
    messenger_id: str | None = None
    instagram_id: str | None = None
    created_at: datetime
    updated_at: datetime
