"""One retry policy for every model call: a fixed wait between attempts, for throttling and for
transient network failures, never for client errors.

Why this isn't a ModelRetryStrategy subclass: Strands (1.45.0) refuses one. Agent() raises
"retry_strategy must be an instance of ModelRetryStrategy" unless the type is exactly that class, and the
class has no overridable is_retryable. So the policy is a hook on AfterModelCallEvent (public API) next to
a stock strategy configured with the same delay and attempt count.

Hook order matters: AfterModelCallEvent callbacks run in reverse registration order and Agent registers its
retry strategy first, so TransientErrorRetry runs first and owns the retry. The stock strategy then sees
`event.retry` already set and does nothing, so one failure is never retried twice. If that order ever
changed, the stock strategy would handle throttling with the same settings and this hook would still
handle network errors.
"""
import asyncio
import logging
import os
from typing import Any, Iterator

import aiohttp
from google.genai import errors as genai_errors
from strands import ModelRetryStrategy
from strands.hooks import AfterInvocationEvent, AfterModelCallEvent, HookProvider, HookRegistry
from strands.types.exceptions import EventLoopException, ModelThrottledException

try:  # httpx is only a transport for some SDKs; use it if it is there
    import httpx
    _HTTPX_ERRORS: tuple = (httpx.TransportError,)
except ImportError:  # pragma: no cover
    _HTTPX_ERRORS = ()

logger = logging.getLogger("fairquote.retry")

DEFAULT_RETRY_DELAY_SECONDS = 5
DEFAULT_MODEL_MAX_ATTEMPTS = 4

# Transient network failures. aiohttp.ClientConnectionError covers DNS and connector errors
# (ClientConnectorDNSError, ClientOSError, ServerDisconnectedError, ...).
_TRANSIENT_ERRORS: tuple = (
    ModelThrottledException,                 # Gemini 429 / RESOURCE_EXHAUSTED / UNAVAILABLE, mapped by Strands
    aiohttp.ClientConnectionError,
    *_HTTPX_ERRORS,
    asyncio.TimeoutError,
    ConnectionError,
    genai_errors.ServerError,                # 5xx. ClientError (4xx: bad key, invalid argument) is deliberately absent
)


def _env_int(name: str, default: int) -> int:
    try:
        value = int(os.getenv(name, default))
    except ValueError:
        return default
    return value if value > 0 else default


def retry_delay_seconds() -> int:
    return _env_int("RETRY_DELAY_SECONDS", DEFAULT_RETRY_DELAY_SECONDS)


def model_max_attempts() -> int:
    return _env_int("MODEL_MAX_ATTEMPTS", DEFAULT_MODEL_MAX_ATTEMPTS)


def is_retryable(exc: BaseException) -> bool:
    """True for throttling and transient network/server errors; False for anything else (4xx, bugs)."""
    return isinstance(exc, _TRANSIENT_ERRORS)


def iter_causes(exc: BaseException) -> Iterator[BaseException]:
    """exc, then whatever it wraps: EventLoopException.original_exception, __cause__, __context__."""
    seen, stack = set(), [exc]
    while stack:
        current = stack.pop(0)
        if current is None or id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        if isinstance(current, EventLoopException):
            stack.append(current.original_exception)
        stack.extend([current.__cause__, current.__context__])


def is_transient_failure(exc: BaseException) -> bool:
    """True if any exception in the chain is retryable (use this on what escapes a whole turn)."""
    return any(is_retryable(e) for e in iter_causes(exc))


class TransientErrorRetry(HookProvider):
    """Retries a failed model call after a fixed delay when the error is retryable.

    One instance per Agent: it keeps an attempt counter, reset after a success or when the invocation ends.
    """

    def __init__(self, max_attempts: int, delay: float):
        self.max_attempts = max_attempts
        self.delay = delay
        self.attempt = 0

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(AfterModelCallEvent, self._on_model_call)
        registry.add_callback(AfterInvocationEvent, self._reset)

    def _reset(self, event=None) -> None:
        self.attempt = 0

    async def _on_model_call(self, event: AfterModelCallEvent) -> None:
        if event.exception is None:
            self._reset()
            return
        if not is_retryable(event.exception):
            return
        self.attempt += 1
        agent = getattr(event.agent, "name", None) or "agent"
        error = type(event.exception).__name__
        if event.retry:                      # another strategy already scheduled this retry
            logger.warning("retrying model call: %s, attempt %d of %d, agent=%s",
                           error, self.attempt, self.max_attempts, agent)
            return
        if self.attempt >= self.max_attempts:
            logger.warning("giving up on model call: %s, attempt %d of %d, agent=%s",
                           error, self.attempt, self.max_attempts, agent)
            return
        logger.warning("retrying model call in %ss: %s, attempt %d of %d, agent=%s",
                       self.delay, error, self.attempt, self.max_attempts, agent)
        await asyncio.sleep(self.delay)
        event.retry = True


def make_retry_strategy() -> ModelRetryStrategy:
    """A new strategy per Agent (it keeps an attempt counter). Both delays are equal, so the wait
    between every attempt is the same fixed number of seconds."""
    delay = retry_delay_seconds()
    return ModelRetryStrategy(max_attempts=model_max_attempts(), initial_delay=delay, max_delay=delay)


def make_transient_retry() -> TransientErrorRetry:
    return TransientErrorRetry(max_attempts=model_max_attempts(), delay=retry_delay_seconds())
