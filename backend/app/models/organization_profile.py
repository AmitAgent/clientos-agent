"""What research concluded about an organization (4D): one row per organization, kept current.

The claims stay the evidence; the profile points at the run it was last built from.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class OrganizationProfile(TenantScopedMixin, Model):
    __tablename__ = "organization_profiles"
    __table_args__ = (
        Index(
            "uq_organization_profiles_workspace_id_organization_id",
            "workspace_id",
            "organization_id",
            unique=True,
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE")
    )
    latest_research_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organization_research.id", ondelete="SET NULL"), default=None
    )
    last_researched_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), default=None
    )

    # Classification and context summary (4E). Evidence lists hold research claim ids.
    industry: Mapped[str | None] = mapped_column(String(50), default=None)  # taxonomy id
    sub_industry: Mapped[str | None] = mapped_column(String(50), default=None)
    industry_confidence: Mapped[float | None] = mapped_column(Float, default=None)
    industry_evidence: Mapped[list[str]] = mapped_column(JSONB, default=list)
    # Size as a range, e.g. 1,100 to 1,300 students. Basis "sourced" when claims state it.
    size_min: Mapped[int | None] = mapped_column(Integer, default=None)
    size_max: Mapped[int | None] = mapped_column(Integer, default=None)
    size_unit: Mapped[str | None] = mapped_column(String(30), default=None)
    size_basis: Mapped[str | None] = mapped_column(String(20), default=None)
    size_confidence: Mapped[float | None] = mapped_column(Float, default=None)
    size_evidence: Mapped[list[str]] = mapped_column(JSONB, default=list)
    # low, medium, high or unknown, with the signals behind it:
    # [{"signal": ..., "direction": "digital" | "manual", "evidence": [claim ids]}]
    digital_maturity: Mapped[str | None] = mapped_column(String(10), default=None)
    digital_signals: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # Known: [{"statement": ..., "evidence": [claim ids]}], always backed by sourced or confirmed
    # claims. Assumed: [{"statement": ..., "reason": ...}], also stored as assumption claims.
    summary_known: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    summary_assumed: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    # Why classification was skipped or limited, e.g. too few claims.
    classification_note: Mapped[str | None] = mapped_column(Text, default=None)
    classification_execution_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_executions.id", ondelete="SET NULL"), default=None
    )
    classified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)

    # Validation (4F): overall confidence in the research (0 to 1) and profile-level issues,
    # [{"code", "message"}], e.g. the site could not be reached or its domain was inferred.
    confidence: Mapped[float | None] = mapped_column(Float, default=None)
    issues: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list)
    validated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # Fingerprints of contact details a person deleted or corrected: research skips them.
    dismissed_contacts: Mapped[list[str]] = mapped_column(JSONB, default=list, server_default="[]")
