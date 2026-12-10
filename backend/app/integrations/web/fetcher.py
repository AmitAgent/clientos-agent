"""Safe page fetching with extraction and caching (4A).

    page = await get_web_fetcher().fetch_page("https://school.example/about")
    page.title, page.text, page.links, page.from_cache

Every request, including each redirect hop and robots.txt itself:

* is http or https on an allowed port (``WEB_FETCH_ALLOWED_PORTS``), with no credentials in the URL;
* goes only to a host whose addresses are all public. The fetcher connects to the address it
  checked, sending the hostname as Host and TLS SNI, so DNS rebinding cannot redirect it;
* is allowed by the site's robots.txt for ``WEB_FETCH_USER_AGENT`` (RFC 9309: a 4xx robots.txt
  allows everything, an unreachable one or a 5xx disallows everything);
* waits ``WEB_FETCH_MIN_INTERVAL_SECONDS`` (or the site's Crawl-delay, at most 30 s) after the last
  request to the same host. The limit is per process;
* stops after ``WEB_FETCH_TIMEOUT_SECONDS`` in total and ``WEB_FETCH_MAX_BYTES`` of body.

Only HTML and plain text are accepted, and only a 2xx final response is a page. Successful
fetches are cached in ``fetched_pages`` for ``WEB_FETCH_CACHE_TTL_HOURS``; failures are not cached.
No JavaScript is run.
"""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from email.message import Message as HeaderParser
from typing import Any
from urllib.parse import urljoin
from urllib.robotparser import RobotFileParser

import httpx
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings, get_settings
from app.db.session import get_sessionmaker
from app.integrations.web.extract import Extracted, extract_html, extract_plain
from app.integrations.web.safety import (
    Resolver,
    Target,
    UnsafeURL,
    check_target,
    parse_url,
    system_resolver,
)
from app.models.fetched_page import FetchedPage

logger = logging.getLogger(__name__)

SessionFactory = Callable[[], AsyncSession]
HTML_TYPES = {"text/html", "application/xhtml+xml"}
TEXT_TYPES = {"text/plain"}
REDIRECTS = {301, 302, 303, 307, 308}
ROBOTS_MAX_BYTES = 500_000
ROBOTS_TTL_SECONDS = 3600.0
MAX_CRAWL_DELAY = 30.0


