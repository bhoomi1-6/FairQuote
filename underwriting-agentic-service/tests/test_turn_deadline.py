"""A turn can't hold a session forever: it has a deadline, the session is freed however the turn ends, and a second
message sent while one is running is told so (409), not left to wait for a lock that never opens.

This is the bug where a throttled model call kept running after the frontend proxy gave up at 58 s: Resend got
"a request for this session is already in progress", and so did every attempt after a page refresh.
"""
import asyncio
import time

import httpx
import pytest
from strands import Agent
from strands.models import Model

import main
from test_api import PDF, StubAgent, _new_session, _token, client  # noqa: F401  (client is a fixture)
from src.config.retry import make_retry_strategy, make_transient_retry
from src.intake.service import IntakeService


class Slow(StubAgent):
    """Answers after `delay` seconds; while it waits, its history holds the dangling prompt Strands would add."""
    delay = 0.0
    fail_with = None

    def __init__(self, memory_session_id, actor_id, session_id=None):
        super().__init__(memory_session_id, actor_id)

    async def invoke_async(self, prompt):
        if Slow.delay or Slow.fail_with:
            self.messages.append({"role": "user", "content": [{"text": prompt}]})
        if Slow.fail_with:
            raise Slow.fail_with
        await asyncio.sleep(Slow.delay)
        if Slow.delay:
            self.messages.pop()                       # a finished turn has no dangling prompt
        return await super().invoke_async(prompt)


@pytest.fixture
def slow(client, monkeypatch):
    monkeypatch.setattr(main, "build_agent", Slow)
    monkeypatch.setattr(main, "TURN_TIMEOUT_SECONDS", 0.3)
    Slow.delay, Slow.fail_with = 0.0, None
    yield Slow
    Slow.delay, Slow.fail_with = 0.0, None


def chat(client, sid, text="hello"):
    return client.post("/chat", json={"session_id": sid, "message": text}, headers=_token("alice"))


# ---- the deadline
def test_a_turn_past_its_deadline_is_a_503_not_a_wait(client, slow):
    sid = _new_session(client)
    slow.delay = 5
    started = time.monotonic()
    r = chat(client, sid)
    assert time.monotonic() - started < 2                       # it did not wait for the 5 s
    assert r.status_code == 503
    assert r.headers["retry-after"] == "5"
    assert r.json()["detail"] == main.TIMEOUT_DETAIL
    assert "try your last message again" in r.json()["detail"]


def test_the_session_is_free_straight_after_a_timeout_so_resend_works(client, slow):
    sid = _new_session(client)
    slow.delay = 5
    assert chat(client, sid).status_code == 503
    assert not main._locks[sid].locked()
    slow.delay = 0
    r = chat(client, sid)                                       # the customer presses Resend
    assert r.status_code == 200 and r.json()["message"] == "hello"


def test_a_timed_out_turn_is_rolled_back_and_leaves_saved_details_alone(client, slow):
    sid = _new_session(client)
    main.intake_store.add_customer_message(sid, "I'm 34")
    IntakeService(sid, main.intake_store).save_fields({"age": {"value": 34, "customer_said": "I'm 34"}})
    assert chat(client, sid, "first").status_code == 200
    before = len(main._agents[sid].messages)
    slow.delay = 5
    assert chat(client, sid, "second").status_code == 503
    assert len(main._agents[sid].messages) == before            # the dangling prompt was dropped
    assert main.intake_store.confirmed_values(sid) == {"age": 34}
    assert main.intake_store.last_assistant_message(sid) == "hello"      # nothing recorded for the failed turn


def test_a_repeat_timeout_still_frees_the_session_each_time(client, slow):
    sid = _new_session(client)
    slow.delay = 5
    for _ in range(3):
        assert chat(client, sid).status_code == 503
        assert not main._locks[sid].locked()


def test_a_slow_document_extraction_counts_towards_the_deadline(client, slow, monkeypatch):
    async def slow_extract(data):
        await asyncio.sleep(5)
        return {"markdown": "x"}
    monkeypatch.setattr(main, "extract_document", slow_extract)
    sid = _new_session(client)
    r = client.post("/chat/upload", data={"session_id": sid, "message": "read it"}, headers=_token("alice"),
                    files={"file": ("a.pdf", PDF, "application/pdf")})
    assert r.status_code == 503 and r.json()["detail"] == main.TIMEOUT_DETAIL
    assert not main._locks[sid].locked()


def test_an_ordinary_network_timeout_keeps_its_own_message(client, slow):
    sid = _new_session(client)
    slow.fail_with = asyncio.TimeoutError()                      # raised at once: not our deadline
    r = chat(client, sid)
    assert r.status_code == 503 and r.json()["detail"] == main.UNAVAILABLE_DETAIL
    assert not main._locks[sid].locked()


def test_a_real_bug_still_frees_the_session(client, slow):
    sid = _new_session(client)
    slow.fail_with = ValueError("bug")
    assert chat(client, sid).status_code == 500
    assert not main._locks[sid].locked()


def test_the_deadline_is_below_the_frontend_proxys_timeout():
    # Frontend/src/lib/backend-proxy.ts REQUEST_TIMEOUT_MS is 58 000 ms. If the proxy gave up first the customer would
    # be told to resend while this turn still held the session.
    assert 0 < main.TURN_TIMEOUT_SECONDS < 58


