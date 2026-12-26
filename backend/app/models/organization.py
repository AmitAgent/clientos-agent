import uuid
from datetime import date, datetime

from sqlalchemy import Date, DateTime, ForeignKey, Index, Integer, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class Organization(TenantScopedMixin, Model):
    __tablename__ = "organizations"
    __table_args__ = (
        # One active organization per website domain inside a workspace. Rows without a domain are
        # exempt, and so are merged rows (2G): a merged organization keeps its domain for history
        # while the surviving organization owns it through organization_domain_aliases.
        Index(
            "uq_organizations_workspace_id_normalized_domain",
            "workspace_id",
            "normalized_domain",
            unique=True,
            postgresql_where=text("normalized_domain IS NOT NULL AND merged_into_id IS NULL"),
        ),
    )

    name: Mapped[str] = mapped_column(String(300))
    normalized_name: Mapped[str] = mapped_column(String(300), index=True)
    industry: Mapped[str | None] = mapped_column(String(100), default=None)
    website: Mapped[str | None] = mapped_column(String(500), default=None)
    # 17B: the page with the organization's enquiry form, when known.
    contact_form_url: Mapped[str | None] = mapped_column(String(500), default=None)
    normalized_domain: Mapped[str | None] = mapped_column(String(255), default=None)
    country: Mapped[str | None] = mapped_column(String(100), default=None)
    state: Mapped[str | None] = mapped_column(String(100), default=None)
    city: Mapped[str | None] = mapped_column(String(100), default=None)
    address: Mapped[str | None] = mapped_column(Text, default=None)
    phone_e164: Mapped[str | None] = mapped_column(String(20), default=None)
    source: Mapped[str] = mapped_column(String(50), default="manual")
    source_ref: Mapped[str | None] = mapped_column(String(255), default=None)
    notes: Mapped[str | None] = mapped_column(Text, default=None)
    # Institute OS qualification: never estimated, so a strength always has a source.
    student_strength: Mapped[int | None] = mapped_column(Integer, default=None)
    student_strength_source: Mapped[str | None] = mapped_column(String(500), default=None)
    student_strength_verified_at: Mapped[date | None] = mapped_column(Date, default=None)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    # Set when this organization was merged into another one (2G). A merged row is kept, read-only.
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL"), default=None, index=True
    )
    merged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