class FetchError(Exception):
    """A page could not be fetched. ``code`` is stable; ``message`` is safe to show."""

    def __init__(self, code: str, message: str, url: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.url = url
        self.status_code = status_code


@dataclass(frozen=True)
class PageContent:
    url: str
    final_url: str
    status_code: int
    content_type: str
    title: str | None
    text: str
    links: list[dict[str, Any]]
    content_hash: str
    byte_size: int
    fetched_at: datetime
    from_cache: bool = False

    @classmethod
    def from_row(cls, row: FetchedPage, from_cache: bool) -> PageContent:
        return cls(
            url=row.url,
            final_url=row.final_url,
            status_code=row.status_code,
            content_type=row.content_type,
            title=row.title,
            text=row.text,
            links=list(row.links),
            content_hash=row.content_hash,
            byte_size=row.byte_size,
            fetched_at=row.fetched_at,
            from_cache=from_cache,
        )


@dataclass
class _Response:
    status_code: int
    headers: httpx.Headers
    body: bytes


@dataclass
class _Robots:
    parser: RobotFileParser
    expires: float


@dataclass
class _HostClock:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    next_allowed: float = 0.0


def _media_type(content_type: str) -> tuple[str, str | None]:
    header = HeaderParser()
    header["content-type"] = content_type or "application/octet-stream"
    charset = header.get_param("charset")
    return header.get_content_type(), charset if isinstance(charset, str) else None


class WebFetcher:
    """Keep one per process (``get_web_fetcher``): robots.txt and rate limits live on it."""

    def __init__(
        self,
        settings: Settings,
        *,
        resolver: Resolver = system_resolver,
        session_factory: SessionFactory | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.settings = settings
        self.resolver = resolver
        self.session_factory = session_factory or get_sessionmaker()
        self.transport = transport
        self._robots: dict[str, _Robots] = {}
        self._hosts: dict[str, _HostClock] = {}

    # --- public API -------------------------------------------------------------------------

    async def fetch_page(
        self, url: str, *, max_age: timedelta | None = None, force: bool = False
    ) -> PageContent:
        """Clean text for ``url``, from the cache when it is younger than ``max_age`` (default
        ``WEB_FETCH_CACHE_TTL_HOURS``), else fetched. ``force`` always fetches."""
        target = self._parse(url)
        if not force:
            cached = await self._cached(target.url, max_age)
            if cached is not None:
                return PageContent.from_row(cached, from_cache=True)

        response, final = await self._get(target, self.settings.web_fetch_max_bytes, robots=True)
        if not 200 <= response.status_code < 300:
            raise FetchError(
                "http_error",
                f"{final.url} answered HTTP {response.status_code}.",
                target.url,
                response.status_code,
            )
        media_type, charset = _media_type(response.headers.get("content-type", ""))
        extracted: Extracted
        if media_type in HTML_TYPES:
            extracted = extract_html(response.body, final.url, charset)
        elif media_type in TEXT_TYPES:
            extracted = extract_plain(response.body, charset)
        else:
            raise FetchError(
                "unsupported_content_type",
                f"{final.url} is {media_type}; only HTML and plain text are fetched.",
                target.url,
            )
        row = await self._store(target.url, final.url, response, media_type, extracted)
        return PageContent.from_row(row, from_cache=False)

    async def is_allowed(self, url: str) -> bool:
        """Whether robots.txt lets this bot fetch ``url`` (fetches robots.txt when needed)."""
        target = self._parse(url)
        robots = await self._robots_for(target)
        return robots.can_fetch(self.settings.web_fetch_user_agent, target.url)

    # --- cache ------------------------------------------------------------------------------

    async def _cached(self, url: str, max_age: timedelta | None) -> FetchedPage | None:
        age = (
            max_age
            if max_age is not None
            else timedelta(hours=self.settings.web_fetch_cache_ttl_hours)
        )
        async with self.session_factory() as session:
            return await session.scalar(
                select(FetchedPage).where(
                    FetchedPage.url == url, FetchedPage.fetched_at >= datetime.now(UTC) - age
                )
            )

    async def _store(
        self, url: str, final_url: str, response: _Response, media_type: str, page: Extracted
    ) -> FetchedPage:
        values = {
            "url": url,
            "final_url": final_url,
            "status_code": response.status_code,
            "content_type": media_type,
            "title": page.title,
            "text": page.text,
            "links": page.links,
            "content_hash": hashlib.sha256(page.text.encode("utf-8")).hexdigest(),
            "byte_size": len(response.body),
            "fetched_at": datetime.now(UTC),
        }
        update = {k: v for k, v in values.items() if k != "url"} | {"updated_at": datetime.now(UTC)}
        statement = (
            insert(FetchedPage)
            .values(**values)
            .on_conflict_do_update(index_elements=[FetchedPage.url], set_=update)
            .returning(FetchedPage)
        )
        async with self.session_factory() as session:
            row = (await session.scalars(statement)).one()
            await session.commit()
            return row

    # --- requests ---------------------------------------------------------------------------

    def _parse(self, url: str) -> Target:
        try:
            return parse_url(url)
        except UnsafeURL as exc:
            raise FetchError(exc.code, str(exc), url) from exc

    async def _get(self, target: Target, max_bytes: int, robots: bool) -> tuple[_Response, Target]:
        """GET with redirects followed by hand, so every hop is checked again."""
        current = target
        try:
            async with asyncio.timeout(self.settings.web_fetch_timeout_seconds):
                for _ in range(self.settings.web_fetch_max_redirects + 1):
                    if robots and not await self._robots_allow(current):
                        raise FetchError(
                            "robots_disallowed",
                            f"robots.txt of {current.origin} does not allow fetching "
                            f"{current.path_and_query}.",
                            target.url,
                        )
                    response = await self._request(current, max_bytes, target.url)
                    location = response.headers.get("location")
                    if response.status_code not in REDIRECTS or not location:
                        return response, current
                    current = self._parse(urljoin(current.url, location))
        except TimeoutError as exc:
            raise FetchError(
                "timeout",
                f"Fetching {target.url} took longer than "
                f"{self.settings.web_fetch_timeout_seconds:g} s.",
                target.url,
            ) from exc
        raise FetchError(
            "too_many_redirects",
            f"{target.url} redirected more than {self.settings.web_fetch_max_redirects} times.",
            target.url,
        )

    async def _request(self, target: Target, max_bytes: int, original: str) -> _Response:
        try:
            address = await check_target(
                target,
                self.resolver,
                self.settings.web_fetch_allowed_ports,
                self.settings.web_fetch_allow_private_networks,
            )
        except UnsafeURL as exc:
            raise FetchError(exc.code, str(exc), original) from exc

        await self._wait_for_host(target.host)
        ip_host = f"[{address}]" if ":" in address else address
        pinned = f"{target.scheme}://{ip_host}:{target.port}{target.path_and_query}"
        headers = {
            "Host": target.host_header,
            "User-Agent": self.settings.web_fetch_user_agent,
            "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9,*/*;q=0.1",
            "Accept-Language": "en;q=0.9,*;q=0.5",
        }
        extensions = {"sni_hostname": target.host} if target.scheme == "https" else {}
        started = time.monotonic()
        try:
            async with httpx.AsyncClient(
                transport=self.transport,
                trust_env=False,  # a proxy from the environment would bypass the address check
                timeout=self.settings.web_fetch_timeout_seconds,
            ) as client:
                request = client.build_request(
                    "GET", pinned, headers=headers, extensions=extensions
                )
                response = await client.send(request, stream=True)
                try:
                    declared = response.headers.get("content-length")
                    if declared and declared.isdigit() and int(declared) > max_bytes:
                        raise self._too_large(original, max_bytes)
                    body = bytearray()
                    async for chunk in response.aiter_bytes():  # decoded (gzip, br)
                        body.extend(chunk)
                        if len(body) > max_bytes:
                            raise self._too_large(original, max_bytes)
                finally:
                    await response.aclose()
        except httpx.TimeoutException as exc:
            raise FetchError("timeout", f"{target.url} did not respond in time.", original) from exc
        except httpx.HTTPError as exc:
            raise FetchError(
                "network_error", f"Could not fetch {target.url}: {type(exc).__name__}.", original
            ) from exc
        logger.info(
            "web fetch %s -> %s (%d bytes, %d ms)",
            target.url,
            response.status_code,
            len(body),
            int((time.monotonic() - started) * 1000),
        )
        return _Response(response.status_code, response.headers, bytes(body))

    def _too_large(self, url: str, max_bytes: int) -> FetchError:
        return FetchError("too_large", f"{url} is larger than {max_bytes} bytes.", url)

    async def _wait_for_host(self, host: str) -> None:
        clock = self._hosts.setdefault(host, _HostClock())
        robots = self._robots.get(host)
        interval = self.settings.web_fetch_min_interval_seconds
        if robots is not None:
            delay = robots.parser.crawl_delay(self.settings.web_fetch_user_agent)
            if delay:
                interval = max(interval, min(float(delay), MAX_CRAWL_DELAY))
        async with clock.lock:
            wait = clock.next_allowed - time.monotonic()
            if wait > 0:
                await asyncio.sleep(wait)
            clock.next_allowed = time.monotonic() + interval

    # --- robots.txt -------------------------------------------------------------------------

    async def _robots_allow(self, target: Target) -> bool:
        robots = await self._robots_for(target)
        return robots.can_fetch(self.settings.web_fetch_user_agent, target.url)

    async def _robots_for(self, target: Target) -> RobotFileParser:
        key = target.origin
        cached = self._robots.get(key)
        if cached is not None and cached.expires > time.monotonic():
            return cached.parser
        parser = RobotFileParser()
        robots_url = self._parse(f"{target.origin}/robots.txt")
        try:
            response, _ = await self._get(robots_url, ROBOTS_MAX_BYTES, robots=False)
            status = response.status_code
        except FetchError as exc:
            if exc.code in ("blocked_address", "blocked_port", "blocked_scheme", "invalid_url"):
                raise
            status = None
        if status is not None and 200 <= status < 300:
            parser.parse(response.body.decode("utf-8", errors="replace").splitlines())
        elif status is not None and 400 <= status < 500:
            parser.parse([])  # RFC 9309: no usable robots.txt, everything is allowed
        else:
            # Unreachable or a server error: assume nothing is allowed.
            parser.parse(["User-agent: *", "Disallow: /"])
        self._robots[key] = _Robots(parser, time.monotonic() + ROBOTS_TTL_SECONDS)
        # The rate limiter looks robots up by host for Crawl-delay.
        self._robots[target.host] = self._robots[key]
        return parser


_default: WebFetcher | None = None


def get_web_fetcher() -> WebFetcher:
    global _default
    if _default is None:
        _default = WebFetcher(get_settings())
    return _default
