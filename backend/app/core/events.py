"""In-process domain events (AD-14).

Modules publish facts ("organization.created") and other modules react without
importing each other. Handlers may be sync or async. A failing handler is logged
and never breaks the publisher or the other handlers.
"""

from __future__ import annotations

import inspect
import logging
from collections import defaultdict
from collections.abc import Callable
from typing import Any

logger = logging.getLogger(__name__)

Handler = Callable[[dict[str, Any]], Any]

# Event names used across the codebase. Add new names here.
ORGANIZATION_CREATED = "organization.created"
ORGANIZATION_UPDATED = "organization.updated"
ORGANIZATION_MERGED = "organization.merged"
ORGANIZATION_MERGE_REVERTED = "organization.merge_reverted"
RESEARCH_COMPLETED = "research.completed"
PROPOSAL_APPROVED = "proposal.approved"
MESSAGE_RECEIVED = "message.received"


class EventDispatcher:
    def __init__(self) -> None:
        self._handlers: dict[str, list[Handler]] = defaultdict(list)

    def subscribe(self, event: str, handler: Handler) -> None:
        if handler not in self._handlers[event]:
            self._handlers[event].append(handler)

    def unsubscribe(self, event: str, handler: Handler) -> None:
        if handler in self._handlers.get(event, []):
            self._handlers[event].remove(handler)

    def clear(self) -> None:
        self._handlers.clear()

    async def publish(self, event: str, payload: dict[str, Any] | None = None) -> None:
        data = payload or {}
        for handler in list(self._handlers.get(event, [])):
            try:
                result = handler(data)
                if inspect.isawaitable(result):
                    await result
            except Exception:
                logger.exception("event handler failed", extra={"event": event})


# Shared dispatcher used by the application.
dispatcher = EventDispatcher()
