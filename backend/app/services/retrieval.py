"""Grounded retrieval over approved knowledge (5C).

``retrieve(session, workspace_id, query, deps, doc_type=, industry=, k=, min_score=)`` embeds the
question, searches the knowledge collection inside the workspace and returns the best chunks with a
citation each. It never generates text: agents (and the knowledge page's test box) use the chunks.

* Only **approved** documents are searched. The vector payload is filtered on ``approved`` and every
  hit is checked again against Postgres (document still exists, approved, and the hit belongs to the
  version that was indexed), so a stale payload can never leak unapproved text.
* ``doc_type`` narrows to one type or a list of types. ``industry`` returns that industry's
  documents plus the generic ones (no industry); without it every document counts.
* A chunk is used only when its cosine similarity is at least ``min_score``
  (``KNOWLEDGE_MIN_SCORE``, default 0.3). When none is, ``answerable`` is ``False`` and
  ``reason`` says why: ``no_knowledge`` (nothing approved and indexed matches the filters) or
  ``below_threshold`` (the best match is too weak). Callers must then say they do not know
  rather than guess.

Thresholds depend on the embedding model: tune ``KNOWLEDGE_MIN_SCORE`` with the knowledge page's
test box after switching models (docs/KNOWLEDGE_SETUP.md).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError
from app.models.knowledge_document import KnowledgeDocument
from app.services.knowledge import KnowledgeDeps, check_doc_type, check_industry
from app.services.tenancy import scoped_select

MAX_QUERY_CHARS = 2000
MAX_K = 50
NEAR_MISSES = 3

Reason = Literal["no_knowledge", "below_threshold"]


class RetrievalError(ValueError):
    """The request itself is invalid (empty query, bad filter); the message is safe to show."""


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    doc_type: str
    industry: str | None
    heading: str
    ordinal: int
    text: str
    score: float

    @property
    def citation(self) -> str:
        return f"{self.title} > {self.heading}" if self.heading else self.title


@dataclass
class Retrieval:
    query: str
    answerable: bool
    chunks: list[RetrievedChunk]
    min_score: float
    best_score: float | None = None
    reason: Reason | None = None
    # The strongest chunks under the threshold, for the knowledge page's test box only.
    near_misses: list[RetrievedChunk] = field(default_factory=list)


def _filters(doc_type: str | Sequence[str] | None, industry: str | None) -> dict[str, Any]:
    filters: dict[str, Any] = {"approved": True}
    if doc_type:
        types = [doc_type] if isinstance(doc_type, str) else list(doc_type)
        filters["doc_type"] = [check_doc_type(t) for t in types]
    if industry:
        filters["industry"] = [check_industry(industry), None]
    return filters


async def _current(
    session: AsyncSession, workspace_id: uuid.UUID, ids: set[uuid.UUID]
) -> dict[uuid.UUID, KnowledgeDocument]:
    if not ids:
        return {}
    rows = await session.scalars(
        scoped_select(KnowledgeDocument, workspace_id).where(KnowledgeDocument.id.in_(ids))
    )
    return {doc.id: doc for doc in rows}


async def retrieve(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    query: str,
    deps: KnowledgeDeps,
    *,
    doc_type: str | Sequence[str] | None = None,
    industry: str | None = None,
    k: int | None = None,
    min_score: float | None = None,
) -> Retrieval:
    """Raises ``RetrievalError`` for a bad request, ``EmbeddingError`` or ``VectorStoreError`` when
    the providers fail."""
    text = " ".join((query or "").split())
    if not text:
        raise RetrievalError("Ask a question to search the knowledge base.")
    if len(text) > MAX_QUERY_CHARS:
        raise RetrievalError(f"The question is longer than {MAX_QUERY_CHARS} characters.")
    limit = deps.settings.knowledge_default_k if k is None else k
    if not 1 <= limit <= MAX_K:
        raise RetrievalError(f"k must be between 1 and {MAX_K}.")
    threshold = deps.settings.knowledge_min_score if min_score is None else min_score
    try:
        filters = _filters(doc_type, industry)
    except AppError as exc:
        raise RetrievalError(exc.message) from exc

    embedded = await deps.embedder.embed([text], kind="query")
    # Ask for extra hits: some may be dropped by the Postgres check below.
    hits = await deps.store.search(
        deps.collection,
        workspace_id,
        embedded.vectors[0],
        limit=limit + MAX_K // 5 + NEAR_MISSES,
        filters=filters,
    )
    ids = {doc_id for h in hits if (doc_id := _doc_id(h.payload)) is not None}
    docs = await _current(session, workspace_id, ids)

    chunks: list[RetrievedChunk] = []
    for hit in hits:
        doc_id = _doc_id(hit.payload)
        doc = docs.get(doc_id) if doc_id else None
        if doc is None or not doc.approved or hit.payload.get("version") != doc.indexed_version:
            continue
        chunks.append(
            RetrievedChunk(
                chunk_id=hit.id,
                document_id=doc.id,
                title=doc.title,
                doc_type=doc.doc_type,
                industry=doc.industry,
                heading=str(hit.payload.get("heading") or ""),
                ordinal=int(hit.payload.get("ordinal") or 0),
                text=str(hit.payload.get("text") or ""),
                score=round(hit.score, 4),
            )
        )

    passing = [c for c in chunks if c.score >= threshold][:limit]
    result = Retrieval(
        query=text,
        answerable=bool(passing),
        chunks=passing,
        min_score=threshold,
        best_score=chunks[0].score if chunks else None,
    )
    if not passing:
        result.reason = "below_threshold" if chunks else "no_knowledge"
        result.near_misses = chunks[:NEAR_MISSES]
    return result


def _doc_id(payload: dict[str, Any]) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(payload.get("document_id")))
    except ValueError:
        return None
