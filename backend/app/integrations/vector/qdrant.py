"""Qdrant adapter (5A) over its REST API (``QDRANT_URL``, default ``http://127.0.0.1:6333``).

Collections use cosine distance and a keyword payload index on ``workspace_id`` marked as the tenant
key (Qdrant then stores each workspace's points together), plus keyword indexes on the keys callers
filter on (``INDEXED_KEYS``). ``QDRANT_API_KEY`` is sent as the ``api-key`` header when set. Writes
wait for Qdrant to apply them (``wait=true``), so a search right after an upsert sees the points.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from typing import Any

import httpx

from app.core.config import Settings
from app.integrations.vector.base import (
    WORKSPACE_KEY,
    Filters,
    VectorHit,
    VectorPoint,
    VectorStoreError,
    check_filters,
    register_vector_store,
    require_workspace,
    stamp,
)

NAME = "qdrant"
INDEXED_KEYS = ("document_id", "doc_type", "industry", "approved")
UPSERT_BATCH = 256


def build_filter(workspace: str, filters: Mapping[str, Any]) -> dict[str, Any]:
    must: list[dict[str, Any]] = [{"key": WORKSPACE_KEY, "match": {"value": workspace}}]
    for key, wanted in filters.items():
        options = list(wanted) if isinstance(wanted, list | tuple) else [wanted]
        values = [v for v in options if v is not None]
        should: list[dict[str, Any]] = []
        if len(values) == 1:
            should.append({"key": key, "match": {"value": values[0]}})
        elif values:
            should.append({"key": key, "match": {"any": values}})
        if None in options:
            should.append({"is_null": {"key": key}})
            should.append({"is_empty": {"key": key}})
        if len(should) == 1:
            must.append(should[0])
        else:
            must.append({"should": should})
    return {"must": must}


class QdrantVectorStore:
    name = NAME

    def __init__(
        self,
        url: str = "http://127.0.0.1:6333",
        *,
        api_key: str | None = None,
        timeout_seconds: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._url = url.rstrip("/")
        self._headers = {"api-key": api_key} if api_key else {}
        self._timeout = timeout_seconds
        self._transport = transport
        self._ready: set[str] = set()

    async def _call(
        self, method: str, path: str, body: dict[str, Any] | None = None, *, ok404: bool = False
    ) -> dict[str, Any] | None:
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=self._timeout, headers=self._headers
            ) as client:
                response = await client.request(method, f"{self._url}{path}", json=body)
        except httpx.HTTPError as exc:
            raise VectorStoreError(
                f"Cannot reach Qdrant at {self._url} ({type(exc).__name__}). "
                "Is it running? Start it with make infra-up."
            ) from exc
        if response.status_code == 404 and ok404:
            return None
        if response.status_code >= 400:
            detail = ""
            try:
                detail = str(response.json().get("status", {}).get("error", ""))[:300]
            except (ValueError, AttributeError):
                pass
            if response.status_code in (401, 403):
                raise VectorStoreError("Qdrant rejected the API key. Check QDRANT_API_KEY.")
            raise VectorStoreError(f"Qdrant answered {response.status_code}: {detail}".strip())
        return response.json()

    async def ensure_collection(self, collection: str, dimensions: int) -> None:
        if collection in self._ready:
            return
        info = await self._call("GET", f"/collections/{collection}", ok404=True)
        if info is None:
            await self._call(
                "PUT",
                f"/collections/{collection}",
                {"vectors": {"size": dimensions, "distance": "Cosine"}},
            )
            await self._index(collection, WORKSPACE_KEY, {"type": "keyword", "is_tenant": True})
            for key in INDEXED_KEYS:
                schema = "bool" if key == "approved" else "keyword"
                await self._index(collection, key, schema)
        else:
            size = info.get("result", {}).get("config", {}).get("params", {}).get("vectors", {})
            if isinstance(size, dict) and size.get("size") not in (None, dimensions):
                raise VectorStoreError(
                    f"Collection '{collection}' has {size.get('size')} dimensions, not "
                    f"{dimensions}."
                )
        self._ready.add(collection)

    async def _index(self, collection: str, key: str, schema: Any) -> None:
        await self._call(
            "PUT",
            f"/collections/{collection}/index?wait=true",
            {"field_name": key, "field_schema": schema},
        )

    async def upsert(
        self, collection: str, workspace_id: uuid.UUID, points: Sequence[VectorPoint]
    ) -> None:
        workspace = require_workspace(workspace_id)
        for start in range(0, len(points), UPSERT_BATCH):
            batch = points[start : start + UPSERT_BATCH]
            await self._call(
                "PUT",
                f"/collections/{collection}/points?wait=true",
                {
                    "points": [
                        {
                            "id": str(p.id),
                            "vector": list(p.vector),
                            "payload": stamp(p.payload, workspace),
                        }
                        for p in batch
                    ]
                },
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
        body: dict[str, Any] = {
            "query": list(vector),
            "limit": limit,
            "filter": build_filter(workspace, check_filters(filters)),
            "with_payload": True,
        }
        if min_score is not None:
            body["score_threshold"] = min_score
        data = await self._call("POST", f"/collections/{collection}/points/query", body, ok404=True)
        if data is None:
            return []
        points = data.get("result", {}).get("points", [])
        hits = []
        for point in points:
            payload = point.get("payload") or {}
            if payload.get(WORKSPACE_KEY) != workspace:  # defence in depth
                continue
            hits.append(VectorHit(uuid.UUID(str(point["id"])), float(point["score"]), payload))
        return hits

    async def count(
        self, collection: str, workspace_id: uuid.UUID, filters: Filters | None = None
    ) -> int:
        workspace = require_workspace(workspace_id)
        data = await self._call(
            "POST",
            f"/collections/{collection}/points/count",
            {"filter": build_filter(workspace, check_filters(filters)), "exact": True},
            ok404=True,
        )
        return int(data.get("result", {}).get("count", 0)) if data else 0

    async def delete(self, collection: str, workspace_id: uuid.UUID, filters: Filters) -> None:
        workspace = require_workspace(workspace_id)
        await self._call(
            "POST",
            f"/collections/{collection}/points/delete?wait=true",
            {"filter": build_filter(workspace, check_filters(filters, required=True))},
            ok404=True,
        )

    async def set_payload(
        self,
        collection: str,
        workspace_id: uuid.UUID,
        filters: Filters,
        payload: Mapping[str, Any],
    ) -> None:
        workspace = require_workspace(workspace_id)
        await self._call(
            "POST",
            f"/collections/{collection}/points/payload?wait=true",
            {
                "payload": {k: v for k, v in payload.items() if k != WORKSPACE_KEY},
                "filter": build_filter(workspace, check_filters(filters, required=True)),
            },
            ok404=True,
        )

    async def drop_collection(self, collection: str) -> None:
        """Tests and tooling only."""
        await self._call("DELETE", f"/collections/{collection}", ok404=True)
        self._ready.discard(collection)


def _factory(settings: Settings) -> QdrantVectorStore:
    key = settings.qdrant_api_key.get_secret_value() if settings.qdrant_api_key else None
    return QdrantVectorStore(
        settings.qdrant_url, api_key=key or None, timeout_seconds=settings.qdrant_timeout_seconds
    )


register_vector_store(NAME, _factory)
