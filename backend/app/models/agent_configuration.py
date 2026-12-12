"""How each agent runs in a workspace (14C): on or off, model tier, prompt versions, temperature
and autonomy. A missing row means the defaults; ``GET /agents`` seeds one per built agent."""

from typing import Any

from sqlalchemy import Float, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class AgentConfiguration(TenantScopedMixin, Model):
    __tablename__ = "agent_configurations"
    __table_args__ = (UniqueConstraint("workspace_id", "agent"),)

    agent: Mapped[str] = mapped_column(String(60))  # a key of services.agent_config.AGENTS
    enabled: Mapped[bool] = mapped_column(default=True, server_default="true")
    # fast | smart; None: each call's own tier.
    model_tier: Mapped[str | None] = mapped_column(String(10), default=None)
    # {"prompt_name": version}; absent: the version the agent asks for.
    prompt_versions: Mapped[dict[str, Any]] = mapped_column(
        JSONB, default=dict, server_default="{}"
    )
    temperature: Mapped[float | None] = mapped_column(Float, default=None)
    autonomy: Mapped[str] = mapped_column(
        String(20), default="draft_only", server_default="draft_only"
    )
