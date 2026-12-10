"""Discovery provider contract and registry (2H, AD-11).

A provider turns :class:`DiscoveryCriteria` into :class:`DiscoveryResult`. It must:

* return at most ``criteria.quantity`` organizations, each with a stable ``source_ref``;
* set ``source`` to its registered name on every organization;
* never write to the database: saving, de-duplication and review are the caller's job (2J);
* report billable ``calls_made`` and ``estimated_cost_usd``, and set ``truncated`` when it stops
  early, so a run can enforce its cost cap (2I);
* raise :class:`DiscoveryError` with a readable message for failures the owner should see.

Providers register a factory by name with :func:`register_provider`. The one in use comes from the
``DISCOVERY_PROVIDER`` setting through :func:`get_configured_provider`.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Protocol, runtime_checkable

from app.core.config import Settings
from app.schemas.discovery import DiscoveryCriteria, DiscoveryResult


class DiscoveryError(Exception):
    """A provider failure with a message that is safe to show to the owner."""


class UnknownProviderError(DiscoveryError):
    def __init__(self, name: str, available: list[str]) -> None:
        listed = ", ".join(available) or "none"
        super().__init__(
            f"Unknown discovery provider '{name}'. Available providers: {listed}. "
            "Check DISCOVERY_PROVIDER in backend/.env."
        )
        self.name = name
        self.available = available


@runtime_checkable
class DiscoveryProvider(Protocol):
    name: str

    async def discover(self, criteria: DiscoveryCriteria) -> DiscoveryResult: ...


ProviderFactory = Callable[[Settings], DiscoveryProvider]

_FACTORIES: dict[str, ProviderFactory] = {}
_loaded = False


def register_provider(name: str, factory: ProviderFactory) -> None:
    key = name.strip().lower()
    if not key:
        raise ValueError("a discovery provider needs a name")
    if key in _FACTORIES and _FACTORIES[key] is not factory:
        raise ValueError(f"discovery provider '{key}' is already registered")
    _FACTORIES[key] = factory


def _load_builtin_providers() -> None:
    global _loaded
    if _loaded:
        return
    # Import for the side effect of registering. Add real providers here (2I).
    from app.integrations.discovery import fake, google_places  # noqa: F401

    _loaded = True


def available_providers() -> list[str]:
    _load_builtin_providers()
    return sorted(_FACTORIES)


def get_provider(name: str, settings: Settings) -> DiscoveryProvider:
    _load_builtin_providers()
    key = name.strip().lower()
    factory = _FACTORIES.get(key)
    if factory is None:
        raise UnknownProviderError(name, available_providers())
    return factory(settings)


def get_configured_provider(settings: Settings) -> DiscoveryProvider:
    return get_provider(settings.discovery_provider, settings)
