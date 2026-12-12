"""Per-workspace settings edited from the Settings page (14B): send policy overrides and the last
result of each integration test. Secrets never live here; they stay in the environment."""

from typing import Any

from sqlalchemy import UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class WorkspaceSettings(TenantScopedMixin, Model):
    __tablename__ = "workspace_settings"
    __table_args__ = (UniqueConstraint("workspace_id"),)

    # Overrides of the send policy settings (8G): {"send_daily_cap": 30, ...}; absent keys use
    # the environment's value.
    policy: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict, server_default="{}")
    # {"database": {"ok": true, "at": "...", "message": "..."}, ...}
    integration_tests: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default="{}"
    )
