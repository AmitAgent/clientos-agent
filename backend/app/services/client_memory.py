"""Client memory (18G): the client's history in a vector collection, and the Client Success
summary built from it.

``index`` embeds every relationship history entry, each project (with its delivered features)
and each support ticket into the ``client_memory`` collection. Every point carries the workspace
(stamped by the store) and the client id; every search filters on both, so one client's history
never reaches another client's summary. Point ids are derived from the record, so indexing again
replaces rather than duplicates.

``summarize`` retrieves the items closest to the owner's question (or the most recent ones),
asks the Client Success Agent, and returns the summary with each cited item resolved, so the UI
can link to it.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.client_success.summary import AGENT, PROMPT, HistoryItem, summarize
from app.core.errors import AppError
from app.core.prompts import get_prompt
from app.integrations.llm.base import LLMClient
from app.integrations.vector.base import VectorPoint, collection_name
from app.models.client import Client, ClientRelationshipEntry
from app.models.project import Project, ProjectRequirement, RequirementStatus
from app.models.support_ticket import SupportTicket
from app.services.agent_tracking import track_execution
from app.services.knowledge import KnowledgeDeps
from app.services.tenancy import scoped_select

logger = logging.getLogger(__name__)

PURPOSE = "client_memory"
NAMESPACE = uuid.UUID("6f1d0c2e-5b7a-4f43-9a52-18c0e0a1c118")
DEFAULT_QUESTION = "Where does the relationship stand, and what should we do next?"
MAX_ITEMS = 25


def collection(deps: KnowledgeDeps) -> str:
    return collection_name(
        deps.settings.vector_collection_prefix,
        PURPOSE,
        deps.embedder.model,
        deps.embedder.dimensions,
    )


@dataclass(frozen=True)
class MemoryDoc:
    id: str  # "<kind>:<record id>", what the agent cites
    kind: str
    when: str
    text: str
    ref_type: str
    ref_id: str


async def documents(session: AsyncSession, client: Client) -> list[MemoryDoc]:
    ws = client.workspace_id
    docs: list[MemoryDoc] = []
    for entry in await session.scalars(
        scoped_select(ClientRelationshipEntry, ws).where(
            ClientRelationshipEntry.client_id == client.id
        )
    ):
        docs.append(
            MemoryDoc(
                f"history:{entry.id}",
                entry.kind,
                entry.occurred_at.date().isoformat(),
                entry.summary,
                entry.ref_type or "history",
                str(entry.ref_id or entry.id),
            )
        )
    for project in await session.scalars(
        scoped_select(Project, ws).where(Project.client_id == client.id)
    ):
        delivered = [
            r.title
            for r in await session.scalars(
                scoped_select(ProjectRequirement, ws).where(
                    ProjectRequirement.project_id == project.id,
                    ProjectRequirement.status == RequirementStatus.DELIVERED.value,
                )
            )
        ]
        text = f"Project {project.name} ({project.status}). {project.summary}".strip()
        if delivered:
            text += " Delivered: " + ", ".join(delivered) + "."
        docs.append(
            MemoryDoc(
                f"project:{project.id}",
                "project",
                project.created_at.date().isoformat(),
                text[:2000],
                "project",
                str(project.id),
            )
        )
    for ticket in await session.scalars(
        scoped_select(SupportTicket, ws).where(SupportTicket.client_id == client.id)
    ):
        text = f"Support ticket {ticket.title} ({ticket.status}, {ticket.priority}). {ticket.body}"
        if ticket.resolution:
            text += f" Resolution: {ticket.resolution}"
        docs.append(
            MemoryDoc(
                f"ticket:{ticket.id}",
                "ticket",
                ticket.opened_at.date().isoformat(),
                text[:2000],
                "ticket",
                str(ticket.id),
            )
        )
    return docs


async def index(session: AsyncSession, client: Client, deps: KnowledgeDeps) -> int:
    """Embed the client's history into the client memory collection. Returns the point count."""
    docs = await documents(session, client)
    name = collection(deps)
    await deps.store.ensure_collection(name, deps.embedder.dimensions)
    await deps.store.delete(name, client.workspace_id, {"client_id": str(client.id)})
    if not docs:
        return 0
    vectors = (await deps.embedder.embed([d.text for d in docs], kind="document")).vectors
    await deps.store.upsert(
        name,
        client.workspace_id,
        [
            VectorPoint(
                id=uuid.uuid5(NAMESPACE, f"{client.id}:{doc.id}"),
                vector=vector,
                payload={
                    "client_id": str(client.id),
                    "item_id": doc.id,
                    "kind": doc.kind,
                    "when": doc.when,
                    "text": doc.text,
                    "ref_type": doc.ref_type,
                    "ref_id": doc.ref_id,
                },
            )
            for doc, vector in zip(docs, vectors, strict=True)
        ],
    )
    return len(docs)


async def retrieve(
    client: Client, deps: KnowledgeDeps, question: str, *, limit: int = MAX_ITEMS
) -> list[dict[str, Any]]:
    """The client's items closest to the question; this client and workspace only."""
    vector = (await deps.embedder.embed([question], kind="query")).vectors[0]
    hits = await deps.store.search(
        collection(deps),
        client.workspace_id,
        vector,
        limit=limit,
        filters={"client_id": str(client.id)},
    )
    return [h.payload for h in hits if h.payload.get("client_id") == str(client.id)]


@dataclass
class ClientSummary:
    summary: str
    citations: list[dict[str, Any]]
    suggestions: list[dict[str, Any]] = field(default_factory=list)
    execution_id: uuid.UUID | None = None


async def client_summary(
    session: AsyncSession,
    client: Client,
    deps: KnowledgeDeps,
    llm: LLMClient,
    *,
    question: str | None = None,
    session_factory: Any = None,
) -> ClientSummary:
    """Index, retrieve, ask the agent; every citation resolved to its history item."""
    await index(session, client, deps)
    asked = (question or "").strip() or DEFAULT_QUESTION
    found = await retrieve(client, deps, asked)
    if not found:
        raise AppError("no_history", "This client has no history to summarize yet.", 409)
    found.sort(key=lambda p: p.get("when", ""), reverse=True)
    items = [HistoryItem(p["item_id"], p["kind"], p["when"], p["text"]) for p in found]
    by_id = {p["item_id"]: p for p in found}
    async with track_execution(
        client.workspace_id,
        AGENT,
        prompt=get_prompt(*PROMPT),
        entity=("client", client.id),
        settings=deps.settings,
        session_factory=session_factory,
    ) as execution:
        result = await summarize(
            execution.llm(llm), client=client.name, question=asked, items=items
        )
    if result.dropped:
        logger.info(
            "client summary dropped unknown citations", extra={"count": len(result.dropped)}
        )

    def resolve(ids: list[str]) -> list[dict[str, Any]]:
        return [
            {k: by_id[i][k] for k in ("item_id", "kind", "when", "text", "ref_type", "ref_id")}
            for i in ids
            if i in by_id
        ]

    return ClientSummary(
        summary=result.output.summary,
        citations=resolve(result.output.citations),
        suggestions=[
            {
                "title": s.title,
                "rationale": s.rationale,
                "basis": "hypothesis",
                "cites": resolve(s.cites),
            }
            for s in result.output.suggestions
        ],
        execution_id=execution.id,
    )
