"""The field-visit brief for an existing product (Institute OS). Read-only."""

import uuid
from datetime import date, datetime

from pydantic import BaseModel


class BriefContact(BaseModel):
    id: uuid.UUID
    name: str | None
    role: str | None
    email: str | None
    phone: str | None
    is_decision_maker: bool
    source_url: str | None
    verification_status: str
    whatsapp_opt_in: bool | None
    # Opt-outs and suppressions of this person, in words.
    do_not_contact: list[str]


class BriefClaim(BaseModel):
    text: str
    category: str
    status: str
    source_url: str | None


class BriefMessage(BaseModel):
    channel: str
    direction: str
    occurred_at: datetime
    text: str


class BriefDemo(BaseModel):
    scheduled_at: datetime
    mode: str
    location: str | None


class VisitBrief(BaseModel):
    organization_id: uuid.UUID
    name: str
    address: str | None
    city: str | None
    state: str | None
    phone: str | None
    website: str | None
    student_strength: int | None
    student_strength_source: str | None
    student_strength_verified_at: date | None
    notes: str | None
    lead_stage: str | None
    # Reasons not to contact the organization at all. Shown first.
    do_not_contact: list[str]
    contacts: list[BriefContact]
    last_researched_at: datetime | None
    # Backed by a source or confirmed by a person; everything else is only to be checked.
    facts: list[BriefClaim]
    to_check: list[BriefClaim]
    messages: list[BriefMessage]
    next_demo: BriefDemo | None
    product: str
    product_status: str
    offer: list[str]
    do_not_offer: list[str]
    questions: list[str]
    demo_steps: list[str]
