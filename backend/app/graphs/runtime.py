"""What every graph needs at run time (13A).

Pattern
-------
* **State is ids and statuses** (``graphs/state.py``): it is checkpointed after every node, so it
  never holds rows, sessions, page text or model output. Nodes load what they need by id.
* **Nodes only call service functions** (``app/services``). A graph decides order, branches and
  gates; the work and its rules stay in the services, which are tested on their own.
* **The run-time context is passed in the config**, not the state: ``config_for(ctx, thread)``
  puts a ``GraphContext`` (database session, providers, the run being observed) under
  ``configurable.ctx``; ``context_of(config)`` reads it back in a node. It is never checkpointed.
* **One thread per run**: ``thread_id`` is ``pipeline:<run id>`` (or any unique string for a
  standalone graph), so a run resumes from its own checkpoint after a worker restart.
* **Human gates are interrupts**: a gate node calls ``interrupt(payload)``; the graph stops and the
  checkpoint keeps its place. ``Command(resume=value)`` continues it, and the gate node runs again
  from its start with ``interrupt`` returning ``value``.
* **Every node is wrapped by ``node()``**: before it runs, the context's observer may stop the run
  (pause, cancel, budget); after it, the observer records the outcome. A node that raises fails
  the invocation; its checkpoint is not written, so invoking the thread again with ``None`` runs
  that node again (retry), and the nodes before it are not repeated.
* **Checkpoints live in Postgres** (``checkpointer()``), the same database, in LangGraph's own
  tables (``checkpoints``, ``checkpoint_blobs``, ``checkpoint_writes``, ``checkpoint_migrations``),
  created on first use; Alembic ignores them.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any, Protocol

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.errors import GraphBubbleUp
from langgraph.types import RetryPolicy
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.integrations.embeddings.base import EmbeddingError
from app.integrations.llm.base import LLMClient, LLMError, get_llm_client
from app.integrations.search.base import SearchError, SearchProvider, get_configured_search_provider
from app.integrations.vector.base import VectorStoreError
from app.services.builder import BuilderDeps
from app.services.conversations import ConversationDeps
from app.services.jobs import EnqueueFn
from app.services.knowledge import KnowledgeDeps, knowledge_deps
from app.services.outreach import OutreachDeps
from app.services.research import Fetcher, ResearchDeps


class NodeFailed(Exception):
    """A node could not do its work; the message is safe to show. Retrying runs the node again."""


class RunStopped(Exception):
    """The observer stopped the run before a node: ``kind`` is pause, cancel or budget."""

    def __init__(self, kind: str, message: str) -> None:
        super().__init__(message)
        self.kind = kind


# Failures worth trying again at once (a dropped connection), not model or rule failures: those
# are recorded by the services and retried by a person.
TRANSIENT = RetryPolicy(
    max_attempts=3, initial_interval=1.0, retry_on=(ConnectionError, TimeoutError)
)


@dataclass
class GraphDeps:
    """Providers the services need. ``default_deps`` builds the configured ones; tests pass
    fakes."""

    settings: Settings
    llm: LLMClient | None = None
    fetcher: Fetcher | None = None
    search: SearchProvider | None = None
    knowledge: KnowledgeDeps | None = None
    session_factory: Any = None  # agent tracking sessions; None means the default
    enqueue: EnqueueFn | None = None

    def require_llm(self) -> LLMClient:
        if self.llm is None:
            raise NodeFailed("No LLM provider is configured. Set LLM_PROVIDER in backend/.env.")
        return self.llm

    def research(self) -> ResearchDeps:
        if self.fetcher is None:
            raise NodeFailed("No web fetcher is configured.")
        return ResearchDeps(
            settings=self.settings,
            llm=self.require_llm(),
            fetcher=self.fetcher,
            search=self.search,
            session_factory=self.session_factory,
        )

    def builder(self, language: str = "en", *, needs_llm: bool = True) -> BuilderDeps:
        return BuilderDeps(
            settings=self.settings,
            llm=self.require_llm() if needs_llm else self.llm,
            knowledge=self.knowledge,
            session_factory=self.session_factory,
            language=language,
        )

    def outreach(self) -> OutreachDeps:
        return OutreachDeps(
            settings=self.settings,
            llm=self.require_llm(),
            knowledge=self.knowledge,
            session_factory=self.session_factory,
        )

    def conversation(self) -> ConversationDeps:
        return ConversationDeps(
            settings=self.settings,
            llm=self.llm,
            knowledge=self.knowledge,
            session_factory=self.session_factory,
        )


def default_deps(settings: Settings) -> GraphDeps:
    """The providers configured in the environment; a missing one is None (the node that needs
    it fails with a clear message)."""
    from app.integrations.web.fetcher import get_web_fetcher

    llm: LLMClient | None
    try:
        llm = get_llm_client(settings)
    except LLMError:
        llm = None
    search: SearchProvider | None
    try:
        search = get_configured_search_provider(settings)
    except SearchError:
        search = None
    knowledge: KnowledgeDeps | None
    try:
        knowledge = knowledge_deps(settings)
    except (EmbeddingError, VectorStoreError):
        knowledge = None
    return GraphDeps(
        settings=settings, llm=llm, fetcher=get_web_fetcher(), search=search, knowledge=knowledge
    )


class Observer(Protocol):
    """Watches a run's nodes. ``before`` may raise ``RunStopped``."""

    async def before(self, ctx: GraphContext, name: str) -> None: ...

    async def after(
        self, ctx: GraphContext, name: str, status: str, ms: int, detail: str | None
    ) -> None: ...


