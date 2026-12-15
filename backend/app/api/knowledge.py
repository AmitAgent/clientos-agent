"""Knowledge base API (5B, 5C): upload, list, read, approve, reindex, delete and search documents.

Everything is under ``/knowledge`` and scoped to the caller's workspace. Uploads are stored at once
and indexed by the ``ingest_document`` job; a document is searchable only once it is indexed and a
person has approved it.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, Request, Response, UploadFile
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import CurrentUser, CurrentWorkspace
from app.core.config import Settings
from app.core.errors import AppError
from app.core.permissions import Authorized
from app.db.session import get_session
from app.integrations.embeddings.base import EmbeddingError
from app.integrations.vector.base import VectorStoreError
from app.jobs.ingest_document import INGEST_JOB
from app.models.job import Job, JobStatus
from app.models.knowledge_document import DocStatus, KnowledgeDocument
from app.models.workspace import Workspace
from app.schemas.knowledge import (
    ApprovalUpdate,
    KnowledgeConfig,
    KnowledgeDocumentDetail,
    KnowledgeDocumentList,
    KnowledgeDocumentRead,
    RetrievedChunkRead,
    SearchRequest,
    SearchResult,
)
from app.services.jobs import enqueue_job
from app.services.knowledge import (
    DOC_TYPES,
    KnowledgeDeps,
    delete_document,
    knowledge_deps,
    new_document,
    set_approval,
)
from app.services.knowledge_files import KnowledgeFileError, read_knowledge_file
from app.services.retrieval import RetrievalError, RetrievedChunk, retrieve
from app.services.taxonomy import get_taxonomy
from app.services.tenancy import get_scoped, scoped_select

router = APIRouter(prefix="/knowledge", tags=["knowledge"], dependencies=Authorized)

Session = Annotated[AsyncSession, Depends(get_session)]
ACTIVE = {DocStatus.PENDING.value, DocStatus.INDEXING.value}


def deps_or_error(settings: Settings) -> KnowledgeDeps:
    try:
        return knowledge_deps(settings)
    except (EmbeddingError, VectorStoreError) as exc:
        raise AppError("knowledge_unavailable", str(exc), 400) from exc


def unavailable(exc: Exception) -> AppError:
    return AppError("knowledge_unavailable", str(exc), 503)


async def get_document(
    session: AsyncSession, workspace: Workspace, document_id: uuid.UUID
) -> KnowledgeDocument:
    document = await get_scoped(session, KnowledgeDocument, document_id, workspace.id)
    if document is None:
        raise AppError("not_found", "Document not found.", 404)
    return document


async def reconcile(session: AsyncSession, document: KnowledgeDocument) -> None:
    """A document whose job failed outside the handler (crash, lost worker) shows as failed."""
    if document.status not in ACTIVE or document.job_id is None:
        return
    job = await session.get(Job, document.job_id)
    if job is not None and job.status == JobStatus.FAILED.value:
        document.status = DocStatus.FAILED.value
        document.error = document.error or job.error or "Indexing failed."
        await session.commit()
        await session.refresh(document)  # updated_at is set by the database


def read(document: KnowledgeDocument, settings: Settings) -> KnowledgeDocumentRead:
    current_model: str | None
    try:
        current_model = knowledge_deps(settings).embedder.model
    except (EmbeddingError, VectorStoreError):
        current_model = None
    indexed = document.indexed_version is not None
    needs_reindex = indexed and (
        document.indexed_version != document.version
        or (current_model is not None and document.embedding_model != current_model)
    )
    data = {
        name: getattr(document, name)
        for name in KnowledgeDocumentRead.model_fields
        if name not in {"needs_reindex", "searchable", "embedding_cost_usd"}
    }
    cost = document.embedding_cost_usd
    return KnowledgeDocumentRead(
        **data,
        embedding_cost_usd=None if cost is None else float(cost),
        needs_reindex=needs_reindex,
        searchable=document.approved
        and document.indexed_version == document.version
        and document.status == DocStatus.INDEXED.value,
    )


async def queue_ingest(session: AsyncSession, document: KnowledgeDocument) -> KnowledgeDocument:
    document.status = DocStatus.PENDING.value
    document.error = None
    await session.commit()
    job = await enqueue_job(
        session,
        document.workspace_id,
        INGEST_JOB,
        {"document_id": str(document.id), "version": document.version},
    )
    document.job_id = job.id
    await session.commit()
    await session.refresh(document)
    return document


@router.get("/config", response_model=KnowledgeConfig)
async def knowledge_config(request: Request, workspace: CurrentWorkspace) -> KnowledgeConfig:
    """What the knowledge base uses, and whether it is usable, for the knowledge page."""
    settings: Settings = request.app.state.settings
    problem = None
    deps = None
    try:
        deps = knowledge_deps(settings)
    except (EmbeddingError, VectorStoreError) as exc:
        problem = str(exc)
    taxonomy = get_taxonomy()
    return KnowledgeConfig(
        embedding_provider=settings.embedding_provider,
        embedding_model=deps.embedder.model if deps else None,
        dimensions=deps.embedder.dimensions if deps else None,
        vector_store=settings.vector_store,
        collection=deps.collection if deps else None,
        available=deps is not None,
        problem=problem,
        min_score=settings.knowledge_min_score,
        default_k=settings.knowledge_default_k,
        chunk_chars=settings.knowledge_chunk_chars,
        chunk_overlap=settings.knowledge_chunk_overlap,
        max_upload_bytes=settings.knowledge_max_upload_bytes,
        doc_types=DOC_TYPES,
        industries=[i.id for i in taxonomy.industries if i.id != "unknown"],
    )


@router.get("/documents", response_model=KnowledgeDocumentList)
async def list_documents(
    request: Request, workspace: CurrentWorkspace, session: Session
) -> KnowledgeDocumentList:
    rows = list(
        await session.scalars(
            scoped_select(KnowledgeDocument, workspace.id).order_by(
                KnowledgeDocument.created_at.desc(), KnowledgeDocument.title
            )
        )
    )
    for document in rows:
        await reconcile(session, document)
    settings = request.app.state.settings
    return KnowledgeDocumentList(items=[read(d, settings) for d in rows], total=len(rows))


@router.post("/documents", response_model=KnowledgeDocumentRead, status_code=202)
async def upload_document(
    request: Request,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
    file: Annotated[UploadFile, File()],
    doc_type: Annotated[str, Form()] = "other",
    title: Annotated[str | None, Form()] = None,
    industry: Annotated[str | None, Form()] = None,
) -> KnowledgeDocumentRead:
    """Store an uploaded .md, .txt or text .pdf and queue it for indexing (not yet approved)."""
    settings: Settings = request.app.state.settings
    deps_or_error(settings)  # refuse now, not in the worker, when indexing cannot work
    limit = settings.knowledge_max_upload_bytes
    data = await file.read(limit + 1)
    if len(data) > limit:
        raise AppError("file_too_large", f"The file is larger than {limit // 1_000_000} MB.", 413)
    filename = (file.filename or "document").rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    try:
        parsed = read_knowledge_file(filename, data)
    except KnowledgeFileError as exc:
        raise AppError("invalid_file", str(exc), 422) from exc
    stem = filename.rsplit(".", 1)[0].replace("_", " ").replace("-", " ").strip()
    document = new_document(
        workspace.id,
        title=(title or "").strip() or stem.capitalize() or "Untitled",
        doc_type=doc_type,
        industry=industry,
        filename=filename,
        fmt=parsed.fmt,
        text=parsed.text,
        size_bytes=len(data),
        pages=parsed.pages,
        uploaded_by_id=user.id,
    )
    session.add(document)
    await session.commit()
    document = await queue_ingest(session, document)
    return read(document, settings)


@router.get("/documents/{document_id}", response_model=KnowledgeDocumentDetail)
async def get_document_detail(
    document_id: uuid.UUID, request: Request, workspace: CurrentWorkspace, session: Session
) -> KnowledgeDocumentDetail:
    document = await get_document(session, workspace, document_id)
    await reconcile(session, document)
    summary = read(document, request.app.state.settings)
    return KnowledgeDocumentDetail(**summary.model_dump(), text=document.text)


@router.post(
    "/documents/{document_id}/reindex", response_model=KnowledgeDocumentRead, status_code=202
)
async def reindex_document(
    document_id: uuid.UUID, request: Request, workspace: CurrentWorkspace, session: Session
) -> KnowledgeDocumentRead:
    """Index the document again (after a failure, a chunking change or a new embedding model)."""
    settings = request.app.state.settings
    deps_or_error(settings)
    document = await get_document(session, workspace, document_id)
    await reconcile(session, document)
    if document.status in ACTIVE:
        raise AppError("indexing_in_progress", "This document is already being indexed.", 409)
    document = await queue_ingest(session, document)
    return read(document, settings)


@router.post("/documents/{document_id}/approval", response_model=KnowledgeDocumentRead)
async def update_approval(
    document_id: uuid.UUID,
    body: ApprovalUpdate,
    request: Request,
    workspace: CurrentWorkspace,
    user: CurrentUser,
    session: Session,
) -> KnowledgeDocumentRead:
    """Approve a document (its chunks become searchable once indexed) or withdraw approval."""
    settings = request.app.state.settings
    document = await get_document(session, workspace, document_id)
    deps = None
    if document.collection and document.chunk_count:
        deps = deps_or_error(settings)
    try:
        document = await set_approval(session, document, body.approved, user.id, deps)
    except VectorStoreError as exc:
        raise unavailable(exc) from exc
    return read(document, settings)


@router.delete("/documents/{document_id}", status_code=204)
async def remove_document(
    document_id: uuid.UUID, request: Request, workspace: CurrentWorkspace, session: Session
) -> Response:
    """Delete the document and its vectors. If the vector store is down nothing is deleted."""
    document = await get_document(session, workspace, document_id)
    deps = deps_or_error(request.app.state.settings)
    try:
        await delete_document(session, document, deps)
    except VectorStoreError as exc:
        raise unavailable(exc) from exc
    return Response(status_code=204)


def chunk_read(chunk: RetrievedChunk) -> RetrievedChunkRead:
    return RetrievedChunkRead(
        chunk_id=chunk.chunk_id,
        document_id=chunk.document_id,
        title=chunk.title,
        doc_type=chunk.doc_type,
        industry=chunk.industry,
        heading=chunk.heading,
        ordinal=chunk.ordinal,
        text=chunk.text,
        score=chunk.score,
        citation=chunk.citation,
    )


@router.post("/search", response_model=SearchResult)
async def search_knowledge(
    body: SearchRequest, request: Request, workspace: CurrentWorkspace, session: Session
) -> SearchResult:
    """Retrieve approved chunks for a question, with scores and an explicit answerable flag."""
    deps = deps_or_error(request.app.state.settings)
    try:
        result = await retrieve(
            session,
            workspace.id,
            body.query,
            deps,
            doc_type=body.doc_type,
            industry=body.industry,
            k=body.k,
            min_score=body.min_score,
        )
    except RetrievalError as exc:
        raise AppError("invalid_query", str(exc), 422) from exc
    except (EmbeddingError, VectorStoreError) as exc:
        raise unavailable(exc) from exc
    return SearchResult(
        query=result.query,
        answerable=result.answerable,
        reason=result.reason,
        min_score=result.min_score,
        best_score=result.best_score,
        chunks=[chunk_read(c) for c in result.chunks],
        near_misses=[chunk_read(c) for c in result.near_misses],
    )
