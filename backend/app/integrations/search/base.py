"""Web search provider contract, registry and call counter (4B, AD-11).

A provider turns one :class:`SearchQuery` into a :class:`SearchResponse`. It must:

* return at most ``query.max_results`` hits, ranked best first, each with an absolute http(s) URL;
* honor ``include_domains`` when it is set (only pages on those domains or their subdomains);
* never write to the database and never fetch the pages it finds (that is the web fetch tool, 4A);
* report the HTTP requests it sent in ``calls_made`` and its spend in ``estimated_cost_usd``;
* raise :class:`SearchError` with a message that is safe to show to the owner and never contains
  the API key.

Callers do not use a provider directly for a research run: they wrap it in a :class:`SearchRun`,
which counts calls and cost across queries and refuses to start a query once the per-run cap
(``SEARCH_MAX_CALLS_PER_RUN``) is reached.

Providers register a factory by name with :func:`register_search_provider`; the one in use comes
from the ``SEARCH_PROVIDER`` setting through :func:`get_configured_search_provider`.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable

from app.core.config import Settings


class SearchError(Exception):
    """A provider failure with a message that is safe to show to the owner."""


class UnknownSearchProviderError(SearchError):
    def __init__(self, name: str, available: list[str]) -> None:
        listed = ", ".join(available) or "none"
        super().__init__(
            f"Unknown search provider '{name}'. Available providers: {listed}. "
            "Check SEARCH_PROVIDER in backend/.env."
        )
        self.name = name
        self.available = available


class SearchCapReached(SearchError):
    """Raised by :class:`SearchRun` before a query that would exceed the per-run call cap."""


@dataclass(frozen=True)
class SearchQuery:
    text: str
    max_results: int = 10
    # Restrict results to these domains (and their subdomains). Empty means the whole web.
    include_domains: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not self.text.strip():
            raise ValueError("a search query needs text")
        if self.max_results < 1:
            raise ValueError("max_results must be at least 1")


@dataclass(frozen=True)
class SearchHit:
    url: str
    title: str
    snippet: str
    rank: int  # 1-based position in the provider's ranking
    score: float | None = None


@dataclass
class SearchResponse:
    query: SearchQuery
    provider: str
    hits: list[SearchHit] = field(default_factory=list)
    calls_made: int = 1
    estimated_cost_usd: float = 0.0


@runtime_checkable
class SearchProvider(Protocol):
    name: str

    async def search(self, query: SearchQuery) -> SearchResponse: ...


@dataclass
class SearchRun:
    """Counts calls and estimated cost across the queries of one run and enforces the cap."""

    provider: SearchProvider
    max_calls: int
    calls_made: int = 0
    estimated_cost_usd: float = 0.0
    queries: list[str] = field(default_factory=list)

    @property
    def remaining_calls(self) -> int:
        return max(0, self.max_calls - self.calls_made)

    async def search(self, query: SearchQuery) -> SearchResponse:
        if self.remaining_calls <= 0:
            raise SearchCapReached(
                f"The search call cap for this run ({self.max_calls}) is reached. "
                "Raise SEARCH_MAX_CALLS_PER_RUN to allow more."
            )
        self.queries.append(query.text)
        try:
            response = await self.provider.search(query)
        except SearchError:
            # A failed request still counts: it may have been billed and it used the slot.
            self.calls_made += 1
            raise
        self.calls_made += max(1, response.calls_made)
        self.estimated_cost_usd = round(self.estimated_cost_usd + response.estimated_cost_usd, 6)
        return response


SearchProviderFactory = Callable[[Settings], SearchProvider]

_FACTORIES: dict[str, SearchProviderFactory] = {}
_loaded = False


def register_search_provider(name: str, factory: SearchProviderFactory) -> None:
    key = name.strip().lower()
    if not key:
        raise ValueError("a search provider needs a name")
    if key in _FACTORIES and _FACTORIES[key] is not factory:
        raise ValueError(f"search provider '{key}' is already registered")
    _FACTORIES[key] = factory


def _load_builtin_providers() -> None:
    global _loaded
    if _loaded:
        return
    # Import for the side effect of registering. Add real providers here.
    from app.integrations.search import fake, tavily  # noqa: F401

    _loaded = True


def available_search_providers() -> list[str]:
    _load_builtin_providers()
    return sorted(_FACTORIES)


def get_search_provider(name: str, settings: Settings) -> SearchProvider:
    _load_builtin_providers()
    key = name.strip().lower()
    factory = _FACTORIES.get(key)
    if factory is None:
        raise UnknownSearchProviderError(name, available_search_providers())
    return factory(settings)


def get_configured_search_provider(settings: Settings) -> SearchProvider:
    return get_search_provider(settings.search_provider, settings)