# ---- a message sent while another is running
def test_a_second_message_gets_409_while_a_turn_runs_and_status_says_busy(client, monkeypatch):
    class Gated(StubAgent):
        started: asyncio.Event
        release: asyncio.Event

        def __init__(self, memory_session_id, actor_id, session_id=None):
            super().__init__(memory_session_id, actor_id)

        async def invoke_async(self, prompt):
            Gated.started.set()
            await Gated.release.wait()
            return await super().invoke_async(prompt)

    monkeypatch.setattr(main, "build_agent", Gated)
    monkeypatch.setattr(main, "TURN_TIMEOUT_SECONDS", 30)
    headers = _token("alice")

    async def scenario():
        Gated.started, Gated.release = asyncio.Event(), asyncio.Event()
        transport = httpx.ASGITransport(app=main.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
            sid = (await http.post("/sessions/create", headers=headers)).json()["session_id"]
            idle = (await http.get(f"/sessions/{sid}/status", headers=headers)).json()

            first = asyncio.create_task(http.post("/chat", json={"session_id": sid, "message": "one"}, headers=headers))
            await asyncio.wait_for(Gated.started.wait(), 5)
            second = await http.post("/chat", json={"session_id": sid, "message": "two"}, headers=headers)
            busy = (await http.get(f"/sessions/{sid}/status", headers=headers)).json()

            Gated.release.set()
            done = await first
            after = (await http.get(f"/sessions/{sid}/status", headers=headers)).json()
            retry = await http.post("/chat", json={"session_id": sid, "message": "two"}, headers=headers)
            return idle, second, busy, done, after, retry

    idle, second, busy, done, after, retry = asyncio.run(scenario())
    assert idle["busy"] is False and idle["tools_count"] == 3          # the rest of the status is unchanged
    assert second.status_code == 409 and "already in progress" in second.json()["detail"]
    assert busy["busy"] is True
    assert done.status_code == 200
    assert after["busy"] is False
    assert retry.status_code == 200                                    # the held message goes through once it is free


def test_a_stuck_turn_frees_itself_and_a_waiting_message_then_succeeds(client, monkeypatch):
    """The reported bug end to end: the first turn never finishes; the deadline ends it; the resend works."""
    class Stuck(StubAgent):
        calls = 0

        def __init__(self, memory_session_id, actor_id, session_id=None):
            super().__init__(memory_session_id, actor_id)

        async def invoke_async(self, prompt):
            Stuck.calls += 1
            if Stuck.calls == 1:
                await asyncio.sleep(3600)                               # e.g. a throttled call retrying
            return await super().invoke_async(prompt)

    monkeypatch.setattr(main, "build_agent", Stuck)
    monkeypatch.setattr(main, "TURN_TIMEOUT_SECONDS", 0.5)
    headers = _token("alice")

    async def scenario():
        transport = httpx.ASGITransport(app=main.app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
            sid = (await http.post("/sessions/create", headers=headers)).json()["session_id"]
            first = asyncio.create_task(http.post("/chat", json={"session_id": sid, "message": "one"}, headers=headers))
            await asyncio.sleep(0.1)
            early = await http.post("/chat", json={"session_id": sid, "message": "one"}, headers=headers)   # a resend too soon
            timed_out = await first
            resend = await http.post("/chat", json={"session_id": sid, "message": "one"}, headers=headers)
            return early, timed_out, resend

    early, timed_out, resend = asyncio.run(scenario())
    assert early.status_code == 409
    assert timed_out.status_code == 503 and timed_out.json()["detail"] == main.TIMEOUT_DETAIL
    assert resend.status_code == 200


# ---- a real Strands agent stays usable after a timeout cancels it
class HangsOnce(Model):
    def __init__(self):
        self.calls = 0

    def update_config(self, **kw):
        pass

    def get_config(self):
        return {}

    async def structured_output(self, *a, **k):
        raise NotImplementedError
        yield

    async def stream(self, messages, tool_specs=None, system_prompt=None, **kw):
        self.calls += 1
        if self.calls == 1:
            await asyncio.sleep(3600)
        yield {"messageStart": {"role": "assistant"}}
        yield {"contentBlockDelta": {"delta": {"text": "hello"}}}
        yield {"contentBlockStop": {}}
        yield {"messageStop": {"stopReason": "end_turn"}}


def test_a_real_agent_cancelled_by_the_deadline_can_run_again_and_its_history_rolls_back():
    async def scenario():
        agent = Agent(model=HangsOnce(), name="t", retry_strategy=make_retry_strategy(),
                      hooks=[make_transient_retry()], callback_handler=None)
        snapshot = len(agent.messages)
        with pytest.raises(asyncio.TimeoutError):
            await asyncio.wait_for(agent.invoke_async("first"), timeout=0.3)
        left = len(agent.messages)
        main._discard_failed_turn(agent, snapshot)
        second = await asyncio.wait_for(agent.invoke_async("second"), timeout=5)
        return left, len(agent.messages), str(second)

    left, after_rollback_and_retry, reply = asyncio.run(scenario())
    assert left == 1                                                    # the dangling prompt
    assert "hello" in reply and after_rollback_and_retry == 2           # prompt + reply, nothing stale
