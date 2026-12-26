"""Handing a new client over to an existing product (Institute OS, phase 5).

One row per client: who will own the account, the agreed package and fees, and a checklist. The
steps themselves are in ``services/products.py``; ``checklist`` holds only what is done, as
``{step: {"at": ..., "by": ...}}``. Passwords and student records are never stored here: they
belong in the product.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Numeric, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class FeePeriod(StrEnum):
    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    YEARLY = "yearly"


class ClientOnboarding(TenantScopedMixin, Model):
    __tablename__ = "client_onboardings"

    client_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("clients.id", ondelete="CASCADE"), unique=True
    )
    product_key: Mapped[str] = mapped_column(String(50))
    # The client's person who will own the account in the product.
    owner_contact_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organization_contacts.id", ondelete="SET NULL"), default=None
    )
    package: Mapped[str | None] = mapped_column(String(200), default=None)
    # Agreed fees. Shown only with billing.view, changed only with billing.manage.
    setup_fee: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), default=None)
    recurring_fee: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), default=None)
    fee_period: Mapped[str | None] = mapped_column(String(20), default=None)
    currency: Mapped[str] = mapped_column(String(3), default="INR", server_default="INR")
    checklist: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    created_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
