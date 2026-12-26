import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Read(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# --- Clients (18A, 18B) ---


class ConvertLead(Strict):
    note: str | None = Field(default=None, max_length=2000)
    proposal_id: uuid.UUID | None = None


class RevertConversion(Strict):
    reason: str = Field(min_length=5, max_length=2000)


class ClientUpdate(Strict):
    status: Literal["active", "paused", "former"] | None = None
    notes: str | None = Field(default=None, max_length=10000)


class ClientRead(Read):
    id: uuid.UUID
    organization_id: uuid.UUID
    lead_id: uuid.UUID | None
    name: str
    status: str
    converted_at: datetime
    converted_from_stage: str | None
    proposal_id: uuid.UUID | None
    notes: str
    reverted_at: datetime | None
    revert_reason: str | None


class ClientContactRead(BaseModel):
    contact_id: uuid.UUID
    name: str | None
    role: str
    email: str | None
    phone: str | None
    is_primary: bool


class ClientDetail(ClientRead):
    contacts: list[ClientContactRead] = []
    projects: int = 0
    open_tickets: int = 0
    upcoming_renewals: int = 0


class ClientPage(BaseModel):
    items: list[ClientRead]
    total: int


class HistoryNote(Strict):
    kind: Literal["note", "meeting"] = "note"
    summary: str = Field(min_length=1, max_length=2000)
    occurred_at: datetime | None = None


class TimelineItem(BaseModel):
    kind: str
    at: datetime
    title: str
    ref_type: str
    ref_id: uuid.UUID
    channel: str | None = None
    direction: str | None = None


# --- Onboarding to an existing product ---

Fee = Annotated[Decimal, Field(ge=0, max_digits=14, decimal_places=2)]


class OnboardingStart(Strict):
    product_key: str = Field(default="institute_os", max_length=50)


class OnboardingUpdate(Strict):
    """Only the fields that are sent change. Passwords and student records do not belong here."""

    owner_contact_id: uuid.UUID | None = None
    package: str | None = Field(default=None, max_length=200)
    steps: dict[str, bool] = Field(default_factory=dict)


class OnboardingFees(Strict):
    setup_fee: Fee | None = None
    recurring_fee: Fee | None = None
    fee_period: Literal["monthly", "quarterly", "yearly"] | None = None
    currency: str = Field(default="INR", pattern=r"^[A-Z]{3}$")

    @model_validator(mode="after")
    def _recurring_fee_has_a_period(self) -> Self:
        if (self.recurring_fee is None) != (self.fee_period is None):
            raise ValueError("a recurring fee and its period go together")
        return self


class OnboardingStep(BaseModel):
    key: str
    label: str
    done: bool
    done_at: datetime | None


class OnboardingRead(BaseModel):
    product: str
    owner_contact_id: uuid.UUID | None
    package: str | None
    # False when the caller's role may not see amounts; the fees are then empty.
    fees_visible: bool
    setup_fee: Decimal | None
    recurring_fee: Decimal | None
    fee_period: str | None
    currency: str
    steps: list[OnboardingStep]
    completed_at: datetime | None


# --- Feedback (18C) ---

Scope = Literal["case_study", "website", "proposal", "any"]


class FeedbackCreate(Strict):
    kind: Literal["client", "internal"] = "client"
    body: str = Field(min_length=1, max_length=10000)
    rating: int | None = Field(default=None, ge=1, le=5)
    author_name: str | None = Field(default=None, max_length=200)
    author_role: str | None = Field(default=None, max_length=200)
    source: Literal["email", "call", "meeting", "form", "message", "owner"] = "owner"
    project_id: uuid.UUID | None = None
    verified: bool = False
    publish_permitted: bool = False
    publish_scope: Scope | None = None
    permission_date: date | None = None
    permission_by: str | None = Field(default=None, max_length=200)
    permission_note: str | None = Field(default=None, max_length=2000)


class FeedbackUpdate(Strict):
    body: str | None = Field(default=None, min_length=1, max_length=10000)
    rating: int | None = Field(default=None, ge=1, le=5)
    verified: bool | None = None
    publish_permitted: bool | None = None
    publish_scope: Scope | None = None
    permission_date: date | None = None
    permission_by: str | None = Field(default=None, max_length=200)
    permission_note: str | None = Field(default=None, max_length=2000)
    withdraw_permission: bool = False


class FeedbackRead(Read):
    id: uuid.UUID
    client_id: uuid.UUID
    project_id: uuid.UUID | None
    kind: str
    body: str
    rating: int | None
    author_name: str | None
    author_role: str | None
    source: str
    verified: bool
    publish_permitted: bool
    publish_scope: str | None
    permission_date: date | None
    permission_by: str | None
    permission_note: str | None
    permission_withdrawn_at: datetime | None
    created_at: datetime


class CaseStudy(BaseModel):
    scope: str
    feedback_ids: list[uuid.UUID]
    markdown: str


# --- Projects (18D) ---


class ProjectCreate(Strict):
    proposal_id: uuid.UUID | None = None
    name: str | None = Field(default=None, min_length=1, max_length=200)
    summary: str | None = Field(default=None, max_length=4000)
    start_date: date | None = None


class ProjectUpdate(Strict):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    summary: str | None = Field(default=None, max_length=4000)
    status: Literal["planned", "active", "on_hold", "delivered", "cancelled"] | None = None
    start_date: date | None = None
    target_date: date | None = None
    estimate_days: float | None = Field(default=None, ge=0)


class RequirementCreate(Strict):
    title: str = Field(min_length=1, max_length=200)
    detail: str = Field(default="", max_length=4000)
    estimate_days: float | None = Field(default=None, ge=0)


class RequirementUpdate(Strict):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    detail: str | None = Field(default=None, max_length=4000)
    status: Literal["todo", "in_progress", "delivered", "dropped"] | None = None
    estimate_days: float | None = Field(default=None, ge=0)
    actual_days: float | None = Field(default=None, ge=0)


class MilestoneCreate(Strict):
    title: str = Field(min_length=1, max_length=200)
    goal: str = Field(default="", max_length=4000)
    due_date: date | None = None


class MilestoneUpdate(Strict):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    goal: str | None = Field(default=None, max_length=4000)
    status: Literal["planned", "in_progress", "done", "slipped"] | None = None
    due_date: date | None = None


class RequirementRead(Read):
    id: uuid.UUID
    position: int
    title: str
    detail: str
    source: str
    status: str
    estimate_days: float | None
    actual_days: float | None
    delivered_at: datetime | None


class MilestoneRead(Read):
    id: uuid.UUID
    position: int
    title: str
    goal: str
    status: str
    due_date: date | None
    completed_at: datetime | None


class ProjectRead(Read):
    id: uuid.UUID
    client_id: uuid.UUID
    organization_id: uuid.UUID
    proposal_id: uuid.UUID | None
    blueprint_id: uuid.UUID | None
    name: str
    summary: str
    status: str
    estimate_days: float | None
    actual_days: float | None
    start_date: date | None
    target_date: date | None
    delivered_at: datetime | None
    created_at: datetime


class ProjectDetail(ProjectRead):
    requirements: list[RequirementRead] = []
    milestones: list[MilestoneRead] = []
    delivered: list[RequirementRead] = []


# --- Billing (18E) ---


class InvoiceCreate(Strict):
    number: str = Field(min_length=1, max_length=40)
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    currency: str = Field(default="INR", pattern=r"^[A-Z]{3}$")
    description: str = Field(default="", max_length=4000)
    project_id: uuid.UUID | None = None
    issued_on: date | None = None
    due_on: date | None = None
    issue: bool = False


class InvoiceUpdate(Strict):
    description: str | None = Field(default=None, max_length=4000)
    due_on: date | None = None
    action: Literal["issue", "void"] | None = None


class PaymentCreate(Strict):
    amount: Decimal = Field(gt=0, max_digits=14, decimal_places=2)
    paid_on: date
    method: Literal["bank_transfer", "upi", "cheque", "cash", "card", "other"] = "bank_transfer"
    reference: str | None = Field(default=None, max_length=100)


class PaymentRead(Read):
    id: uuid.UUID
    amount: Decimal
    paid_on: date
    method: str
    reference: str | None


class InvoiceRead(Read):
    id: uuid.UUID
    client_id: uuid.UUID
    project_id: uuid.UUID | None
    number: str
    description: str
    currency: str
    amount: Decimal
    status: str
    issued_on: date | None
    due_on: date | None
    paid_on: date | None
    paid: Decimal = Decimal(0)
    overdue: bool = False
    client_name: str | None = None
    payments: list[PaymentRead] = []


# --- Support (18F) ---


class TicketCreate(Strict):
    title: str = Field(min_length=1, max_length=200)
    body: str = Field(default="", max_length=10000)
    priority: Literal["low", "normal", "high"] = "normal"
    project_id: uuid.UUID | None = None


class TicketMove(Strict):
    status: Literal["open", "in_progress", "waiting", "resolved", "closed"]
    resolution: str | None = Field(default=None, max_length=4000)


class TicketRead(Read):
    id: uuid.UUID
    client_id: uuid.UUID
    project_id: uuid.UUID | None
    communication_log_id: uuid.UUID | None
    title: str
    body: str
    priority: str
    status: str
    resolution: str | None
    opened_at: datetime
    resolved_at: datetime | None
    closed_at: datetime | None
    client_name: str | None = None


class RenewalCreate(Strict):
    kind: Literal["hosting", "maintenance", "domain", "certificate", "license"]
    description: str = Field(min_length=1, max_length=300)
    renews_on: date
    amount: Decimal | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    currency: str = Field(default="INR", pattern=r"^[A-Z]{3}$")
    project_id: uuid.UUID | None = None
    notes: str = Field(default="", max_length=4000)


class RenewalUpdate(Strict):
    description: str | None = Field(default=None, min_length=1, max_length=300)
    renews_on: date | None = None
    cancel: bool = False
    notes: str | None = Field(default=None, max_length=4000)


class RenewalRead(Read):
    id: uuid.UUID
    client_id: uuid.UUID
    project_id: uuid.UUID | None
    kind: str
    description: str
    renews_on: date
    notified_for: date | None
    cancelled_at: datetime | None
    notes: str
    client_name: str | None = None


# --- Client memory (18G) ---


class SummaryRequest(Strict):
    question: str | None = Field(default=None, max_length=500)


class SummaryRead(BaseModel):
    summary: str
    citations: list[dict[str, Any]]
    suggestions: list[dict[str, Any]]
    execution_id: uuid.UUID | None
