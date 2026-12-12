"""Conversation memory (11D): compact, accurate context for each conversation.

Memory lives on the conversation (``conversation_sessions``):

* ``summary``: rolling, rewritten by the summary agent every ``CONVERSATION_SUMMARY_EVERY`` new
  messages (``maybe_summarize``), from the previous summary plus the new messages only.
* ``memory``: ``requirements``, ``objections`` and ``preferences``, each item with the messages it
  came from. The model may add items; the merge never drops or rewrites one, so a requirement
  stated once is kept however long the conversation gets. Objections the classifier tagged (11F)
  are added without a model (``record_objection``), and ``objection_replies`` counts the
  objection answers we drafted (the one-attempt rule).

``build_context`` assembles what the reply agent (11E) and the handover packet (12C) see: the
organization, the approved proposal's one-page summary, the session summary and memory, the last
K messages and knowledge retrieved for the question, fitted to ``CONVERSATION_CONTEXT_TOKENS``.
When it does not fit, it drops the weakest knowledge chunks first, then older messages (the last
two always stay), then shortens the proposal summary. Token counts are estimates (about four
characters per token for Latin script, two for Devanagari), so the budget is conservative.
"""

from __future__ import annotations

import logging
import math
import unicodedata
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.conversation.summarize import (
    AGENT as SUMMARY_AGENT,
)
from app.agents.conversation.summarize import (
    PROMPT as SUMMARY_PROMPT,
)
from app.agents.conversation.summarize import (
    SummaryMessage,
    summarize,
)
from app.agents.org_research.extract import OrgBrief, where
from app.core.prompts import get_prompt
from app.integrations.embeddings.base import EmbeddingError
from app.integrations.vector.base import VectorStoreError
from app.models.builder import ProposalStatus, SolutionProposal
from app.models.communication import CommunicationLog, ConversationSession, Direction
from app.models.organization import Organization
from app.services.agent_tracking import track_execution
from app.services.claims import ORGANIZATION
from app.services.conversations import ConversationDeps
from app.services.identity_resolution import conversation_messages
from app.services.retrieval import RetrievalError, RetrievedChunk, retrieve

logger = logging.getLogger(__name__)

KINDS = ("requirements", "objections", "preferences")
# Knowledge the reply agent may answer from. Pricing is handed to the owner (11E); objection
# answers come from the objection library (11F).
ANSWER_DOC_TYPES = [
    "faq",
    "services",
    "capabilities",
    "security_privacy",
    "company_profile",
    "case_study",
]
MIN_MESSAGES = 2
PROPOSAL_MIN_CHARS = 300


def _fold(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).casefold().split()).strip(" .")


def estimate_tokens(text: str) -> int:
    """Conservative: ~4 characters per token for ASCII, ~2 for other scripts."""
    ascii_chars = sum(1 for c in text if ord(c) < 128)
    return math.ceil(ascii_chars / 4 + (len(text) - ascii_chars) / 2)


