"""Knowledge base (5B): store documents, ingest them into the vector store, approve and delete them.

Ingestion (``ingest_document``) chunks the stored text (``services.chunking``), embeds the chunks
with the configured embedding provider and upserts them into the knowledge collection
(``knowledge_collection``). Point ids are derived from the document id and the chunk's position, so
ingesting the same document again overwrites the same points; chunks left over from a longer earlier
version are deleted. Ingesting twice is therefore idempotent.

Every point's payload carries ``document_id``, ``doc_type``, ``industry``, ``approved``,
``version``, ``ordinal``, ``heading``, ``title`` and ``text``; the store adds ``workspace_id``.
Approval is kept in Postgres and copied to the payload so retrieval can filter on it; retrieval
re-checks Postgres too.
"""

from __future__ import annotations

import hashlib
import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError
from app.integrations.embeddings.base import (
    EmbeddingError,
    EmbeddingProvider,
    get_embedding_provider,
)
from app.integrations.vector.base import (
    VectorPoint,
    VectorStore,
    VectorStoreError,
    collection_name,
    get_vector_store,
)
from app.models.knowledge_document import DocSource, DocStatus, DocType, KnowledgeDocument
from app.services.chunking import Chunk, DocFormat, chunk_document
from app.services.taxonomy import get_taxonomy

logger = logging.getLogger(__name__)

PURPOSE = "knowledge"
POINT_NAMESPACE = uuid.UUID("6f1c9a52-3d0e-4f8a-9b51-0c7a4e2d9b13")
EMBED_BATCH = 64
DOC_TYPES = [t.value for t in DocType]


@dataclass
class KnowledgeDeps:
    settings: Settings
    store: VectorStore
    embedder: EmbeddingProvider

    @property
    def collection(self) -> str:
        return knowledge_collection(self.settings, self.embedder)


def knowledge_collection(settings: Settings, embedder: EmbeddingProvider) -> str:
    return collection_name(
        settings.vector_collection_prefix, PURPOSE, embedder.model, embedder.dimensions
    )


def knowledge_deps(settings: Settings) -> KnowledgeDeps:
    """Raises ``EmbeddingError`` or ``VectorStoreError`` when the configuration is unusable."""
    return KnowledgeDeps(settings, get_vector_store(settings), get_embedding_provider(settings))


def point_id(document_id: uuid.UUID, ordinal: int) -> uuid.UUID:
    return uuid.uuid5(POINT_NAMESPACE, f"{document_id}:{ordinal}")


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def check_doc_type(doc_type: str) -> str:
    if doc_type not in DOC_TYPES:
        raise AppError(
            "invalid_doc_type", f"Document type must be one of: {', '.join(DOC_TYPES)}.", 422
        )
    return doc_type


def check_industry(industry: str | None) -> str | None:
    if industry is None or not industry.strip():
        return None
    value = industry.strip().lower()
    if get_taxonomy().get(value) is None or value == "unknown":
        raise AppError("invalid_industry", f"'{value}' is not an industry in the taxonomy.", 422)
    return value


def new_document(
    workspace_id: uuid.UUID,
    *,
    title: str,
    doc_type: str,
    industry: str | None,
    filename: str,
    fmt: DocFormat,
    text: str,
    size_bytes: int,
    pages: int | None = None,
    uploaded_by_id: uuid.UUID | None = None,
    source: DocSource = DocSource.UPLOAD,
    source_path: str | None = None,
) -> KnowledgeDocument:
    return KnowledgeDocument(
        workspace_id=workspace_id,
        title=title.strip()[:200] or filename[:200],
        doc_type=check_doc_type(doc_type),
        industry=check_industry(industry),
        filename=filename[:255],
        file_format=fmt,
        text=text,
        size_bytes=size_bytes,
        pages=pages,
        content_sha256=sha256(text),
        uploaded_by_id=uploaded_by_id,
        source=source.value,
        source_path=source_path,
        status=DocStatus.PENDING.value,
        version=1,
        approved=False,
    )


def replace_text(document: KnowledgeDocument, text: str, *, fmt: DocFormat | None = None) -> bool:
    """Put new text in place; returns False when it is unchanged. Changed text needs re-approval."""
    digest = sha256(text)
    if digest == document.content_sha256:
        return False
    document.text = text
    document.content_sha256 = digest
    document.size_bytes = len(text.encode("utf-8"))
    if fmt is not None:
        document.file_format = fmt
    document.version += 1
    document.status = DocStatus.PENDING.value
    document.error = None
    document.approved = False
    document.approved_by_id = None
    document.approved_at = None
    return True


def payload(document: KnowledgeDocument, chunk: Chunk) -> dict[str, Any]:
    return {
        "document_id": str(document.id),
        "doc_type": document.doc_type,
        "industry": document.industry,
        "approved": document.approved,
        "version": document.version,
        "ordinal": chunk.ordinal,
        "heading": chunk.heading,
        "title": document.title,
        "text": chunk.text,
        "content_hash": chunk.content_hash,
    }


