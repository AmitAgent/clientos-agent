"""Knowledge base API schemas (5B, 5C, 5E)."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

DocStatusLiteral = Literal["pending", "indexing", "indexed", "failed"]


class KnowledgeDocumentRead(BaseModel):
    id: uuid.UUID
    title: str
    doc_type: str
    industry: str | None
    source: str
    source_path: str | None
    filename: str
    file_format: str
    size_bytes: int
    pages: int | None
    version: int
    status: DocStatusLiteral
    error: str | None
    chunk_count: int
    indexed_version: int | None
    indexed_at: datetime | None
    embedding_model: str | None
    embedding_cost_usd: float | None
    approved: bool
    approved_at: datetime | None
    approved_by_id: uuid.UUID | None
    # True when the vectors are of an older version or another embedding model: reindex to fix.
    needs_reindex: bool
    # Approved and indexed at the current version: retrieval can return it.
    searchable: bool
    created_at: datetime
    updated_at: datetime


class KnowledgeDocumentDetail(KnowledgeDocumentRead):
    text: str


class KnowledgeDocumentList(BaseModel):
    items: list[KnowledgeDocumentRead]
    total: int


class ApprovalUpdate(BaseModel):
    approved: bool


class KnowledgeConfig(BaseModel):
    embedding_provider: str
    embedding_model: str | None
    dimensions: int | None
    vector_store: str
    collection: str | None
    available: bool
    problem: str | None
    min_score: float
    default_k: int
    chunk_chars: int
    chunk_overlap: int
    max_upload_bytes: int
    doc_types: list[str]
    industries: list[str]


class SearchRequest(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    doc_type: str | list[str] | None = None
    industry: str | None = None
    k: int | None = Field(default=None, ge=1, le=50)
    min_score: float | None = Field(default=None, ge=0, le=1)


class RetrievedChunkRead(BaseModel):
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    title: str
    doc_type: str
    industry: str | None
    heading: str
    ordinal: int
    text: str
    score: float
    citation: str


class SearchResult(BaseModel):
    query: str
    answerable: bool
    reason: Literal["no_knowledge", "below_threshold"] | None
    min_score: float
    best_score: float | None
    chunks: list[RetrievedChunkRead]
    near_misses: list[RetrievedChunkRead]
