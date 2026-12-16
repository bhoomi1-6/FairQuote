"""Guards that keep a long or looping conversation valid for the model provider.

What went wrong without them: the orchestrator looped (13 intake_agent + 10 finalise_intake calls in one
turn), which filled Strands' 40-message window with tool messages only. With no plain user message left
to trim at, Strands falls back to cutting at an assistant(toolUse) message. Gemini rejects a history
that starts with a function call ("function call turn comes immediately after a user turn or after a
function response turn"), so every later request in that session returned 400.
"""
from typing import Any, List

from strands.agent.conversation_manager import SlidingWindowConversationManager
from strands.hooks import BeforeInvocationEvent, BeforeToolCallEvent, HookProvider, HookRegistry

DEFAULT_TOOL_CALLS_PER_TURN = 8


class ProviderSafeWindow(SlidingWindowConversationManager):
    """Sliding window that only ever trims at a plain user message.

    Strands' fallback (trim at an assistant(toolUse) + user(toolResult) pair) is accepted by some
    providers but not by Gemini. Without it, a tool-only stretch is simply kept until the next
    plain user message gives a valid place to cut.
    """

    def _find_tool_pair_trim_point(self, messages, start_index):
        return None


def _is_plain_user(message: dict) -> bool:
    return message.get("role") == "user" and not any(
        isinstance(block, dict) and "toolResult" in block for block in message.get("content", [])
    )


def strip_invalid_prefix(messages: List[dict]) -> int:
    """Drop leading messages until the history starts with a plain user message.

    Repairs a session whose stored history was already trimmed badly. Returns how many were dropped
    (all of them are dropped if the history has no plain user message at all).
    """
    start = next((i for i, m in enumerate(messages) if _is_plain_user(m)), len(messages))
    del messages[:start]
    return start


def _tool_ids(message: dict, kind: str) -> set:
    return {b[kind]["toolUseId"] for b in message.get("content", []) if isinstance(b, dict) and kind in b}


def repair_history(messages: List[dict]) -> int:
    """Remove what a provider can't be sent, in place. Returns how many messages were dropped.

    AgentCore Memory stores each message the moment it is added, so a turn that fails part-way (say the
    model call after a tool result) leaves its messages behind: a user prompt with no reply, or a toolUse
    whose result never arrived. They can't be deleted from memory, so they are skipped whenever the
    history is rebuilt:
      - an assistant toolUse with no matching toolResult right after it, and a toolResult with no toolUse
      - a history that doesn't start at a plain user message (see strip_invalid_prefix)
      - a tail that isn't a finished assistant reply (the customer resends, so the dangling prompt goes)
    """
    before = len(messages)
    kept: List[dict] = []
    i = 0
    while i < len(messages):
        message = messages[i]
        uses = _tool_ids(message, "toolUse") if message.get("role") == "assistant" else set()
        following = messages[i + 1] if i + 1 < len(messages) else None
        if uses:
            if following and following.get("role") == "user" and uses <= _tool_ids(following, "toolResult"):
                kept += [message, following]
                i += 2
                continue
            i += 1                                   # dangling toolUse
            continue
        if message.get("role") == "user" and _tool_ids(message, "toolResult"):
            i += 1                                   # orphaned toolResult
            continue
        kept.append(message)
        i += 1
    strip_invalid_prefix(kept)
    while kept and not (kept[-1].get("role") == "assistant" and not _tool_ids(kept[-1], "toolUse")):
        kept.pop()
    messages[:] = kept
    return before - len(messages)


class ToolCallBudget(HookProvider):
    """Cancels tool calls beyond a per-turn limit so a confused agent can't loop.

    The cancelled call returns an error result that tells the model to stop and answer the customer.
    """

    def __init__(self, limit: int = DEFAULT_TOOL_CALLS_PER_TURN):
        self.limit = limit
        self.used = 0

    def register_hooks(self, registry: HookRegistry, **kwargs: Any) -> None:
        registry.add_callback(BeforeInvocationEvent, self._reset)
        registry.add_callback(BeforeToolCallEvent, self._count)

    def _reset(self, event) -> None:
        self.used = 0

    def _count(self, event) -> None:
        self.used += 1
        if self.used > self.limit:
            event.cancel_tool = (
                "Tool call limit for this turn reached. Do not call more tools: "
                "reply to the customer with what you know and wait for their next message."
            )
