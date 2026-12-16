"""History trimming that Gemini accepts, repair of a broken history, and the tool-call budget."""
from types import SimpleNamespace

import pytest
from strands.agent.conversation_manager import SlidingWindowConversationManager

from src.agents.guards import ProviderSafeWindow, ToolCallBudget, repair_history, strip_invalid_prefix


def user(text="hi"):
    return {"role": "user", "content": [{"text": text}]}


def assistant(text="ok"):
    return {"role": "assistant", "content": [{"text": text}]}


def tool_pair(i):
    return [
        {"role": "assistant", "content": [{"toolUse": {"toolUseId": f"t{i}", "name": "x", "input": {}}}]},
        {"role": "user", "content": [{"toolResult": {"toolUseId": f"t{i}", "status": "success",
                                                      "content": [{"text": "ok"}]}}]},
    ]


def looping_turn(calls=23):
    """One customer message followed by a runaway tool loop, as in the failing session."""
    msgs = [user()]
    for i in range(calls):
        msgs += tool_pair(i)
    return msgs + [assistant("done")]


def run(manager, messages):
    agent = SimpleNamespace(messages=messages, state=SimpleNamespace(get=lambda *a, **k: None))
    manager.reduce_context(agent)
    return agent.messages


def starts_validly(messages):
    first = messages[0]
    return first["role"] == "user" and not any("toolResult" in b for b in first["content"])


def test_stock_strands_leaves_a_history_that_starts_with_a_function_call():
    # This is the failure: documented so an upgrade that fixes it is noticed.
    trimmed = run(SlidingWindowConversationManager(window_size=40), looping_turn())
    assert not starts_validly(trimmed) and "toolUse" in trimmed[0]["content"][0]


def test_provider_safe_window_never_starts_at_a_function_call():
    trimmed = run(ProviderSafeWindow(window_size=40), looping_turn())
    assert starts_validly(trimmed)


def test_provider_safe_window_still_trims_at_a_user_message_when_it_can():
    msgs = []
    for i in range(30):
        msgs += [user(f"q{i}"), assistant(f"a{i}")]                  # 60 plain messages
    trimmed = run(ProviderSafeWindow(window_size=40), msgs)
    assert len(trimmed) <= 40 and starts_validly(trimmed)


def test_a_tool_heavy_turn_followed_by_normal_turns_is_trimmed_later():
    msgs = looping_turn() + [user("next"), assistant("reply")] * 10
    trimmed = run(ProviderSafeWindow(window_size=40), msgs)
    assert starts_validly(trimmed) and len(trimmed) <= 40


@pytest.mark.parametrize("history,dropped", [
    ([user(), assistant()], 0),
    (tool_pair(1) + [user("hello"), assistant()], 2),                # starts at a function call
    ([assistant("stray")] + [user(), assistant()], 1),
    ([tool_pair(1)[1], user(), assistant()], 1),                      # starts at an orphaned result
    (tool_pair(1) + tool_pair(2), 4),                                 # nothing valid to start from
    ([], 0),
])
def test_strip_invalid_prefix(history, dropped):
    msgs = list(history)
    assert strip_invalid_prefix(msgs) == dropped
    assert not msgs or starts_validly(msgs)


class Event(SimpleNamespace):
    pass


def test_tool_call_budget_cancels_calls_past_the_limit_and_resets_each_turn():
    budget = ToolCallBudget(limit=3)
    budget._reset(None)
    events = [Event(cancel_tool=False) for _ in range(5)]
    for e in events:
        budget._count(e)
    assert [bool(e.cancel_tool) for e in events] == [False, False, False, True, True]
    assert "reply to the customer" in events[3].cancel_tool
    budget._reset(None)                                              # next customer message
    fresh = Event(cancel_tool=False)
    budget._count(fresh)
    assert fresh.cancel_tool is False


def test_budget_registers_on_both_events():
    seen = []
    registry = SimpleNamespace(add_callback=lambda event, fn: seen.append(event.__name__))
    ToolCallBudget().register_hooks(registry)
    assert seen == ["BeforeInvocationEvent", "BeforeToolCallEvent"]


def test_orchestrator_heals_a_stored_history_that_starts_with_a_function_call(monkeypatch):
    import src.agents.orchestrator as orch

    class FakeAgent:
        def __init__(self, **kwargs):
            self.kwargs = kwargs
            self.messages = [*tool_pair(1), user("hello"), assistant("hi")]
    monkeypatch.setattr(orch.Agent, "__init__", lambda self, **kw: FakeAgent.__init__(self, **kw))
    monkeypatch.setattr(orch, "AgentCoreMemorySessionManager", lambda **kw: object())
    monkeypatch.setattr(orch, "AgentCoreMemoryConfig", lambda **kw: SimpleNamespace(**kw))
    for name in ("IntakeAgent", "PricingAgent", "PolicyAgent"):
        monkeypatch.setattr(orch, name, lambda intake: object())
    monkeypatch.setattr(orch, "build_finalise_tool", lambda intake: object())

    agent = orch.OrchestratorAgent("s-1", "u-1", intake=object())
    assert agent.messages[0]["content"][0]["text"] == "hello"
    assert isinstance(agent.kwargs["conversation_manager"], ProviderSafeWindow)
    assert any(isinstance(h, ToolCallBudget) for h in agent.kwargs["hooks"])


# ---- repair_history: what a turn that failed part-way leaves in AgentCore Memory
GOOD = [user("hi"), assistant("hello")]


def repaired(history):
    msgs = list(history)
    dropped = repair_history(msgs)
    return msgs, dropped


def test_a_clean_history_is_left_alone():
    msgs, dropped = repaired([*GOOD, user("next"), *tool_pair(1), assistant("done")])
    assert dropped == 0 and len(msgs) == 6


def test_a_prompt_with_no_reply_at_the_end_is_skipped():
    msgs, dropped = repaired([*GOOD, user("this turn failed")])
    assert msgs == GOOD and dropped == 1


def test_a_tool_call_whose_result_never_arrived_is_skipped():
    msgs, dropped = repaired([*GOOD, user("this turn failed"), tool_pair(1)[0]])
    assert msgs == GOOD and dropped == 2


def test_a_completed_tool_exchange_with_no_final_reply_is_skipped_with_its_prompt():
    # the model call AFTER the tool result is what failed
    msgs, dropped = repaired([*GOOD, user("this turn failed"), *tool_pair(1)])
    assert msgs == GOOD and dropped == 3


def test_a_dangling_tool_call_in_the_middle_is_removed_and_later_turns_survive():
    failed = [user("failed"), tool_pair(1)[0]]                          # toolUse, no result
    msgs, dropped = repaired([*GOOD, *failed, user("resent"), assistant("answer")])
    assert msgs == [*GOOD, user("failed"), user("resent"), assistant("answer")] and dropped == 1


def test_an_orphaned_tool_result_is_removed():
    msgs, dropped = repaired([*GOOD, tool_pair(1)[1], user("q"), assistant("a")])
    assert msgs == [*GOOD, user("q"), assistant("a")] and dropped == 1


def test_a_tool_exchange_in_the_middle_of_a_good_history_is_kept():
    history = [user("q"), *tool_pair(1), assistant("a"), user("q2"), *tool_pair(2), assistant("a2")]
    assert repaired(history) == (history, 0)


def test_nothing_usable_leaves_an_empty_history():
    msgs, dropped = repaired([tool_pair(1)[0]])
    assert msgs == [] and dropped == 1
