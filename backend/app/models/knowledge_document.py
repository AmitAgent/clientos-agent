"""Company knowledge documents (5B).

A document holds the text extracted from an uploaded file; ingestion chunks it and indexes the
chunks in the vector store (one point per chunk, payload ``document_id``). Only documents a person
approved are searchable (5C checks ``approved`` both in the vector payload and here). Replacing the
text bumps ``version`` and clears the approval, so changed knowledge is reviewed again.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Model, TenantScopedMixin


class DocType(StrEnum):
    COMPANY_PROFILE = "company_profile"
    SERVICES = "services"
    PRICING_POLICY = "pricing_policy"
    SECURITY_PRIVACY = "security_privacy"
    FAQ = "faq"
    CAPABILITIES = "capabilities"
    CASE_STUDY = "case_study"
    INDUSTRY_NOTES = "industry_notes"
    OBJECTIONS = "objections"  # approved answers to common objections (11F)
    OTHER = "other"


class DocStatus(StrEnum):
    PENDING = "pending"  # uploaded, waiting for the ingest job
    INDEXING = "indexing"
    INDEXED = "indexed"
    FAILED = "failed"


class DocSource(StrEnum):
    UPLOAD = "upload"
    COMPANY_FILE = (
        "company_file"  # knowledge/company/*.md, imported by `make knowledge-import` (5E)
    )


class KnowledgeDocument(TenantScopedMixin, Model):
    __tablename__ = "knowledge_documents"
    __table_args__ = (
        Index("ix_knowledge_documents_ws_type", "workspace_id", "doc_type"),
        # A company file is imported once per workspace and updated in place afterwards.
        Index(
            "uq_knowledge_documents_ws_source_path",
            "workspace_id",
            "source_path",
            unique=True,
            postgresql_where="source_path IS NOT NULL",
        ),
    )

    title: Mapped[str] = mapped_column(String(200))
    doc_type: Mapped[str] = mapped_column(String(40), default=DocType.OTHER.value)
    # A taxonomy industry id (knowledge/taxonomy.yaml) when the document only applies to one.
    industry: Mapped[str | None] = mapped_column(String(60), default=None)
    source: Mapped[str] = mapped_column(String(20), default=DocSource.UPLOAD.value)
    source_path: Mapped[str | None] = mapped_column(String(300), default=None)
    filename: Mapped[str] = mapped_column(String(255))
    file_format: Mapped[str] = mapped_column(String(20))  # markdown, text or pdf
    size_bytes: Mapped[int] = mapped_column(Integer, default=0)
    pages: Mapped[int | None] = mapped_column(Integer, default=None)
    content_sha256: Mapped[str] = mapped_column(String(64))
    text: Mapped[str] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, default=1)

    status: Mapped[str] = mapped_column(String(20), default=DocStatus.PENDING.value, index=True)
    error: Mapped[str | None] = mapped_column(Text, default=None)
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL"), default=None
    )
    # What is in the vector store: which collection and model, how many chunks, of which version.
    collection: Mapped[str | None] = mapped_column(String(200), default=None)
    embedding_model: Mapped[str | None] = mapped_column(String(120), default=None)
    chunk_count: Mapped[int] = mapped_column(Integer, default=0)
    indexed_version: Mapped[int | None] = mapped_column(Integer, default=None)
    indexed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    embedding_tokens: Mapped[int] = mapped_column(Integer, default=0)
    embedding_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6), default=Decimal("0"))

    approved: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    approved_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=None)
    uploaded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), default=None
    )
