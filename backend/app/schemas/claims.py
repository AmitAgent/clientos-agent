"""Claim contract (3E): what agents produce and what the API returns.

``Claim`` is the shape agents output (for example through ``run_structured``). It can only carry
a machine status, so an agent can never confirm or reject anything; that takes a user's PATCH.
"""

import uuid
from datetime import datetime
from typing import Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

MachineStatus = Literal["sourced", "inferred", "assumption", "unverified"]
ClaimStatusValue = Literal[
    "sourced", "inferred", "assumption", "unverified", "confirmed", "rejected"
]
CATEGORY_PATTERN = r"^[a-z][a-z0-9_]*$"


def _clean_url(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    value = value.strip()
    if not value.lower().startswith(("http://", "https://")):
        raise ValueError("source_url must be an http(s) URL")
    return value


class Claim(BaseModel):
    """One statement about a subject, as an agent reports it."""

    claim_text: str = Field(min_length=1, max_length=2000)
    category: str = Field(min_length=1, max_length=50, pattern=CATEGORY_PATTERN)
    status: MachineStatus
    confidence: float | None = Field(default=None, ge=0, le=1)
    source_url: str | None = Field(default=None, max_length=2000)
    source_excerpt: str | None = Field(default=None, max_length=4000)

    _url = field_validator("source_url")(_clean_url)

    @field_validator("claim_text")
    @classmethod
    def _strip(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("claim_text must not be blank")
        return value.strip()

    @model_validator(mode="after")
    def _sourced_needs_a_source(self) -> Self:
        if self.status == "sourced" and self.source_url is None:
            raise ValueError(
                "a claim without a source_url must be inferred, assumption or unverified"
            )
        return self


class ClaimList(BaseModel):
    """Wrapper for agent output: ``run_structured(llm, ClaimList, ...)``."""

    claims: list[Claim]


class ClaimFlag(BaseModel):
    """A problem research validation (4F) found; it asks a user to look."""

    code: str
    message: str
    related: list[uuid.UUID] = []


class ClaimRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    subject_type: str
    subject_id: uuid.UUID
    claim_text: str
    category: str
    status: ClaimStatusValue
    machine_status: MachineStatus
    confidence: float | None
    source_url: str | None
    source_excerpt: str | None
    execution_id: uuid.UUID | None
    research_id: uuid.UUID | None
    reviewed_by_id: uuid.UUID | None
    reviewed_at: datetime | None
    edited: bool
    flags: list[ClaimFlag] = []
    created_at: datetime
    updated_at: datetime


class ClaimPage(BaseModel):
    items: list[ClaimRead]
    total: int
    limit: int
    offset: int


class ClaimUpdate(BaseModel):
    """A user's review. ``reopen`` drops a confirm or reject and restores the agent's status."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["confirmed", "rejected", "reopen"] | None = None
    claim_text: str | None = Field(default=None, min_length=1, max_length=2000)
    category: str | None = Field(
        default=None, min_length=1, max_length=50, pattern=CATEGORY_PATTERN
    )

    @model_validator(mode="after")
    def _not_empty(self) -> Self:
        if self.status is None and self.claim_text is None and self.category is None:
            raise ValueError("give at least one of status, claim_text, category")
        if self.claim_text is not None and not self.claim_text.strip():
            raise ValueError("claim_text must not be blank")
        return self