def merge_items(existing: list[dict[str, Any]], new: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Existing items stay as they are; a new item with the same text adds its sources."""
    merged = [{**item, "log_ids": list(item.get("log_ids", []))} for item in existing]
    index = {_fold(item["text"]): item for item in merged}
    for item in new:
        key = _fold(item["text"])
        if not key:
            continue
        if key in index:
            sources = index[key].setdefault("log_ids", [])
            for log_id in item.get("log_ids", []):
                if log_id not in sources:
                    sources.append(log_id)
            if item.get("type") and not index[key].get("type"):
                index[key]["type"] = item["type"]
            continue
        added = {"text": item["text"].strip(), "log_ids": list(item.get("log_ids", []))}
        if item.get("type"):
            added["type"] = item["type"]
        merged.append(added)
        index[key] = added
    return merged


def memory_of(conversation: ConversationSession) -> dict[str, Any]:
    memory = dict(conversation.memory or {})
    for kind in KINDS:
        memory.setdefault(kind, [])
    memory.setdefault("objection_replies", 0)
    return memory


def known_lines(memory: dict[str, Any]) -> list[str]:
    return [f"{kind[:-1]}: {item['text']}" for kind in KINDS for item in memory.get(kind, [])]


def record_objection(
    conversation: ConversationSession, objection: str, text: str, log_id: str
) -> None:
    """An objection the classifier tagged, kept with its type (no model needed)."""
    memory = memory_of(conversation)
    memory["objections"] = merge_items(
        memory["objections"],
        [{"text": text.strip()[:300], "log_ids": [log_id], "type": objection}],
    )
    conversation.memory = memory


def count_objection_reply(conversation: ConversationSession) -> int:
    memory = memory_of(conversation)
    memory["objection_replies"] = int(memory["objection_replies"]) + 1
    conversation.memory = memory
    return memory["objection_replies"]


async def message_count(session: AsyncSession, conversation: ConversationSession) -> int:
    return (
        await session.scalar(
            select(func.count())
            .select_from(CommunicationLog)
            .where(CommunicationLog.session_id == conversation.id)
        )
        or 0
    )


def _who(log: CommunicationLog) -> str:
    return "them" if log.direction == Direction.INBOUND.value else "us"


async def maybe_summarize(
    session: AsyncSession,
    conversation: ConversationSession,
    deps: ConversationDeps,
    *,
    force: bool = False,
) -> dict[str, Any] | None:
    """Rewrite the summary when enough new messages arrived (or ``force``). Flushes. Returns what
    changed, or None when nothing ran."""
    if deps.llm is None:
        return None
    messages = await conversation_messages(session, conversation)
    new = messages[conversation.summarized_messages :]
    if not new or (len(new) < deps.settings.conversation_summary_every and not force):
        return None
    org = await session.get(Organization, conversation.organization_id)
    assert org is not None
    memory = memory_of(conversation)
    batch = [
        SummaryMessage(
            n=n,
            who=_who(log),
            channel=log.channel,
            when=log.occurred_at.strftime("%d %b %H:%M"),
            text=(f"{log.subject}: " if log.subject and n == 1 else "") + log.body,
        )
        for n, log in enumerate(new, start=1)
    ]
    async with track_execution(
        conversation.workspace_id,
        SUMMARY_AGENT,
        prompt=get_prompt(*SUMMARY_PROMPT),
        entity=(ORGANIZATION, org.id),
        settings=deps.settings,
        session_factory=deps.session_factory,
    ) as execution:
        result = await summarize(
            execution.llm(deps.llm),
            organization=f"{org.name}{where(OrgBrief.from_organization(org))}",
            previous_summary=conversation.summary,
            known=known_lines(memory),
            messages=batch,
        )
    output = result.output
    added: dict[str, int] = {}
    for kind in KINDS:
        items = []
        for item in getattr(output, kind):
            if not 1 <= item.message <= len(new):
                continue
            source = new[item.message - 1]
            if source.direction != Direction.INBOUND.value:
                continue  # only what they said counts as their requirement or preference
            items.append({"text": item.text, "log_ids": [str(source.id)]})
        before = len(memory[kind])
        memory[kind] = merge_items(memory[kind], items)
        added[kind] = len(memory[kind]) - before
    conversation.memory = memory
    conversation.summary = output.summary.strip()
    conversation.summarized_messages = len(messages)
    conversation.summarized_at = datetime.now(UTC)
    await session.flush()
    return {"summarized": len(new), "added": added}


# --- Context ------------------------------------------------------------------------------------


@dataclass
class ContextMessage:
    who: str
    channel: str
    when: datetime
    text: str
    log_id: str


@dataclass
class ConversationContext:
    organization: str
    proposal: str | None
    summary: str | None
    memory: dict[str, Any]
    messages: list[ContextMessage]
    knowledge: list[RetrievedChunk]
    budget: int
    trimmed: list[str] = field(default_factory=list)

    def sections(self) -> dict[str, str]:
        return {
            "organization": self.organization,
            "proposal": self.proposal or "",
            "summary": self.summary or "",
            "memory": "\n".join(known_lines(self.memory)),
            "messages": "\n".join(
                f"[{m.who}, {m.channel}, {m.when:%d %b %H:%M}] {m.text}" for m in self.messages
            ),
            "knowledge": "\n\n".join(f"[{c.citation}] {c.text}" for c in self.knowledge),
        }

    @property
    def tokens(self) -> int:
        return sum(estimate_tokens(text) for text in self.sections().values())

    def fit(self) -> None:
        """Trim to the budget (see the module notes)."""
        while self.tokens > self.budget and self.knowledge:
            weakest = min(self.knowledge, key=lambda c: c.score)
            self.knowledge.remove(weakest)
            self.trimmed.append(f"knowledge: {weakest.citation}")
        while self.tokens > self.budget and len(self.messages) > MIN_MESSAGES:
            dropped = self.messages.pop(0)
            self.trimmed.append(f"message: {dropped.log_id}")
        if self.tokens > self.budget and self.proposal:
            over = (self.tokens - self.budget) * 4
            keep = max(PROPOSAL_MIN_CHARS, len(self.proposal) - over)
            if keep < len(self.proposal):
                self.proposal = self.proposal[:keep].rstrip() + " ..."
                self.trimmed.append("proposal: shortened")
        for i, message in enumerate(self.messages):
            if self.tokens <= self.budget:
                break
            if len(message.text) > 600:  # a very long message: keep its start
                self.messages[i].text = message.text[:600].rstrip() + " ..."
                self.trimmed.append(f"message shortened: {message.log_id}")


async def proposal_summary(session: AsyncSession, org: Organization) -> str | None:
    """The current approved (or sent) proposal's one-page text."""
    proposal = await session.scalar(
        select(SolutionProposal).where(
            SolutionProposal.workspace_id == org.workspace_id,
            SolutionProposal.organization_id == org.id,
            SolutionProposal.is_current.is_(True),
            SolutionProposal.status.in_([ProposalStatus.APPROVED.value, ProposalStatus.SENT.value]),
        )
    )
    if proposal is None:
        return None
    parts = [proposal.title]
    for section in proposal.one_page or proposal.sections or []:
        body = " ".join(str(section.get("body", "")).split())
        if body:
            parts.append(f"{section.get('title', '')}: {body}")
    return "\n".join(parts)


async def relevant_knowledge(
    session: AsyncSession, org: Organization, query: str, deps: ConversationDeps
) -> list[RetrievedChunk]:
    k = deps.settings.conversation_knowledge_k
    if deps.knowledge is None or not query.strip() or k == 0:
        return []
    try:
        result = await retrieve(
            session,
            org.workspace_id,
            " ".join(query.split())[:500],
            deps.knowledge,
            doc_type=ANSWER_DOC_TYPES,
            industry=None,
            k=k,
        )
    except (RetrievalError, EmbeddingError, VectorStoreError) as exc:
        logger.warning("knowledge retrieval failed", extra={"error": str(exc)[:200]})
        return []
    return list(result.chunks)


async def build_context(
    session: AsyncSession,
    conversation: ConversationSession,
    deps: ConversationDeps,
    *,
    query: str = "",
    budget: int | None = None,
    last: int | None = None,
) -> ConversationContext:
    org = await session.get(Organization, conversation.organization_id)
    assert org is not None
    settings = deps.settings
    logs = await conversation_messages(
        session, conversation, limit=last or settings.conversation_context_messages
    )
    lines = [f"{org.name}{where(OrgBrief.from_organization(org))}"]
    if org.industry:
        lines.append(f"Industry: {org.industry}")
    if org.website:
        lines.append(f"Website: {org.website}")
    context = ConversationContext(
        organization="\n".join(lines),
        proposal=await proposal_summary(session, org),
        summary=conversation.summary,
        memory=memory_of(conversation),
        messages=[
            ContextMessage(_who(log), log.channel, log.occurred_at, log.body, str(log.id))
            for log in logs
        ],
        knowledge=await relevant_knowledge(session, org, query, deps),
        budget=budget or settings.conversation_context_tokens,
    )
    context.fit()
    return context
