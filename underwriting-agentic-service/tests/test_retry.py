"""Model retry policy: what is retried, how long it waits, and that it works inside a real Agent (offline)."""
import asyncio
import logging

import aiohttp
import httpx
import pytest
from aiohttp.client_reqrep import ConnectionKey
from google.genai import errors as genai_errors
from strands import Agent
from strands.models import Model
from strands.types.exceptions import EventLoopException, ModelThrottledException

from src.config.retry import (
    is_retryable, is_transient_failure, make_retry_strategy, make_transient_retry, retry_delay_seconds,
    model_max_attempts,
)


def dns_error():
    key = ConnectionKey("generativelanguage.googleapis.com", 443, True, True, None, None, None)
    return aiohttp.ClientConnectorDNSError(key, OSError(8, "nodename nor servname provided, or not known"))


def genai(cls, code, status):
    return cls(code, {"error": {"code": code, "status": status, "message": "x"}})


# ---- is_retryable
@pytest.mark.parametrize("exc", [
    dns_error(),
    ModelThrottledException("slow down"),
    genai(genai_errors.ServerError, 500, "INTERNAL"),
    genai(genai_errors.ServerError, 503, "UNAVAILABLE"),
    aiohttp.ServerDisconnectedError(),
    httpx.ConnectError("boom"),
    asyncio.TimeoutError(),
    ConnectionResetError(),
])
def test_transient_errors_are_retryable(exc):
    assert is_retryable(exc) is True


@pytest.mark.parametrize("exc", [
    genai(genai_errors.ClientError, 400, "INVALID_ARGUMENT"),
    genai(genai_errors.ClientError, 401, "UNAUTHENTICATED"),
    genai(genai_errors.ClientError, 403, "PERMISSION_DENIED"),
    ValueError("bug"),
    KeyError("x"),
])
def test_client_errors_and_bugs_are_never_retried(exc):
    assert is_retryable(exc) is False


def test_a_failure_is_recognised_through_the_wrappers_strands_adds():
    assert is_transient_failure(EventLoopException(dns_error()))
    try:
        try:
            raise dns_error()
        except Exception as e:
            raise RuntimeError("tool failed") from e
    except RuntimeError as wrapped:
        assert is_transient_failure(wrapped)
    assert not is_transient_failure(EventLoopException(ValueError("bug")))
    assert not is_transient_failure(EventLoopException(genai(genai_errors.ClientError, 401, "UNAUTHENTICATED")))


# ---- the strategy
def test_wait_is_a_fixed_five_seconds_for_every_attempt():
    assert [make_retry_strategy()._calculate_delay(i) for i in range(4)] == [5, 5, 5, 5]


def test_every_call_returns_a_new_instance_because_the_strategy_counts_attempts():
    assert make_retry_strategy() is not make_retry_strategy()
    assert make_transient_retry() is not make_transient_retry()


def test_defaults_and_environment_overrides(monkeypatch):
    assert (retry_delay_seconds(), model_max_attempts()) == (5, 4)
    monkeypatch.setenv("RETRY_DELAY_SECONDS", "2")
    monkeypatch.setenv("MODEL_MAX_ATTEMPTS", "6")
    strategy = make_retry_strategy()
    assert [strategy._calculate_delay(i) for i in range(6)] == [2] * 6 and strategy._max_attempts == 6
    for bad in ("", "abc", "0", "-3"):
        monkeypatch.setenv("RETRY_DELAY_SECONDS", bad)
        assert retry_delay_seconds() == 5


# ---- inside a real Agent
class FlakyModel(Model):
    """Fails with the given exceptions, one per call, then answers."""

    def __init__(self, failures):
        self.failures, self.calls = list(failures), 0

    def update_config(self, **kw):
        pass

    def get_config(self):
        return {}

    async def structured_output(self, output_model, prompt, system_prompt=None, **kw):
        raise NotImplementedError
        yield

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kw):
        self.calls += 1
        if self.failures:
            raise self.failures.pop(0)
        yield {"messageStart": {"role": "assistant"}}
        yield {"contentBlockDelta": {"delta": {"text": "hello"}}}
        yield {"contentBlockStop": {}}
        yield {"messageStop": {"stopReason": "end_turn"}}


@pytest.fixture
def sleeps(monkeypatch):
    waited = []

    async def fake_sleep(seconds):
        waited.append(seconds)
    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    return waited


def run(failures, name="pricing_agent"):
    model = FlakyModel(failures)
    agent = Agent(model=model, name=name, retry_strategy=make_retry_strategy(),
                  hooks=[make_transient_retry()], callback_handler=None)
    return model, agent


def test_a_dns_failure_twice_then_success_takes_three_attempts(sleeps, caplog):
    model, agent = run([dns_error(), dns_error()])
    with caplog.at_level(logging.WARNING, logger="fairquote.retry"):
        result = asyncio.run(agent.invoke_async("hi"))
    assert model.calls == 3 and "hello" in str(result)
    assert sleeps == [5, 5]
    retries = [r.getMessage() for r in caplog.records if r.name == "fairquote.retry"]
    assert len(retries) == 2
    assert "ClientConnectorDNSError" in retries[0] and "attempt 1 of 4" in retries[0] and "agent=pricing_agent" in retries[0]
    assert "attempt 2 of 4" in retries[1]


def test_throttling_is_retried_once_not_twice_by_the_two_mechanisms(sleeps):
    model, agent = run([ModelThrottledException("429"), ModelThrottledException("429")])
    asyncio.run(agent.invoke_async("hi"))
    assert model.calls == 3 and sleeps == [5, 5]


def test_a_client_error_is_not_retried(sleeps):
    model, agent = run([genai(genai_errors.ClientError, 401, "UNAUTHENTICATED")])
    with pytest.raises(Exception) as e:
        asyncio.run(agent.invoke_async("hi"))
    assert model.calls == 1 and sleeps == []
    assert not is_transient_failure(e.value)


def test_a_persistent_failure_gives_up_after_the_configured_attempts(sleeps):
    model, agent = run([dns_error() for _ in range(10)])
    with pytest.raises(Exception) as e:
        asyncio.run(agent.invoke_async("hi"))
    assert model.calls == 4 and sleeps == [5, 5, 5]
    assert is_transient_failure(e.value)               # so the API can answer 503 rather than 500


def test_the_attempt_counter_resets_between_requests(sleeps):
    model, agent = run([dns_error(), dns_error(), dns_error()])
    asyncio.run(agent.invoke_async("first"))           # three failures then success: 4 calls
    assert model.calls == 4
    model.failures = [dns_error(), dns_error(), dns_error()]
    asyncio.run(agent.invoke_async("second"))          # would fail if the counter carried over
    assert model.calls == 8
