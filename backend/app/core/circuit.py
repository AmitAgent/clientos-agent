"""Circuit breakers for external providers (15D).

After ``CIRCUIT_FAILURE_THRESHOLD`` temporary failures in a row, a provider's breaker opens and
calls fail at once with the provider's own "temporarily unavailable" error, without reaching the
provider. Jobs treat that error as temporary and retry later (the job runner's backoff). After
``CIRCUIT_RESET_SECONDS`` one trial call is let through (half open): success closes the breaker,
failure opens it again.

Breakers are per process and per provider name (``llm:groq``, ``email:ses``,
``whatsapp:cloud``). Permanent failures (a rejected address, a bad request) do not count: they
say nothing about the provider's health.

Wrapping happens where clients are built (``get_llm_client``, ``get_email_provider``,
``get_whatsapp_sender``), so every caller is covered.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, TypeVar

logger = logging.getLogger(__name__)

T = TypeVar("T")


class State(StrEnum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


@dataclass
class CircuitBreaker:
    name: str
    threshold: int = 5
    reset_seconds: float = 60.0
    clock: Callable[[], float] = time.monotonic
    state: State = State.CLOSED
    failures: int = 0
    opened_at: float | None = None
    trial_running: bool = False
    opens: int = field(default=0)  # how many times it opened, for metrics

    def allow(self) -> bool:
        if self.state is State.CLOSED:
            return True
        if self.state is State.OPEN:
            assert self.opened_at is not None
            if self.clock() - self.opened_at < self.reset_seconds:
                return False
            self.state = State.HALF_OPEN
            self.trial_running = False
        # Half open: one trial call at a time.
        if self.trial_running:
            return False
        self.trial_running = True
        return True

    def retry_after(self) -> int:
        if self.state is not State.OPEN or self.opened_at is None:
            return 0
        return max(1, int(self.reset_seconds - (self.clock() - self.opened_at)) + 1)

    def succeeded(self) -> None:
        if self.state is not State.CLOSED:
            logger.info("circuit closed", extra={"breaker": self.name})
        self.state, self.failures, self.opened_at, self.trial_running = State.CLOSED, 0, None, False

    def failed(self) -> None:
        self.failures += 1
        self.trial_running = False
        if self.state is State.HALF_OPEN or self.failures >= self.threshold:
            if self.state is not State.OPEN:
                self.opens += 1
                logger.warning(
                    "circuit opened", extra={"breaker": self.name, "failures": self.failures}
                )
            self.state, self.opened_at = State.OPEN, self.clock()

    def snapshot(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "state": self.state.value,
            "failures": self.failures,
            "opens": self.opens,
            "retry_after": self.retry_after(),
        }


_BREAKERS: dict[str, CircuitBreaker] = {}


def get_breaker(name: str) -> CircuitBreaker:
    breaker = _BREAKERS.get(name)
    if breaker is None:
        from app.core.config import get_settings

        settings = get_settings()
        breaker = CircuitBreaker(
            name,
            threshold=settings.circuit_failure_threshold,
            reset_seconds=settings.circuit_reset_seconds,
        )
        _BREAKERS[name] = breaker
    return breaker


def all_breakers() -> list[CircuitBreaker]:
    return list(_BREAKERS.values())


def reset_breakers() -> None:
    """Tests only."""
    _BREAKERS.clear()


async def guarded(
    breaker: CircuitBreaker,
    call: Callable[[], Awaitable[T]],
    *,
    counts: Callable[[BaseException], bool],
    open_error: Callable[[CircuitBreaker], BaseException],
) -> T:
    """Run ``call`` through the breaker. ``counts`` says whether an exception is a provider
    failure; ``open_error`` builds the error raised while the breaker is open."""
    if not breaker.allow():
        raise open_error(breaker)
    try:
        result = await call()
    except BaseException as exc:
        if counts(exc):
            breaker.failed()
        else:
            # Not the provider's fault: neither a failure nor proof it is healthy.
            breaker.trial_running = False
        raise
    breaker.succeeded()
    return result


class Guarded:
    """Wraps a provider object: ``method`` goes through the breaker, everything else passes
    through unchanged."""

    def __init__(
        self,
        inner: Any,
        breaker: CircuitBreaker,
        method: str,
        counts: Callable[[BaseException], bool],
        open_error: Callable[[CircuitBreaker], BaseException],
    ) -> None:
        self._inner = inner
        self._breaker = breaker
        self._method = method
        self._counts = counts
        self._open_error = open_error
        # Set on the instance so runtime Protocol checks (which do not call __getattr__) see it.
        self.__dict__[method] = self._guard(getattr(inner, method))
        if hasattr(inner, "name"):
            self.__dict__["name"] = inner.name

    def _guard(self, attr: Any) -> Callable[..., Awaitable[Any]]:
        async def call(*args: Any, **kwargs: Any) -> Any:
            return await guarded(
                self._breaker,
                lambda: attr(*args, **kwargs),
                counts=self._counts,
                open_error=self._open_error,
            )

        return call

    @property
    def wrapped(self) -> Any:
        return self._inner

    def __getattr__(self, name: str) -> Any:
        # Only reached for attributes not set above: everything but the guarded method.
        return getattr(self._inner, name)
