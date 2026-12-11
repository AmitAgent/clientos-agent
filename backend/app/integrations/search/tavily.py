"""Tavily web search provider (4B).

Chosen for its free tier: 1,000 API credits a month with no card. A ``basic`` search costs one
credit; ``advanced`` costs two and is not used. Pay-as-you-go is USD 0.008 per credit, which is the
default ``TAVILY_COST_PER_CALL_USD`` used for the estimate (the free tier makes the real cost 0
until the monthly credits run out). Check https://docs.tavily.com/documentation/api-credits.

The key is read from the environment only and is sent as a bearer token in the ``Authorization``
header, never in the URL, a log line or an error message.

Retries: 429 and 5xx responses and transport errors are retried with backoff, up to
``max_attempts`` requests. Every request sent is reported in ``calls_made``; only the successful
one is charged in ``estimated_cost_usd``, because Tavily bills successful requests.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlsplit

import httpx

from app.core.config import Settings
from app.integrations.search.base import (
    SearchError,
    SearchHit,
    SearchQuery,
    SearchResponse,
    register_search_provider,
)

NAME = "tavily"
SEARCH_URL = "https://api.tavily.com/search"
MAX_RESULTS_PER_REQUEST = 20
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
Sleep = Callable[[float], Awaitable[None]]


def build_body(query: SearchQuery) -> dict[str, Any]:
    body: dict[str, Any] = {
        "query": query.text,
        "max_results": min(query.max_results, MAX_RESULTS_PER_REQUEST),
        "search_depth": "basic",
        "topic": "general",
        "include_answer": False,
        "include_raw_content": False,
        "include_images": False,
    }
    if query.include_domains:
        body["include_domains"] = list(query.include_domains)
    return body


def _text(value: Any) -> str:
    return " ".join(value.split()) if isinstance(value, str) else ""


def map_results(data: dict[str, Any], limit: int) -> list[SearchHit]:
    hits: list[SearchHit] = []
    for item in data.get("results") or []:
        if not isinstance(item, dict):
            continue
        url = item.get("url")
        if not isinstance(url, str) or urlsplit(url).scheme not in {"http", "https"}:
            continue
        score = item.get("score")
        hits.append(
            SearchHit(
                url=url.strip(),
                title=_text(item.get("title"))[:500],
                snippet=_text(item.get("content"))[:1000],
                rank=len(hits) + 1,
                score=float(score) if isinstance(score, int | float) else None,
            )
        )
        if len(hits) == limit:
            break
    return hits


def _error_message(response: httpx.Response) -> str:
    try:
        payload = response.json()
        detail = payload.get("detail") if isinstance(payload, dict) else None
        if isinstance(detail, dict):
            detail = detail.get("error")
    except ValueError:
        detail = None
    status = response.status_code
    if status in (401, 403):
        hint = "Check TAVILY_API_KEY in backend/.env."
    elif status in (432, 433):
        hint = "The Tavily plan or pay-as-you-go limit is reached; wait for the monthly reset."
    elif status == 429:
        hint = "Tavily is rate limiting requests; try again shortly."
    else:
        hint = "The request was rejected."
    text = f"Tavily returned {status}. {hint}"
    return f"{text} ({str(detail)[:200]})" if isinstance(detail, str) and detail else text


class TavilySearchProvider:
    name = NAME

    def __init__(
        self,
        api_key: str,
        *,
        cost_per_call_usd: float = 0.008,
        timeout_seconds: float = 15.0,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Sleep = asyncio.sleep,
        max_attempts: int = 3,
        base_delay_seconds: float = 0.5,
    ) -> None:
        if not api_key:
            raise SearchError("Tavily search needs TAVILY_API_KEY.")
        self._api_key = api_key
        self._cost = cost_per_call_usd
        self._timeout = timeout_seconds
        self._transport = transport
        self._sleep = sleep
        self._max_attempts = max(1, max_attempts)
        self._base_delay = base_delay_seconds

    async def search(self, query: SearchQuery) -> SearchResponse:
        headers = {"Authorization": f"Bearer {self._api_key}"}
        body = build_body(query)
        sent = 0
        async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout) as client:
            for attempt in range(self._max_attempts):
                last = attempt == self._max_attempts - 1
                sent += 1
                try:
                    response = await client.post(SEARCH_URL, headers=headers, json=body)
                except httpx.TransportError as exc:
                    if last:
                        raise SearchError(f"Cannot reach Tavily ({type(exc).__name__}).") from exc
                else:
                    if response.status_code < 400:
                        try:
                            data = response.json()
                        except ValueError as exc:
                            raise SearchError(
                                "Tavily returned a response that is not JSON."
                            ) from exc
                        return SearchResponse(
                            query=query,
                            provider=NAME,
                            hits=map_results(
                                data if isinstance(data, dict) else {}, query.max_results
                            ),
                            calls_made=sent,
                            estimated_cost_usd=self._cost,
                        )
                    if response.status_code not in RETRY_STATUSES or last:
                        raise SearchError(_error_message(response))
                await self._sleep(self._base_delay * 2**attempt)
        raise AssertionError("unreachable")


def _factory(settings: Settings) -> TavilySearchProvider:
    key = settings.tavily_api_key
    if key is None or not key.get_secret_value().strip():
        raise SearchError(
            "Tavily search needs TAVILY_API_KEY in backend/.env. See docs/SEARCH_SETUP.md."
        )
    return TavilySearchProvider(
        key.get_secret_value().strip(),
        cost_per_call_usd=settings.tavily_cost_per_call_usd,
        timeout_seconds=settings.search_timeout_seconds,
    )


register_search_provider(NAME, _factory)
