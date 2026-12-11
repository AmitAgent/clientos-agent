"""Doubles for research pipeline tests (4D-4F): a fetcher serving the sample organizations' saved
pages and an LLM that answers each page's extraction from the fixture."""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.integrations.llm.base import Message
from app.integrations.llm.fake import FakeLLMClient, ScriptItem
from app.integrations.web.fetcher import FetchError, PageContent
from tests.helpers.orgs import SampleOrg

PAGE_URL = re.compile(r"^Page URL: (\S+)$", re.MULTILINE)


def page_url_in(messages: Sequence[Message]) -> str | None:
    """The page URL of an extraction prompt (4C), or None for any other prompt."""
    match = PAGE_URL.search(messages[-1].content)
    return match.group(1) if match else None


@dataclass
class SiteFetcher:
    """Serves ``org``'s saved pages. The index page links to every other page, plus a few links
    research must skip (a PDF, a login page, another site). ``fail`` maps a page name to the error
    its fetch raises; ``extra`` adds pages by path."""

    org: SampleOrg
    fail: dict[str, FetchError] = field(default_factory=dict)
    extra: dict[str, str] = field(default_factory=dict)
    fetched: list[str] = field(default_factory=list)

    def name_of(self, url: str) -> str | None:
        base = self.org.website.rstrip("/")
        if url.rstrip("/") == base:
            return "index"
        if url.startswith(base + "/"):
            return url[len(base) + 1 :].strip("/") or "index"
        return None

    def links(self) -> list[dict[str, object]]:
        names = [n for n in [*self.org.pages, *self.extra] if n != "index"]
        links: list[dict[str, object]] = [
            {"url": self.org.page_url(n), "text": n.title(), "internal": True} for n in names
        ]
        links += [
            {"url": f"{self.org.website}/brochure.pdf", "text": "Brochure", "internal": True},
            {"url": f"{self.org.website}/login", "text": "Parent login", "internal": True},
            {"url": "https://facebook.example/page", "text": "Facebook", "internal": False},
        ]
        return links

    async def fetch_page(self, url: str) -> PageContent:
        self.fetched.append(url)
        name = self.name_of(url)
        if name in self.fail:
            raise self.fail[name]
        pages = {**self.org.pages, **self.extra}
        if name is None or name not in pages:
            raise FetchError("http_error", f"{url} answered HTTP 404.", url, 404)
        text = pages[name]
        return PageContent(
            url=url,
            final_url=url,
            status_code=200,
            content_type="text/plain",
            title=name.title(),
            text=text,
            links=self.links() if name == "index" else [],
            content_hash=hashlib.sha256(text.encode()).hexdigest(),
            byte_size=len(text),
            fetched_at=datetime.now(UTC),
        )


def site_llm(
    org: SampleOrg,
    page_reply: Callable[[SampleOrg, str], str],
    *,
    other: Callable[[Sequence[Message]], str] | None = None,
    overrides: dict[str, ScriptItem] | None = None,
    calls: int = 60,
) -> FakeLLMClient:
    """Answers each extraction with ``page_reply(org, page_name)``; ``overrides`` replaces the reply
    for a page (a string, or an exception to raise); ``other`` answers every other prompt."""
    fetcher = SiteFetcher(org)
    overrides = overrides or {}

    def answer(messages: Sequence[Message]) -> str:
        url = page_url_in(messages)
        if url is None:
            if other is None:
                raise AssertionError("unexpected prompt: " + messages[-1].content[:200])
            return other(messages)
        name = fetcher.name_of(url) or ""
        item = overrides.get(name)
        if isinstance(item, Exception):
            raise item
        if item is not None:
            return item(messages) if callable(item) else item
        return page_reply(org, name)

    return FakeLLMClient([answer] * calls)