@dataclass
class GraphContext:
    session: AsyncSession
    deps: GraphDeps
    workspace_id: uuid.UUID
    user_id: uuid.UUID | None = None
    observer: Observer | None = None
    # Objects shared by the nodes of one invocation of a graph without a checkpointer (the
    # conversation graph keeps its loaded rows here); never checkpointed.
    scratch: dict[str, Any] = field(default_factory=dict)


def config_for(ctx: GraphContext, thread_id: str | None = None) -> RunnableConfig:
    configurable: dict[str, Any] = {"ctx": ctx}
    if thread_id is not None:
        configurable["thread_id"] = thread_id
    return {"configurable": configurable, "recursion_limit": 100}


def context_of(config: RunnableConfig) -> GraphContext:
    ctx = (config.get("configurable") or {}).get("ctx")
    if not isinstance(ctx, GraphContext):
        raise RuntimeError("The graph was invoked without a GraphContext (use config_for).")
    return ctx


NodeFn = Callable[[dict[str, Any], GraphContext], Awaitable[dict[str, Any] | None]]


def node(name: str, fn: NodeFn) -> Any:  # Any: LangGraph's add_node overloads are narrow
    """Wrap ``fn(state, ctx)`` as a LangGraph node that reports to the context's observer.

    A node may put ``"_detail"`` in its update: a short, safe description of what it did, kept in
    the run history and dropped from the state."""

    async def wrapped(state: dict[str, Any], config: RunnableConfig) -> dict[str, Any]:
        ctx = context_of(config)
        if ctx.observer is not None:
            await ctx.observer.before(ctx, name)
        started = time.monotonic()
        try:
            update = dict(await fn(state, ctx) or {})
        except GraphBubbleUp:
            # An interrupt (a human gate): not a failure. The pipeline records the gate.
            raise
        except Exception as exc:
            if ctx.observer is not None:
                ms = int((time.monotonic() - started) * 1000)
                await ctx.observer.after(ctx, name, "failed", ms, short_error(exc))
            raise
        detail = update.pop("_detail", None)
        if ctx.observer is not None:
            ms = int((time.monotonic() - started) * 1000)
            await ctx.observer.after(ctx, name, "done", ms, detail)
        return update

    wrapped.__name__ = f"node_{name}"
    return wrapped


def short_error(exc: BaseException) -> str:
    if isinstance(exc, NodeFailed | RunStopped):
        return str(exc)[:500]
    message = getattr(exc, "message", None) or str(exc) or type(exc).__name__
    return f"{type(exc).__name__}: {message}"[:500]


# --- Checkpointer --------------------------------------------------------------------------------

_override: BaseCheckpointSaver[Any] | None = None
_setup_done = False


def set_checkpointer(saver: BaseCheckpointSaver[Any] | None) -> None:
    """Use ``saver`` instead of Postgres (tests use an in-memory saver). None restores Postgres."""
    global _override
    _override = saver


_SSL_TO_SSLMODE = {"true": "require", "false": "disable"}


def psycopg_url(database_url: str) -> str:
    """Convert an asyncpg-style URL for psycopg: swap the driver and rename ssl= to sslmode=."""
    url = make_url(database_url).set(drivername="postgresql")
    query = dict(url.query)
    ssl = query.pop("ssl", None)
    if ssl is not None and "sslmode" not in query:
        value = ssl if isinstance(ssl, str) else ssl[0]
        query["sslmode"] = _SSL_TO_SSLMODE.get(value.lower(), value)
    return url.set(query=query).render_as_string(hide_password=False)


def checkpoint_url(settings: Settings) -> str:
    """DATABASE_URL for psycopg (the checkpointer's driver) instead of asyncpg."""
    return psycopg_url(settings.database_url)


@asynccontextmanager
async def checkpointer(settings: Settings) -> AsyncIterator[BaseCheckpointSaver[Any]]:
    """The Postgres checkpointer for one graph invocation; its tables are created on first use."""
    if _override is not None:
        yield _override
        return
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    global _setup_done
    async with AsyncPostgresSaver.from_conn_string(checkpoint_url(settings)) as saver:
        if not _setup_done:
            await saver.setup()
            _setup_done = True
        yield saver
