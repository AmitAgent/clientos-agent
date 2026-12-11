"""In-process vector store (5A) for tests and offline development. Same contract as Qdrant,
exact cosine search, nothing persisted. One instance per process when chosen by ``VECTOR_STORE``."""

from __future__ import annotations

import math
import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from app.core.config import Settings
from app.integrations.vector.base import (
    Filters,
    VectorHit,
    VectorPoint,
    VectorStoreError,
    check_filters,
    register_vector_store,
    require_workspace,
    stamp,
)

NAME = "memory"


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def matches(payload: Mapping[str, Any], filters: Mapping[str, Any]) -> bool:
    for key, wanted in filters.items():
        value = payload.get(key)
        options = list(wanted) if isinstance(wanted, list | tuple) else [wanted]
        if value not in options:
            return False
    return True


class MemoryVectorStore:
    name = NAME

    def __init__(self) -> None:
        self.collections: dict[str, tuple[int, dict[uuid.UUID, VectorPoint]]] = {}

    def _points(self, collection: str) -> tuple[int, dict[uuid.UUID, VectorPoint]]:
        found = self.collections.get(collection)
        if found is None:
            raise VectorStoreError(f"Collection '{collection}' does not exist.")
        return found

    def _scoped(
        self, collection: str, workspace: str, filters: dict[str, Any]
    ) -> list[VectorPoint]:
        """Like Qdrant, a collection that does not exist yet simply has no points."""
        found = self.collections.get(collection)
        if found is None:
            return []
        _, points = found
        wanted = {**filters, "workspace_id": workspace}
        return [p for p in points.values() if matches(p.payload, wanted)]

    async def ensure_collection(self, collection: str, dimensions: int) -> None:
        existing = self.collections.get(collection)
        if existing is not None and existing[0] != dimensions:
            raise VectorStoreError(
                f"Collection '{collection}' has {existing[0]} dimensions, not {dimensions}."
            )
        self.collections.setdefault(collection, (dimensions, {}))

    async def upsert(
        self, collection: str, workspace_id: uuid.UUID, points: Sequence[VectorPoint]
    ) -> None:
        workspace = require_workspace(workspace_id)
        dimensions, stored = self._points(collection)
        for point in points:
            if len(point.vector) != dimensions:
                raise VectorStoreError(
                    f"Vector of {len(point.vector)} dims, expected {dimensions}."
                )
            stored[point.id] = VectorPoint(
                point.id, list(point.vector), stamp(point.payload, workspace)
            )

    async def search(
        self,
        collection: str,
        workspace_id: uuid.UUID,
        vector: Sequence[float],
        *,
        limit: int = 10,
        filters: Filters | None = None,
        min_score: float | None = None,
    ) -> list[VectorHit]:
        workspace = require_workspace(workspace_id)
        candidates = self._scoped(collection, workspace, check_filters(filters))
        hits = [VectorHit(p.id, _cosine(vector, p.vector), dict(p.payload)) for p in candidates]
        if min_score is not None:
            hits = [h for h in hits if h.score >= min_score]
        hits.sort(key=lambda h: (-h.score, str(h.id)))
        return hits[:limit]

    async def count(
        self, collection: str, workspace_id: uuid.UUID, filters: Filters | None = None
    ) -> int:
        workspace = require_workspace(workspace_id)
        return len(self._scoped(collection, workspace, check_filters(filters)))

    async def delete(self, collection: str, workspace_id: uuid.UUID, filters: Filters) -> None:
        workspace = require_workspace(workspace_id)
        stored = self.collections.get(collection, (0, {}))[1]
        for point in self._scoped(collection, workspace, check_filters(filters, required=True)):
            del stored[point.id]

    async def set_payload(
        self,
        collection: str,
        workspace_id: uuid.UUID,
        filters: Filters,
        payload: Mapping[str, Any],
    ) -> None:
        workspace = require_workspace(workspace_id)
        updates = {k: v for k, v in payload.items() if k != "workspace_id"}
        for point in self._scoped(collection, workspace, check_filters(filters, required=True)):
            point.payload.update(updates)


_shared: MemoryVectorStore | None = None


def _factory(settings: Settings) -> MemoryVectorStore:
    global _shared
    if _shared is None:
        _shared = MemoryVectorStore()
    return _shared


register_vector_store(NAME, _factory)
