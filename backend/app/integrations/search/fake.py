"""Deterministic fake search provider (4B) for tests and local development.

No network and no cost. By default the same query always returns the same URLs, all on the
reserved ``.example`` top-level domain so nothing generated points at a real site:

* the organization's own site, ``https://<slug>.example/`` plus ``/about`` and ``/contact``;
* one third-party directory listing, ``https://directory.example/listing/<slug>``.

The slug comes from the quoted part of the query when there is one (``"Sunrise School" Patna``),
otherwise from the whole query. With ``include_domains`` only pages on those domains are returned.

Tests that need specific results pass ``responses``: query text to the hits to return.
"""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from app.core.config import Settings
from app.integrations.search.base import (
    SearchHit,
    SearchQuery,
    SearchResponse,
    register_search_provider,
)

NAME = "fake"
DIRECTORY_HOST = "directory.example"
OWN_PATHS = (("", "Home"), ("about", "About us"), ("contact", "Contact"))


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.casefold()).strip("-") or "org"


def _subject(query: str) -> str:
    quoted = re.search(r'"([^"]+)"', query)
    return quoted.group(1) if quoted else query


def _on_domains(url: str, domains: tuple[str, ...]) -> bool:
    host = (urlsplit(url).hostname or "").removeprefix("www.")
    return any(host == d or host.endswith(f".{d}") for d in domains)


def default_hits(query: SearchQuery) -> list[SearchHit]:
    subject = _subject(query.text)
    slug = _slug(subject)
    pages: list[tuple[str, str, str]] = [
        (f"https://{slug}.example/{path}", f"{label} | {subject}", f"{label} page of {subject}.")
        for path, label in OWN_PATHS
    ]
    pages.append(
        (
            f"https://{DIRECTORY_HOST}/listing/{slug}",
            f"{subject} - reviews, phone and address",
            f"Directory listing for {subject}.",
        )
    )
    if query.include_domains:
        pages = [p for p in pages if _on_domains(p[0], query.include_domains)]
    return [
        SearchHit(url=url, title=title, snippet=snippet, rank=i, score=round(1 - i / 10, 2))
        for i, (url, title, snippet) in enumerate(pages, start=1)
    ]


class FakeSearchProvider:
    name = NAME

    def __init__(self, responses: dict[str, list[SearchHit]] | None = None) -> None:
        self._responses = responses
        self.queries: list[SearchQuery] = []

    async def search(self, query: SearchQuery) -> SearchResponse:
        self.queries.append(query)
        if self._responses is not None:
            hits = list(self._responses.get(query.text, []))
            if query.include_domains:
                hits = [h for h in hits if _on_domains(h.url, query.include_domains)]
        else:
            hits = default_hits(query)
        return SearchResponse(
            query=query,
            provider=NAME,
            hits=hits[: query.max_results],
            calls_made=1,
            estimated_cost_usd=0.0,
        )


def _factory(settings: Settings) -> FakeSearchProvider:
    return FakeSearchProvider()


register_search_provider(NAME, _factory)
