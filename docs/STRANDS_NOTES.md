# How Strands wires agents together (and what that means for FairQuote)

Source read: `strands-agents` **1.45.0** in `underwriting-agentic-service/venv`
(`strands/tools/registry.py`, `strands/agent/_agent_as_tool.py`, `strands/agent/agent.py`,
`strands/tools/executors/`, `strands/event_loop/`). Nothing here was run against Bedrock;
claims marked **[inferred]** follow from the code but are not measured (see "How to verify").

## 0. How `tools=[IntakeAgent(), ...]` becomes a callable tool

`ToolRegistry.process_tools` (`tools/registry.py`) walks the list and tries each branch in order
(string path, dict, module, `AgentTool`/`@tool`, iterable, `ToolProvider`). An `Agent` instance
matches none of those, so it falls to the last branch (registry.py ~146):

```python
elif isinstance(tool, AgentBase) and hasattr(tool, "as_tool") and callable(tool.as_tool):
    wrapped_tool = tool.as_tool()
```

`Agent.as_tool()` returns `_AgentAsTool(self, name=self.name, description=self.description, preserve_context=False)`.
So in `orchestrator.py` the three sub-agents become three tools:

| Tool name (from `name=`) | Description the LLM sees (from `description=`) |
|---|---|
| `intake_agent`     | "Collects user data, validates inputs, and enriches via tools like DVLA lookup." |
| `pricing_agent`    | "Computes risk score and insurance premium from validated intake data." |
| `policy_generator` | "PolicyAgent retrieves relevant policy clauses using RAG ..." |

Every one of them has the same schema: **one string parameter, `input`**. That string is the
*only* thing the sub-agent receives. `tool_spec` is hard-coded in `_AgentAsTool`.

Note the tool is called `policy_generator`, but the orchestrator prompt calls it "Policy Agent".

## 1. How does the orchestrator decide where to route?

There is **no routing code**. Routing is the orchestrator LLM's tool choice, driven by:
1. the three tool specs above (name + description + the `input` string), and
2. `ORCHESTRATOR_SYSTEM_PROMPT` (the keyword hints: "DVLA/extract" -> Intake, "how much" -> Pricing, ...).

Consequences:
- The prompt says "Intake Agent / Pricing Agent / Policy Agent" but the real tool names are
  `intake_agent / pricing_agent / policy_generator`. The model has to map between them. Works
  today, but renaming either side silently changes routing quality.
- "Strict order Intake -> Pricing -> Policy" is a *request* to the model, not enforced. Nothing in
  code stops a pricing call before intake finished.
- The orchestrator can call several tools in one turn. The default executor is
  `ConcurrentToolExecutor` (`agent.py:457`), so parallel tool calls in one model response run concurrently.

## 2. How many LLM calls does one step cost?  **[inferred]**

One orchestrator turn = a loop of "model call -> run requested tools -> model call ..." until the
model answers with text. Each sub-agent runs its *own* full loop inside the tool call.

| User step | Orchestrator calls | Sub-agent calls | Total (typical) |
|---|---|---|---|
| Intake with DVLA lookup | 2 (decide -> final text) | 2 (call `dvla_lookup` -> text) | **~4** |
| Intake, no tool needed (just a question back) | 2 | 1 | **~3** |
| Pricing | 2 | 3+ (`risk_rule_engine` -> `premium_calculator` [needs the first result, so a separate round] -> text; +1 if RAG recommendation) | **~5-6** |
| Policy | 2 | 2+ (`rag_clause_retrieval` per section/retry -> text) | **~4+** |

Rules of thumb: orchestrator costs a fixed **2**; each sub-agent costs **1 + number of sequential tool rounds**.
Latency is serial (orchestrator waits for the sub-agent), so a pricing turn is ~5 sequential Bedrock
calls. Throttling retries add more: `ModelRetryStrategy` defaults to 6 attempts with exponential backoff
(4s, 4s, 8s, ... capped at 240s) -- so a throttled call can stall a request for minutes.

## 3. How is state shared between agents?

**Short answer: it isn't, except through text.**

- `_AgentAsTool.stream()` calls `self._agent.stream_async(prompt)` with only the `input` string.
  It does **not** forward `invocation_state`. Sub-agents cannot see the orchestrator's messages or `agent.state`.
