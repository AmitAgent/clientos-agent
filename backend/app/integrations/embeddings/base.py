"""Embedding provider contract and registry (5A, AD-11).

A provider turns texts into vectors of a fixed length:

    result = await provider.embed(["chunk one", "chunk two"], kind="document")
    result.vectors      # list[list[float]], one per text, each ``provider.dimensions`` long

``kind`` is ``"document"`` for text being indexed and ``"query"`` for a search question; providers
that embed the two differently use it, others ignore it. A provider must:

* return exactly one vector per input text, in order, each ``dimensions`` long;
* batch requests itself (at most ``EMBEDDING_BATCH_SIZE`` texts per call) and retry rate limits and
  server errors with backoff;
* report tokens and an estimated cost (``None`` when no price is configured);
* raise ``EmbeddingError`` with a message that is safe to show and never contains the API key.

``EMBEDDING_PROVIDER`` picks the provider; ``fake`` is offline, free and deterministic.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Literal, Protocol, runtime_checkable

from app.core.config import Settings

EmbedKind = Literal["document", "query"]


class EmbeddingError(Exception):
    """An embedding failure with a message that is safe to show."""


@dataclass
class EmbeddingResult:
    vectors: list[list[float]]
    model: str
    input_tokens: int = 0
    cost_usd: float | None = 0.0
    calls: int = 1
    extra: dict[str, object] = field(default_factory=dict)


@runtime_checkable
class EmbeddingProvider(Protocol):
    name: str
    model: str
    dimensions: int

    async def embed(
        self, texts: Sequence[str], *, kind: EmbedKind = "document"
    ) -> EmbeddingResult: ...


EmbeddingFactory = Callable[[Settings], EmbeddingProvider]

_FACTORIES: dict[str, EmbeddingFactory] = {}
_loaded = False


def register_embedding_provider(name: str, factory: EmbeddingFactory) -> None:
    key = name.strip().lower()
    if not key:
        raise ValueError("an embedding provider needs a name")
    if key in _FACTORIES and _FACTORIES[key] is not factory:
        raise ValueError(f"embedding provider '{key}' is already registered")
    _FACTORIES[key] = factory


def _load_builtin_providers() -> None:
    global _loaded
    if _loaded:
        return
    from app.integrations.embeddings import fake, openai_compatible  # noqa: F401

    _loaded = True


def available_embedding_providers() -> list[str]:
    _load_builtin_providers()
    return sorted(_FACTORIES)


def get_embedding_provider(settings: Settings, name: str | None = None) -> EmbeddingProvider:
    _load_builtin_providers()
    key = (name or settings.embedding_provider).strip().lower()
    factory = _FACTORIES.get(key)
    if factory is None:
        listed = ", ".join(available_embedding_providers())
        raise EmbeddingError(
            f"Unknown embedding provider '{key}'. Available providers: {listed}. "
            "Check EMBEDDING_PROVIDER in backend/.env."
        )
    return factory(settings)


def check_vectors(vectors: Sequence[Sequence[float]], count: int, dimensions: int) -> None:
    """Raise ``EmbeddingError`` unless there are ``count`` vectors of ``dimensions`` each."""
    if len(vectors) != count:
        raise EmbeddingError(f"Expected {count} embeddings, got {len(vectors)}.")
    for vector in vectors:
        if len(vector) != dimensions:
            raise EmbeddingError(
                f"Expected embeddings of {dimensions} dimensions, got {len(vector)}. "
                "Check EMBEDDING_DIMENSIONS for the model in use."
            )
