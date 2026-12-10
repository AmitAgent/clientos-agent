"""Web search providers (4B). See base.py for the contract."""

from app.integrations.search.base import (
    SearchCapReached,
    SearchError,
    SearchHit,
    SearchProvider,
    SearchQuery,
    SearchResponse,
    SearchRun,
    UnknownSearchProviderError,
    available_search_providers,
    get_configured_search_provider,
    get_search_provider,
    register_search_provider,
)

__all__ = [
    "SearchCapReached",
    "SearchError",
    "SearchHit",
    "SearchProvider",
    "SearchQuery",
    "SearchResponse",
    "SearchRun",
    "UnknownSearchProviderError",
    "available_search_providers",
    "get_configured_search_provider",
    "get_search_provider",
    "register_search_provider",
]
