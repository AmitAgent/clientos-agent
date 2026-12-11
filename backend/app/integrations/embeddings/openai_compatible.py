"""Embeddings over the OpenAI-compatible ``POST {base}/embeddings`` API (5A).

Works with OpenAI itself (default: ``text-embedding-3-small``, 1536 dimensions) and with any
provider that offers the same request and response shape at another base URL. Configuration:

* ``EMBEDDING_PROVIDER=openai``
* ``EMBEDDING_API_KEY`` (environment only; sent as a bearer token, never logged)
* ``EMBEDDING_API_BASE`` (default ``https://api.openai.com/v1``)
* ``EMBEDDING_MODEL`` and ``EMBEDDING_DIMENSIONS`` (sent as ``dimensions`` when set, which
  ``text-embedding-3-*`` models use to shorten vectors)
* ``EMBEDDING_USD_PER_MTOK`` for the cost estimate, ``EMBEDDING_BATCH_SIZE``,
  ``EMBEDDING_TIMEOUT_SECONDS`` and ``EMBEDDING_MAX_ATTEMPTS``.

429 and 5xx answers are retried with exponential backoff (honouring ``Retry-After``).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import httpx

from app.core.config import Settings
from app.integrations.embeddings.base import (
    EmbeddingError,
    EmbeddingResult,
    EmbedKind,
    check_vectors,
    register_embedding_provider,
)

NAME = "openai"
DEFAULT_MODEL_DIMENSIONS = {
    "text-embedding-3-small": 1536,
    "text-embedding-3-large": 3072,
    "text-embedding-ada-002": 1536,
}
RETRY_STATUSES = {408, 409, 429, 500, 502, 503, 504}
Sleep = Callable[[float], Awaitable[None]]


class OpenAICompatibleEmbeddings:
    name = NAME

    def __init__(
        self,
        api_key: str,
        *,
        model: str,
        dimensions: int,
        send_dimensions: bool,
        base_url: str = "https://api.openai.com/v1",
        usd_per_mtok: float | None = None,
        batch_size: int = 64,
        timeout_seconds: float = 30.0,
        max_attempts: int = 3,
        base_delay_seconds: float = 1.0,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        if not api_key:
            raise EmbeddingError("Embeddings need EMBEDDING_API_KEY in backend/.env.")
        self._api_key = api_key
        self.model = model
        self.dimensions = dimensions
        self._send_dimensions = send_dimensions
        self._url = base_url.rstrip("/") + "/embeddings"
        self._usd_per_mtok = usd_per_mtok
        self._batch_size = batch_size
        self._timeout = timeout_seconds
        self._max_attempts = max_attempts
        self._base_delay = base_delay_seconds
        self._transport = transport
        self._sleep = sleep

    async def embed(self, texts: Sequence[str], *, kind: EmbedKind = "document") -> EmbeddingResult:
        vectors: list[list[float]] = []
        tokens = 0
        calls = 0
        async with httpx.AsyncClient(transport=self._transport, timeout=self._timeout) as client:
            for start in range(0, len(texts), self._batch_size):
                batch = [t if t.strip() else " " for t in texts[start : start + self._batch_size]]
                data, attempts = await self._post(client, batch)
                calls += attempts
                rows = sorted(data.get("data", []), key=lambda r: r.get("index", 0))
                vectors.extend([float(x) for x in row["embedding"]] for row in rows)
                tokens += int((data.get("usage") or {}).get("prompt_tokens", 0))
        check_vectors(vectors, len(texts), self.dimensions)
        cost = None if self._usd_per_mtok is None else round(tokens * self._usd_per_mtok / 1e6, 8)
        return EmbeddingResult(vectors, self.model, input_tokens=tokens, cost_usd=cost, calls=calls)

    async def _post(
        self, client: httpx.AsyncClient, batch: list[str]
    ) -> tuple[dict[str, Any], int]:
        body: dict[str, Any] = {"model": self.model, "input": batch}
        if self._send_dimensions:
            body["dimensions"] = self.dimensions
        headers = {"Authorization": f"Bearer {self._api_key}"}
        for attempt in range(1, self._max_attempts + 1):
            try:
                response = await client.post(self._url, json=body, headers=headers)
            except httpx.TimeoutException as exc:
                if attempt == self._max_attempts:
                    raise EmbeddingError("The embedding API did not answer in time.") from exc
                await self._sleep(self._base_delay * 2 ** (attempt - 1))
                continue
            except httpx.HTTPError as exc:
                raise EmbeddingError(
                    f"Could not reach the embedding API ({type(exc).__name__})."
                ) from exc
            if response.status_code == 200:
                try:
                    return response.json(), attempt
                except ValueError as exc:
                    raise EmbeddingError("The embedding API answered with invalid JSON.") from exc
            if response.status_code in RETRY_STATUSES and attempt < self._max_attempts:
                delay = _retry_after(response) or self._base_delay * 2 ** (attempt - 1)
                await self._sleep(min(delay, 30.0))
                continue
            raise self._fail(response)
        raise EmbeddingError("The embedding API is unavailable.")  # pragma: no cover

    def _fail(self, response: httpx.Response) -> EmbeddingError:
        status = response.status_code
        detail = _message(response)
        suffix = f" ({detail})" if detail else ""
        if status in (401, 403):
            return EmbeddingError(
                f"The embedding API rejected the key ({status}). Check EMBEDDING_API_KEY."
            )
        if status in RETRY_STATUSES:
            return EmbeddingError(f"The embedding API is unavailable ({status}) after retries.")
        return EmbeddingError(f"The embedding API rejected the request ({status}){suffix}.")


def _message(response: httpx.Response) -> str | None:
    try:
        error = response.json().get("error")
    except (ValueError, AttributeError):
        return None
    if isinstance(error, dict) and isinstance(error.get("message"), str):
        return error["message"][:200]
    return None


def _retry_after(response: httpx.Response) -> float | None:
    try:
        return max(0.0, float(response.headers.get("retry-after", "")))
    except ValueError:
        return None


def _factory(settings: Settings) -> OpenAICompatibleEmbeddings:
    key = settings.embedding_api_key
    if key is None or not key.get_secret_value().strip():
        raise EmbeddingError(
            "EMBEDDING_PROVIDER=openai needs EMBEDDING_API_KEY in backend/.env. "
            "See docs/KNOWLEDGE_SETUP.md."
        )
    known = DEFAULT_MODEL_DIMENSIONS.get(settings.embedding_model)
    dimensions = settings.embedding_dimensions or known
    if dimensions is None:
        raise EmbeddingError(
            f"Set EMBEDDING_DIMENSIONS for the model '{settings.embedding_model}'."
        )
    return OpenAICompatibleEmbeddings(
        key.get_secret_value().strip(),
        model=settings.embedding_model,
        dimensions=dimensions,
        send_dimensions=settings.embedding_dimensions is not None,
        base_url=settings.embedding_api_base,
        usd_per_mtok=settings.embedding_usd_per_mtok,
        batch_size=settings.embedding_batch_size,
        timeout_seconds=settings.embedding_timeout_seconds,
        max_attempts=settings.embedding_max_attempts,
    )


register_embedding_provider(NAME, _factory)
