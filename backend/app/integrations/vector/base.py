"""Vector store contract (5A, AD-11): tenant-scoped upsert, search and delete.

Every operation takes a ``workspace_id`` and is confined to it:

* ``upsert`` stamps each point's payload with ``workspace_id`` (overwriting anything the caller put
  there), so a point always belongs to exactly one workspace;
* ``search``, ``count``, ``delete`` and ``set_payload`` always add ``workspace_id == <id>`` to the
  filter. Callers cannot pass ``workspace_id`` in their own filter, and ``delete`` and
  ``set_payload`` refuse an empty filter, so no call can reach another workspace's points.

Filters are a mapping of payload key to a value (equality) or a list of values (any of them).
``None`` in a list also matches points where the key is missing or null, e.g.
``{"industry": ["education", None]}`` matches education points and points without an industry.

**Collection naming** (:func:`collection_name`): ``<prefix>_<purpose>_<model>_<dimensions>``, for
example ``clientos_knowledge_text_embedding_3_small_1536``. One collection holds every workspace's
points for one embedding model; changing the model or its dimensions gives a new, empty collection,
so vectors of different models are never compared. Reindex documents after such a change.

``VECTOR_STORE`` picks the store: ``qdrant`` (default; ``QDRANT_URL``) or ``memory`` (in-process,
for tests and offline development; nothing survives a restart).
"""

from __future__ import annotations

import re
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from app.core.config import Settings

WORKSPACE_KEY = "workspace_id"
FilterValue = str | int | float | bool | None
Filters = Mapping[str, FilterValue | Sequence[FilterValue]]


class VectorStoreError(Exception):
    """A vector store failure with a message that is safe to show."""


@dataclass
class VectorPoint:
    id: uuid.UUID
    vector: list[float]
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class VectorHit:
    id: uuid.UUID
    score: float
    payload: dict[str, Any]


@runtime_checkable
class VectorStore(Protocol):
    name: str

    async def ensure_collection(self, collection: str, dimensions: int) -> None:
        """Create the collection (cosine distance) and its payload indexes if missing."""
        ...

    async def upsert(
        self, collection: str, workspace_id: uuid.UUID, points: Sequence[VectorPoint]
    ) -> None: ...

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
        """Best matches first, by cosine similarity (1 is identical)."""
        ...

    async def count(
        self, collection: str, workspace_id: uuid.UUID, filters: Filters | None = None
    ) -> int: ...

    async def delete(self, collection: str, workspace_id: uuid.UUID, filters: Filters) -> None: ...

    async def set_payload(
        self,
        collection: str,
        workspace_id: uuid.UUID,
        filters: Filters,
        payload: Mapping[str, Any],
    ) -> None: ...


def require_workspace(workspace_id: object) -> str:
    if not isinstance(workspace_id, uuid.UUID):
        raise ValueError("every vector store call needs the workspace_id as a UUID")
    return str(workspace_id)


def check_filters(filters: Filters | None, *, required: bool = False) -> dict[str, Any]:
    values = dict(filters or {})
    if WORKSPACE_KEY in values:
        raise ValueError("workspace_id is added by the vector store; do not pass it as a filter")
    if required and not values:
        raise ValueError("this call needs a filter, so it cannot touch every point")
    return values


def stamp(payload: Mapping[str, Any], workspace: str) -> dict[str, Any]:
    return {**payload, WORKSPACE_KEY: workspace}


def collection_name(prefix: str, purpose: str, model: str, dimensions: int) -> str:
    def slug(text: str) -> str:
        return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "x"

    return f"{slug(prefix)}_{slug(purpose)}_{slug(model)}_{dimensions}"


StoreFactory = Callable[[Settings], VectorStore]
_FACTORIES: dict[str, StoreFactory] = {}
_loaded = False


def register_vector_store(name: str, factory: StoreFactory) -> None:
    key = name.strip().lower()
    if key in _FACTORIES and _FACTORIES[key] is not factory:
        raise ValueError(f"vector store '{key}' is already registered")
    _FACTORIES[key] = factory


def _load_builtin_stores() -> None:
    global _loaded
    if _loaded:
        return
    from app.integrations.vector import memory, qdrant  # noqa: F401

    _loaded = True


def available_vector_stores() -> list[str]:
    _load_builtin_stores()
    return sorted(_FACTORIES)


def get_vector_store(settings: Settings, name: str | None = None) -> VectorStore:
    _load_builtin_stores()
    key = (name or settings.vector_store).strip().lower()
    factory = _FACTORIES.get(key)
    if factory is None:
        listed = ", ".join(available_vector_stores())
        raise VectorStoreError(
            f"Unknown vector store '{key}'. Available: {listed}. "
            "Check VECTOR_STORE in backend/.env."
        )
    return factory(settings)
