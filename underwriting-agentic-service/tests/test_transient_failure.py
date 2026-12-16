"""A turn that dies because the AI service can't be reached: 503, nothing half-done, session still usable."""
import aiohttp
import pytest
from aiohttp.client_reqrep import ConnectionKey
from google.genai import errors as genai_errors
from strands.types.exceptions import EventLoopException

import main
from test_api import StubAgent, _new_session, _token, client  # noqa: F401  (client is a fixture)
from src.intake.service import IntakeService


def dns_error():
    key = ConnectionKey("generativelanguage.googleapis.com", 443, True, True, None, None, None)
    return aiohttp.ClientConnectorDNSError(key, OSError(8, "nodename nor servname provided, or not known"))


class Flaky(StubAgent):
    """Like Strands: adds the prompt and any tool messages to the history as it goes, then fails."""
    failure = None            # an exception to raise, or None to succeed

    def __init__(self, memory_session_id, actor_id, session_id=None):
        super().__init__(memory_session_id, actor_id)

    async def invoke_async(self, prompt):
        if Flaky.failure is None:
            return await super().invoke_async(prompt)
        self.messages.append({"role": "user", "content": [{"text": prompt}]})
        self.messages.append({"role": "assistant", "content": [{"toolUse": {"toolUseId": "t1", "name": "intake_agent", "input": {}}}]})
        self.messages.append({"role": "user", "content": [{"toolResult": {"toolUseId": "t1", "status": "success", "content": [{"text": "ok"}]}}]})
        raise Flaky.failure


@pytest.fixture
def flaky(client, monkeypatch):
    monkeypatch.setattr(main, "build_agent", Flaky)
    Flaky.failure = None
    yield Flaky
    Flaky.failure = None


def chat(client, sid, text="hello"):
    return client.post("/chat", json={"session_id": sid, "message": text}, headers=_token("alice"))


def test_a_dns_failure_is_a_503_with_retry_after_and_a_message_to_show(client, flaky):
    sid = _new_session(client)
    flaky.failure = EventLoopException(dns_error())
    r = chat(client, sid)
    assert r.status_code == 503
    assert r.headers["retry-after"] == "5"
    assert r.json()["detail"] == main.UNAVAILABLE_DETAIL
    assert "send your last message again" in r.json()["detail"]


def test_the_failed_turn_is_rolled_back_so_the_customer_can_just_resend(client, flaky):
    sid = _new_session(client)
    assert chat(client, sid, "first").status_code == 200
    agent = main._agents[sid]
    before = len(agent.messages)                                # a finished turn: prompt + reply

    flaky.failure = EventLoopException(dns_error())
    assert chat(client, sid, "second").status_code == 503
    assert len(agent.messages) == before                         # prompt, toolUse and toolResult all dropped
    assert agent.messages[-1]["role"] == "assistant"

    flaky.failure = None                                         # the service is back
    r = chat(client, sid, "second")
    assert r.status_code == 200 and r.json()["message"] == "hello"
    assert len(agent.messages) == before + 2


def test_the_session_lock_is_released_after_a_failure(client, flaky):
    sid = _new_session(client)
    flaky.failure = EventLoopException(dns_error())
    assert chat(client, sid).status_code == 503
    assert not main._locks[sid].locked()
    assert chat(client, sid).status_code == 503              # a resend is not answered with 409


def test_intake_data_saved_before_the_failure_is_untouched(client, flaky):
    sid = _new_session(client)
    main.intake_store.add_customer_message(sid, "I'm 34")
    IntakeService(sid, main.intake_store).save_fields({"age": {"value": 34, "customer_said": "I'm 34"}})
    flaky.failure = EventLoopException(dns_error())
    assert chat(client, sid).status_code == 503
    assert main.intake_store.confirmed_values(sid) == {"age": 34}


def test_the_assistant_reply_of_a_failed_turn_is_not_recorded(client, flaky):
    sid = _new_session(client)
    flaky.failure = EventLoopException(dns_error())
    chat(client, sid)
    assert main.intake_store.last_assistant_message(sid) is None


def test_a_transient_cause_buried_in_the_chain_still_gives_503(client, flaky):
    sid = _new_session(client)
    try:
        try:
            raise dns_error()
        except Exception as e:
            raise RuntimeError("tool failed") from e
    except RuntimeError as wrapped:
        flaky.failure = wrapped
    assert chat(client, sid).status_code == 503


def test_a_server_error_from_the_provider_is_a_503(client, flaky):
    sid = _new_session(client)
    flaky.failure = genai_errors.ServerError(503, {"error": {"code": 503, "status": "UNAVAILABLE", "message": "x"}})
    assert chat(client, sid).status_code == 503


@pytest.mark.parametrize("failure", [
    ValueError("a real bug"),
    genai_errors.ClientError(401, {"error": {"code": 401, "status": "UNAUTHENTICATED", "message": "bad key"}}),
    EventLoopException(KeyError("x")),
])
def test_real_bugs_and_client_errors_stay_a_500_but_are_rolled_back_too(client, flaky, failure):
    sid = _new_session(client)
    assert chat(client, sid, "ok").status_code == 200
    before = len(main._agents[sid].messages)
    flaky.failure = failure
    r = chat(client, sid)
    assert r.status_code == 500 and r.json()["detail"] == "The assistant could not complete this request"
    assert "retry-after" not in r.headers
    assert len(main._agents[sid].messages) == before
    assert not main._locks[sid].locked()


def test_both_paths_log_the_exception(client, flaky, caplog):
    sid = _new_session(client)
    flaky.failure = EventLoopException(dns_error())
    with caplog.at_level("ERROR", logger="fairquote.api"):
        chat(client, sid)
        flaky.failure = ValueError("bug")
        chat(client, sid)
    messages = [r.getMessage() for r in caplog.records]
    assert any("Transient model failure" in m and "rolled back" in m for m in messages)
    assert any("Agent error" in m for m in messages)
    assert all(r.exc_info for r in caplog.records)                # logger.exception: stack traces included