- Sub-agent -> orchestrator: the reply is `str(result)` (text blocks joined) as the tool result.
  If the sub-agent used `structured_output` it is passed as JSON instead; FairQuote doesn't use that.
- The only shared context is therefore (a) whatever the orchestrator LLM chooses to write into `input`
  and (b) what it chooses to relay back. If it forgets a field when delegating, the sub-agent never sees it.
- **`preserve_context=False` (the default we are using) resets the sub-agent before every call**
  (`_reset_agent_state`: messages and `agent.state` restored to their construction-time snapshot).
  So **IntakeAgent has no memory between calls**. Multi-turn data collection only works because the
  orchestrator re-sends the accumulated facts in each `input`. The intake agent will happily
  re-ask for things it was told one turn ago if the orchestrator doesn't repeat them.
  To keep sub-agent history: `IntakeAgent().as_tool(preserve_context=True)` (but then it grows unbounded
  and, per `__init__`, `preserve_context=False` *raises* if the sub-agent has a session manager).
- Orchestrator memory: `AgentCoreMemorySessionManager` with `actor_id`/`memory_session_id` built from
  `datetime.now()` **at construction**. That is a new memory session per `OrchestratorAgent()`, unrelated
  to the API `session_id`. `main.py` keeps agents in an in-process dict, so a server restart loses
  the agent object and starts a fresh memory session -- the old memory is never re-attached.
- The pricing numbers are passed as text through two LLM hops (pricing agent -> orchestrator -> user), and the
  orchestrator prompt tells it to hide JSON. The deterministic result gets re-written by a model twice.

## 4. How does it fail?

| Failure | What actually happens |
|---|---|
| Sub-agent raises | Caught in `_AgentAsTool.stream`; returned to the orchestrator as a tool result `status="error"`, text `"Agent error: ..."`. The orchestrator LLM then decides what to do (retry / apologise / possibly paper over it). No exception reaches `main.py`. |
| Sub-agent produces no result | Error result: `"Agent did not produce a result"`. |
| Same sub-agent called twice in parallel | Second call returns error `"Agent '<name>' is already processing a request"` (non-blocking lock). |
| A normal `@tool` (e.g. `dvla_lookup`, `risk_rule_engine`) raises | Converted to an error tool result the sub-agent's LLM sees. Our `_run_risk_engine` instead *returns* `{"error": "invalid_input", ...}` as a **successful** result -- the model has to notice it. (Prompt line for this is still on `docs/REVISIT.md`.) |
| Bedrock throttling | Retried up to 6 attempts with backoff; then `ModelThrottledException` propagates. |
| Context too large / max tokens | `ContextWindowOverflowException` / `MaxTokensReachedException` bubble up unwrapped from the orchestrator -> `main.py` returns HTTP 500 `"Agent error: ..."`. |
| Two requests for the same session at once | `Agent` uses `ConcurrentInvocationMode.THROW` -> `ConcurrencyException` -> HTTP 500. |
| Orchestrator picks the wrong agent / skips one | Nothing detects it; ordering lives only in the prompt. |

### Bug found in `main.py`
`AgentResult` (agent/agent_result.py) has fields `stop_reason, message, metrics, state, interrupts,
structured_output, checkpoint`. It has **no `final_message` and no `tool_calls`**. So
`getattr(result, "final_message", str(result))` always falls back to `str(result)` (fine), but
`hasattr(result, "tool_calls")` is always false, so **`ChatResponse.tool_calls` is always `[]`**.
Real tool usage is in `result.metrics.tool_metrics` / `result.metrics.get_summary()`.

## How to verify (not done yet)
```python
result = await agent.invoke_async("...")
s = result.metrics.get_summary()
print(s["total_cycles"], s["tool_usage"].keys(), s["accumulated_usage"])
```
`total_cycles` on the orchestrator = its model calls; each sub-agent's own cycles appear in the
per-tool metrics. Run one intake, one pricing and one policy turn and compare to the table in section 2.

## Recommended follow-ups (not applied)
1. Decide on `preserve_context=True` for `IntakeAgent` (needs explicit `.as_tool(...)` in `orchestrator.py`).
2. Make prompt names match tool names (or set `as_tool(name=..)` explicitly).
3. Fix `tool_calls` extraction in `main.py` using `result.metrics`.
4. Tie `memory_session_id`/`actor_id` to the API `session_id` instead of `datetime.now()`.
5. Add a prompt line / code check for `{"error": "invalid_input"}` results.
