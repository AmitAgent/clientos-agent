"""The agent configuration in force for the current job (14C), as a context variable.

``services.agent_config.active()`` sets it when a job starts; ``core.prompts.get_prompt`` and
``services.agent_tracking`` read it. Nothing set (a test, a script): every agent runs with its
defaults."""

from __future__ import annotations

from contextvars import ContextVar
from dataclasses import dataclass, field


@dataclass(frozen=True)
class AgentOverride:
    key: str  # the agent's key in services.agent_config.AGENTS
    name: str
    enabled: bool = True
    tier: str | None = None
    temperature: float | None = None
    prompt_versions: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class Overrides:
    by_execution: dict[str, AgentOverride] = field(default_factory=dict)
    by_key: dict[str, AgentOverride] = field(default_factory=dict)
    prompts: dict[str, int] = field(default_factory=dict)


current: ContextVar[Overrides | None] = ContextVar("agent_overrides", default=None)


def for_execution(agent: str) -> AgentOverride | None:
    """The override for an execution's agent name (``org_research.classify`` and the like)."""
    found = current.get()
    if found is None:
        return None
    if agent in found.by_execution:
        return found.by_execution[agent]
    prefix = agent.split(".", 1)[0]
    return found.by_execution.get(prefix)


def for_key(key: str) -> AgentOverride | None:
    found = current.get()
    return found.by_key.get(key) if found is not None else None


def prompt_version(name: str, default: int) -> int:
    found = current.get()
    return found.prompts.get(name, default) if found is not None else default
