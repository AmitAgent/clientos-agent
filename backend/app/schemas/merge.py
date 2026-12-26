"""Request and response schemas for the merge workflow (2G)."""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.organization import OrganizationRead

MergeableField = Literal[
    "name",
    "industry",
    "website",
    "phone_e164",
    "country",
    "state",
    "city",
    "address",
    "notes",
    "student_strength",
]
Side = Literal["winner", "loser"]


class MergeRequest(BaseModel):
    """Merge ``loser_id`` into the organization in the path.

    ``fields`` picks a side per field. A field left out keeps the winner's value, or takes the
    loser's when the winner's is blank.
    """

    model_config = ConfigDict(extra="forbid")

    loser_id: uuid.UUID
    fields: dict[MergeableField, Side] = Field(default_factory=dict)


class MergeRead(BaseModel):
    id: uuid.UUID
    winner_id: uuid.UUID
    loser_id: uuid.UUID
    winner_name: str
    loser_name: str
    merged_by_id: uuid.UUID | None
    field_choices: dict[str, Any]
    contacts_moved: int
    contacts_combined: int
    aliases_added: list[str]
    created_at: datetime
    reverted_at: datetime | None
    reverted_by_id: uuid.UUID | None


class MergeResult(BaseModel):
    merge: MergeRead
    winner: OrganizationRead
    loser: OrganizationRead
    # Revert only: what was changed after the merge and therefore left as it is.
    conflicts: list[str] = Field(default_factory=list)
