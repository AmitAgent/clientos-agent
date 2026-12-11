"""Deterministic fake embeddings (5A) for tests and offline development. No network, no cost.

Each text becomes a hashed bag of words: every lowercase word (and every pair of neighbouring words)
adds weight to one of ``dimensions`` slots chosen by a stable hash, and the vector is normalized to
length 1. Texts that share words therefore have a high cosine similarity and texts that share none
score near 0, which is enough to test retrieval end to end. It is not a language model: synonyms do
not match.
"""

from __future__ import annotations

import hashlib
import math
import re
from collections.abc import Sequence

from app.core.config import Settings
from app.integrations.embeddings.base import (
    EmbeddingResult,
    EmbedKind,
    register_embedding_provider,
)

NAME = "fake"
DEFAULT_DIMENSIONS = 256
# Very common words carry no meaning for matching.
STOPWORDS = frozenset(
    "a an and are as at be by can do does for from has have how i in is it its of on or our "
    "the their this to was we what when where which who will with you your".split()
)


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in STOPWORDS]


def _slot(token: str, dimensions: int) -> tuple[int, float]:
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
    value = int.from_bytes(digest, "big")
    return value % dimensions, 1.0 if (value >> 63) & 1 == 0 else -1.0


def fake_vector(text: str, dimensions: int = DEFAULT_DIMENSIONS) -> list[float]:
    vector = [0.0] * dimensions
    words = _words(text)
    tokens = words + [f"{a} {b}" for a, b in zip(words, words[1:], strict=False)]
    for token in tokens:
        index, sign = _slot(token, dimensions)
        vector[index] += sign
    norm = math.sqrt(sum(v * v for v in vector))
    if norm == 0:
        return vector
    return [v / norm for v in vector]


class FakeEmbeddingProvider:
    name = NAME

    def __init__(self, dimensions: int = DEFAULT_DIMENSIONS, model: str = "fake-hash") -> None:
        self.dimensions = dimensions
        self.model = model
        self.calls: list[tuple[list[str], EmbedKind]] = []

    async def embed(self, texts: Sequence[str], *, kind: EmbedKind = "document") -> EmbeddingResult:
        self.calls.append((list(texts), kind))
        vectors = [fake_vector(t, self.dimensions) for t in texts]
        tokens = sum(len(t.split()) for t in texts)
        return EmbeddingResult(vectors, self.model, input_tokens=tokens, cost_usd=0.0)


def _factory(settings: Settings) -> FakeEmbeddingProvider:
    return FakeEmbeddingProvider(settings.embedding_dimensions or DEFAULT_DIMENSIONS)


register_embedding_provider(NAME, _factory)
