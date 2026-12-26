"""Discovery contract (2H): what to look for, and what a provider returns."""

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, field_validator

from app.schemas.organization import Opt100, Opt255, Opt300, Opt500, Opt1000, _blank_to_none

MAX_QUANTITY = 100
MAX_KEYWORDS = 10
MAX_RADIUS_KM = 50

Req100 = Annotated[str, BeforeValidator(_blank_to_none), Field(min_length=1, max_length=100)]
Req200 = Annotated[str, BeforeValidator(_blank_to_none), Field(min_length=1, max_length=200)]


class SearchArea(BaseModel):
    """A circle to search in: only results inside it are kept."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    # Away from the poles, where a circle has no sensible bounding box.
    latitude: float = Field(ge=-85, le=85, allow_inf_nan=False)
    longitude: float = Field(ge=-180, le=180, allow_inf_nan=False)
    radius_km: float = Field(ge=0.5, le=MAX_RADIUS_KM, allow_inf_nan=False)


class DiscoveryCriteria(BaseModel):
    """What to discover, for example private schools in Patna.

    ``industry`` is the broad sector ("Education"), ``target_type`` the kind of organization
    ("private school"), ``location`` free text ("Patna, Bihar, India"), ``keywords`` extra terms
    ("CBSE"), and ``quantity`` the most organizations wanted. Providers may return fewer.
    With ``area`` the search covers that circle and ``location`` is only its name.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    industry: Req100
    location: Req200
    target_type: Opt100 = None
    keywords: tuple[str, ...] = Field(default=(), max_length=MAX_KEYWORDS)
    area: SearchArea | None = None
    quantity: int = Field(default=20, ge=1, le=MAX_QUANTITY)

    @field_validator("keywords", mode="before")
    @classmethod
    def _clean_keywords(cls, value: object) -> object:
        if not isinstance(value, list | tuple):
            return value
        cleaned: list[str] = []
        for item in value:
            if not isinstance(item, str):
                raise ValueError("keywords must be strings")
            word = " ".join(item.split())
            if len(word) > 50:
                raise ValueError("a keyword is longer than 50 characters")
            if word and word.casefold() not in {k.casefold() for k in cleaned}:
                cleaned.append(word)
        return tuple(cleaned)


class DiscoveredOrganization(BaseModel):
    """One organization found by a provider, not saved yet.

    Values are raw, as the provider gave them; normalization happens when it is saved (2J), the
    same way as for a manual create. ``source`` is the provider name and ``source_ref`` its stable
    id for the place, so a re-run can recognise what it found before.
    """

    model_config = ConfigDict(frozen=True)

    name: Annotated[str, Field(min_length=1, max_length=300)]
    source: Annotated[str, Field(min_length=1, max_length=50)]
    source_ref: Annotated[str, Field(min_length=1, max_length=255)]
    industry: Opt100 = None
    website: Opt500 = None
    phone: Opt100 = None
    address: Opt1000 = None
    city: Opt100 = None
    state: Opt100 = None
    country: Opt100 = None
    # Attribution text the provider's terms require next to its data, if any.
    attribution: Opt300 = None
    # Provider-specific extras that are safe to keep (no copyrighted content), for debugging.
    provider_category: Opt255 = None


class DiscoveryResult(BaseModel):
    organizations: list[DiscoveredOrganization]
    # Billable calls made and their estimated cost in USD, for the per-run cost cap (2I).
    calls_made: int = Field(default=0, ge=0)
    estimated_cost_usd: float = Field(default=0.0, ge=0)
    # True when the provider stopped early, for example at a cost or result cap.
    truncated: bool = False


class DiscoveryOutcomeRead(BaseModel):
    """What happened to one result of a run (2J)."""

    name: str
    source_ref: str
    city: str | None = None
    website: str | None = None
    status: Literal["created", "duplicate", "invalid"]
    organization_id: uuid.UUID | None = None
    duplicate_of_id: uuid.UUID | None = None
    duplicate_of_name: str | None = None
    reason: str | None = None


class DiscoveryRunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    provider: str
    criteria: DiscoveryCriteria
    status: Literal["queued", "running", "succeeded", "failed"]
    progress: int = 0
    results_count: int
    created_count: int
    duplicate_count: int
    invalid_count: int
    calls_made: int
    estimated_cost_usd: float
    truncated: bool
    stop_reason: Literal["quantity_reached", "no_more_results", "cost_cap"] | None
    status_message: str
    error: str | None
    job_id: uuid.UUID | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class DiscoveryRunDetail(DiscoveryRunRead):
    results: list[DiscoveryOutcomeRead]
