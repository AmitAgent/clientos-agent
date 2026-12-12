"""Objection library (11F): the owner's approved answers to common objections.

The library is ``knowledge/company/objections.md`` (doc type ``objections``), imported and approved
like any company knowledge (5E). Each section heading starts with the objection type the
classifier uses, for example ``## too_expensive: "It is too expensive"``; the section's text is the
answer, used as written (no model rewrites it). Only an approved, indexed document counts, so an
answer the owner has not approved is never sent.
"""

from __future__ import annotations

import re
import uuid

from sqlalchemy.ext.asyncio import AsyncSession

from app.models.conversation import Objection
from app.models.knowledge_document import DocStatus, DocType, KnowledgeDocument
from app.services.tenancy import scoped_select

HEADING = re.compile(r"^##\s+([a-z_]+)\b.*$", re.MULTILINE)
TYPES = {o.value for o in Objection}


def parse_library(text: str) -> dict[str, str]:
    """{objection type: answer} from the document text."""
    found = list(HEADING.finditer(text))
    library: dict[str, str] = {}
    for i, match in enumerate(found):
        kind = match.group(1)
        if kind not in TYPES:
            continue
        end = found[i + 1].start() if i + 1 < len(found) else len(text)
        lines = [
            line
            for line in text[match.end() : end].strip().splitlines()
            if not line.strip().upper().startswith("TODO")
        ]
        answer = "\n".join(lines).strip()
        if answer:
            library[kind] = answer
    return library


async def library_for(session: AsyncSession, workspace_id: uuid.UUID) -> dict[str, str]:
    document = await session.scalar(
        scoped_select(KnowledgeDocument, workspace_id)
        .where(
            KnowledgeDocument.doc_type == DocType.OBJECTIONS.value,
            KnowledgeDocument.approved.is_(True),
            KnowledgeDocument.status == DocStatus.INDEXED.value,
        )
        .order_by(KnowledgeDocument.updated_at.desc())
        .limit(1)
    )
    return parse_library(document.text) if document is not None else {}
