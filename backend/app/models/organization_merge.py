"""Merge history (2G). One row per merge of a duplicate organization into a surviving one."""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class OrganizationMerge(TenantScopedMixin, Model):
    __tablename__ = "organization_merges"

    winner_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    loser_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    merged_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    # Which side each field was taken from: {"phone_e164": "loser", ...}.
    field_choices: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # Winner columns the merge changed, before and after. A revert restores a column only while it
    # still holds the "after" value, so later edits are never overwritten.
    winner_before: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    winner_after: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # Undo data written by each registered merge handler, keyed by table name.
    handler_data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    reverted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    reverted_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )


class OrganizationDomainAlias(TenantScopedMixin, Model):
    """Another website domain that belongs to an organization, usually inherited from a merge."""

    __tablename__ = "organization_domain_aliases"
    __table_args__ = (
        Index(
            "uq_organization_domain_aliases_workspace_id_domain",
            "workspace_id",
            "domain",
            unique=True,
        ),
    )

    organization_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("organizations.id", ondelete="CASCADE"), index=True
    )
    domain: Mapped[str] = mapped_column(String(255))
    merge_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organization_merges.id", ondelete="CASCADE"), default=None, index=True
    )
