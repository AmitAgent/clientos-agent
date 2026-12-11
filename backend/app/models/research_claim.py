"""Evidence and claims (3E): one statement about a subject, with where it came from.

Statuses set by agents: sourced (backed by a source URL), inferred (derived from sourced facts),
assumption (plausible but unchecked), unverified (stated somewhere without a usable source).
Statuses set only by a user: confirmed, rejected. ``machine_status`` keeps the agent's original
status so a review can be reopened. The rules are also database CHECK constraints.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import CheckConstraint, DateTime, Float, ForeignKey, Index, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class ClaimStatus(StrEnum):
    SOURCED = "sourced"
    INFERRED = "inferred"
    ASSUMPTION = "assumption"
    UNVERIFIED = "unverified"
    CONFIRMED = "confirmed"
    REJECTED = "rejected"


MACHINE_STATUSES = ("sourced", "inferred", "assumption", "unverified")
REVIEW_STATUSES = ("confirmed", "rejected")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class ResearchClaim(TenantScopedMixin, Model):
    __tablename__ = "research_claims"
    __table_args__ = (
        Index("ix_research_claims_subject", "workspace_id", "subject_type", "subject_id"),
        CheckConstraint(_in("status", MACHINE_STATUSES + REVIEW_STATUSES), name="status_known"),
        CheckConstraint(_in("machine_status", MACHINE_STATUSES), name="machine_status_known"),
        # A sourced claim always has its source.
        CheckConstraint(
            "machine_status <> 'sourced' OR source_url IS NOT NULL", name="sourced_has_url"
        ),
        # Agents never set a review status: status is either the agent's own or a review.
        CheckConstraint(
            f"status = machine_status OR {_in('status', REVIEW_STATUSES)}",
            name="status_from_agent_or_review",
        ),
        # Confirmed and rejected exist only with a review time, and only they have one.
        CheckConstraint(
            f"({_in('status', REVIEW_STATUSES)}) = (reviewed_at IS NOT NULL)",
            name="review_recorded",
        ),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)", name="confidence_range"
        ),
    )

    # What the claim is about, e.g. ("organization", <id>). Not a foreign key so any entity can
    # have claims; organization claims follow merges through a merge handler (services/claims.py).
    subject_type: Mapped[str] = mapped_column(String(50))
    subject_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    claim_text: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(50), index=True)
    status: Mapped[str] = mapped_column(String(20), index=True)
    machine_status: Mapped[str] = mapped_column(String(20))
    confidence: Mapped[float | None] = mapped_column(Float, default=None)
    source_url: Mapped[str | None] = mapped_column(String(2000), default=None)
    source_excerpt: Mapped[str | None] = mapped_column(Text, default=None)
    execution_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_executions.id", ondelete="SET NULL"), default=None, index=True
    )
    # The research run (4D) that found the claim; None for claims from elsewhere.
    research_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organization_research.id", ondelete="SET NULL"), default=None, index=True
    )
    reviewed_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # True once a user changed the text or category; the source then no longer vouches for it.
    edited: Mapped[bool] = mapped_column(default=False)
    # Problems found by research validation (4F): [{"code", "message", "related": [claim ids]}].
    # Rewritten by each validation; a flag asks a user to look, it never changes the status.
    flags: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
