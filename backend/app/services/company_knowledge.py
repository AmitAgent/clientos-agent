"""Import the owner's company knowledge files into the knowledge base (5E, through 5B).

Files are ``knowledge/company/*.md`` with front matter naming the title and document type::

    ---
    title: Pricing policy
    doc_type: pricing_policy
    ---
    # Pricing policy
    ...

Templates ship with ``TODO`` markers where the owner must write. A file that still contains one is
skipped (``allow_todo`` overrides), so placeholder text never reaches retrieval. Each file becomes
one document per workspace, keyed by its path: importing again updates it in place (new version,
approval cleared) when the text changed and does nothing when it did not. Imported documents are
indexed straight away and stay unapproved unless ``approve`` is set.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import BACKEND_DIR
from app.core.errors import AppError
from app.models.knowledge_document import DocSource, KnowledgeDocument
from app.services.knowledge import (
    KnowledgeDeps,
    check_doc_type,
    ingest_document,
    new_document,
    replace_text,
    set_approval,
)
from app.services.tenancy import scoped_select

COMPANY_DIR = BACKEND_DIR.parent / "knowledge" / "company"
TODO = re.compile(r"\bTODO\b")
FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n", re.DOTALL)

Outcome = Literal["created", "updated", "unchanged", "skipped_todo", "invalid"]


@dataclass(frozen=True)
class CompanyFile:
    path: str  # relative to the repository root, e.g. knowledge/company/faq.md
    title: str
    doc_type: str
    text: str
    todos: int


@dataclass(frozen=True)
class ImportResult:
    path: str
    outcome: Outcome
    message: str = ""
    document_id: uuid.UUID | None = None
    chunks: int = 0


def parse_company_file(path: Path, root: Path = COMPANY_DIR) -> CompanyFile:
    """Raises ``ValueError`` with a readable message when the front matter is missing or wrong."""
    raw = path.read_text(encoding="utf-8")
    match = FRONT_MATTER.match(raw)
    if match is None:
        raise ValueError("needs front matter with title and doc_type between --- lines")
    meta = yaml.safe_load(match.group(1)) or {}
    if not isinstance(meta, dict) or not meta.get("title") or not meta.get("doc_type"):
        raise ValueError("front matter needs title and doc_type")
    try:
        doc_type = check_doc_type(str(meta["doc_type"]))
    except AppError as exc:
        raise ValueError(exc.message) from exc
    text = raw[match.end() :].strip() + "\n"
    relative = f"knowledge/company/{path.relative_to(root).as_posix()}"
    return CompanyFile(
        relative, str(meta["title"]).strip(), doc_type, text, len(TODO.findall(text))
    )


async def import_company_files(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    deps: KnowledgeDeps,
    *,
    root: Path = COMPANY_DIR,
    approve: bool = False,
    allow_todo: bool = False,
    user_id: uuid.UUID | None = None,
) -> list[ImportResult]:
    results: list[ImportResult] = []
    for path in sorted(root.glob("*.md")):
        try:
            item = parse_company_file(path, root)
        except (ValueError, yaml.YAMLError) as exc:
            results.append(ImportResult(path.name, "invalid", str(exc)))
            continue
        if item.todos and not allow_todo:
            results.append(
                ImportResult(item.path, "skipped_todo", f"{item.todos} TODO markers left to fill")
            )
            continue
        document = await session.scalar(
            scoped_select(KnowledgeDocument, workspace_id).where(
                KnowledgeDocument.source_path == item.path
            )
        )
        if document is None:
            document = new_document(
                workspace_id,
                title=item.title,
                doc_type=item.doc_type,
                industry=None,
                filename=path.name,
                fmt="markdown",
                text=item.text,
                size_bytes=len(item.text.encode("utf-8")),
                uploaded_by_id=user_id,
                source=DocSource.COMPANY_FILE,
                source_path=item.path,
            )
            session.add(document)
            await session.commit()
            outcome: Outcome = "created"
        else:
            document.title = item.title
            document.doc_type = item.doc_type
            changed = replace_text(document, item.text)
            await session.commit()
            if not changed and document.indexed_version == document.version:
                results.append(ImportResult(item.path, "unchanged", document_id=document.id))
                continue
            outcome = "updated"
        result = await ingest_document(session, document, deps)
        if approve:
            await set_approval(session, document, True, user_id, deps)
        results.append(
            ImportResult(item.path, outcome, document_id=document.id, chunks=result.chunks)
        )
    return results