@dataclass
class IngestResult:
    chunks: int
    tokens: int
    cost_usd: float | None
    removed: int


async def ingest_document(
    session: AsyncSession, document: KnowledgeDocument, deps: KnowledgeDeps
) -> IngestResult:
    """Chunk, embed and index one document, then record the outcome on it and commit.

    Raises ``EmbeddingError`` or ``VectorStoreError``; the caller decides whether to retry.
    """
    settings = deps.settings
    collection = deps.collection
    version = document.version
    chunks = chunk_document(
        document.text,
        document.file_format,  # type: ignore[arg-type]
        max_chars=settings.knowledge_chunk_chars,
        overlap=settings.knowledge_chunk_overlap,
    )
    tokens = 0
    cost: float | None = 0.0
    points: list[VectorPoint] = []
    for start in range(0, len(chunks), EMBED_BATCH):
        batch = chunks[start : start + EMBED_BATCH]
        result = await deps.embedder.embed(
            [c.embed_text(document.title) for c in batch], kind="document"
        )
        tokens += result.input_tokens
        cost = None if cost is None or result.cost_usd is None else cost + result.cost_usd
        points.extend(
            VectorPoint(point_id(document.id, c.ordinal), vector, payload(document, c))
            for c, vector in zip(batch, result.vectors, strict=True)
        )

    await deps.store.ensure_collection(collection, deps.embedder.dimensions)
    if points:
        await deps.store.upsert(collection, document.workspace_id, points)
    # Chunks of a longer earlier version, and everything in a collection we no longer use.
    previous = document.chunk_count if document.collection == collection else 0
    stale = list(range(len(chunks), previous))
    if stale:
        await deps.store.delete(
            collection,
            document.workspace_id,
            {"document_id": str(document.id), "ordinal": stale},
        )
    if document.collection and document.collection != collection:
        await deps.store.delete(
            document.collection, document.workspace_id, {"document_id": str(document.id)}
        )

    await session.refresh(document)
    if document.version != version:
        # The text changed while we worked; the job queued for the new version will index it.
        return IngestResult(len(chunks), tokens, cost, len(stale))
    if points:
        # Approval may have changed while we were indexing: the payload follows Postgres.
        await deps.store.set_payload(
            collection,
            document.workspace_id,
            {"document_id": str(document.id)},
            {"approved": document.approved},
        )
    document.status = DocStatus.INDEXED.value
    document.error = None
    document.collection = collection
    document.embedding_model = deps.embedder.model
    document.chunk_count = len(chunks)
    document.indexed_version = version
    document.indexed_at = datetime.now(UTC)
    document.embedding_tokens = tokens
    document.embedding_cost_usd = None if cost is None else Decimal(str(round(cost, 6)))
    await session.commit()
    return IngestResult(len(chunks), tokens, cost, len(stale))


async def mark_failed(session: AsyncSession, document: KnowledgeDocument, message: str) -> None:
    document.status = DocStatus.FAILED.value
    document.error = message[:2000]
    await session.commit()


async def set_approval(
    session: AsyncSession,
    document: KnowledgeDocument,
    approved: bool,
    user_id: uuid.UUID | None,
    deps: KnowledgeDeps | None,
) -> KnowledgeDocument:
    """Approve or withdraw approval. The vector payload is updated first: if the store is down
    nothing changes and the caller gets the error."""
    if document.approved == approved:
        return document
    if document.collection and document.chunk_count and deps is not None:
        await deps.store.set_payload(
            document.collection,
            document.workspace_id,
            {"document_id": str(document.id)},
            {"approved": approved},
        )
    document.approved = approved
    document.approved_by_id = user_id if approved else None
    document.approved_at = datetime.now(UTC) if approved else None
    await session.commit()
    await session.refresh(document)
    return document


async def remove_vectors(document: KnowledgeDocument, deps: KnowledgeDeps) -> None:
    collections = {c for c in (document.collection, deps.collection) if c}
    for collection in collections:
        await deps.store.delete(
            collection, document.workspace_id, {"document_id": str(document.id)}
        )


async def delete_document(
    session: AsyncSession, document: KnowledgeDocument, deps: KnowledgeDeps
) -> None:
    """Vectors first, then the row: a failure never leaves searchable chunks without a document."""
    await remove_vectors(document, deps)
    await session.delete(document)
    await session.commit()


__all__ = [
    "DOC_TYPES",
    "EmbeddingError",
    "IngestResult",
    "KnowledgeDeps",
    "VectorStoreError",
    "check_doc_type",
    "check_industry",
    "delete_document",
    "ingest_document",
    "knowledge_collection",
    "knowledge_deps",
    "mark_failed",
    "new_document",
    "point_id",
    "replace_text",
    "set_approval",
]
