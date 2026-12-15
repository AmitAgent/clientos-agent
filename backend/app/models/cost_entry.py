"""Cost ledger (19B): one row per cost, in the currency it was incurred in.

Rows are synced from what the system already tracks (``services/costs.py``): AI inference from
agent executions (USD), discovery runs (USD), and messages and calls by channel at the configured
rates (``EMAIL_COST_USD``, ``WHATSAPP_COST_INR``, the SMS cost stored on each sent SMS, and
``VOICE_COST_INR_PER_MINUTE``). The owner adds anything else by hand (``manual``). Each synced
row names its source (``source_type``, ``source_id``), unique per workspace, so syncing again
updates rather than duplicates.

No currency is ever converted: totals are reported per currency.
"""

import uuid
from datetime import date
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import Date, ForeignKey, Index, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class CostCategory(StrEnum):
    INFERENCE = "inference"
    DISCOVERY = "discovery"
    EMAIL = "email"
    WHATSAPP = "whatsapp"
    SMS = "sms"
    VOICE = "voice"
    MANUAL = "manual"


class CostEntry(TenantScopedMixin, Model):
    __tablename__ = "cost_entries"
    __table_args__ = (
        Index(
            "uq_cost_entries_source",
            "workspace_id",
            "source_type",
            "source_id",
            unique=True,
            postgresql_where="source_id IS NOT NULL",
        ),
        Index("ix_cost_entries_day", "workspace_id", "occurred_on"),
    )

    occurred_on: Mapped[date] = mapped_column(Date)
    category: Mapped[str] = mapped_column(String(20))
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 8))  # as precise as executions
    currency: Mapped[str] = mapped_column(String(3))
    source_type: Mapped[str] = mapped_column(String(30))
    source_id: Mapped[uuid.UUID | None] = mapped_column(default=None)
    organization_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("organizations.id", ondelete="SET NULL"), default=None, index=True
    )
    campaign_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("campaigns.id", ondelete="SET NULL"), default=None
    )
    note: Mapped[str] = mapped_column(Text, default="")
