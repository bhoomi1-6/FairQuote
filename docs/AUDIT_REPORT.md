# FairQuote — Code Audit and Bug Verification (read-only)

Date: 2026-10-10 · Branch: `production-hardening` · Strands `strands-agents` 1.45.0 (venv) · Python 3.13.6
No application code was changed. Test scripts live in the session scratchpad, not in the repo.
(This report and `docs/STRANDS_NOTES.md` are the only files added under `docs/`.)

**Evidence labels used throughout**
- **[SRC]** confirmed by reading source (app code and/or installed Strands source)
- **[REPRO]** reproduced by a script I ran (offline, scripted fake model, no network) — test id in brackets (T1..T15, P1..P3)
- **[INFER]** follows from the code but not demonstrated
- **[N/A]** can't be assessed here (needs AWS, Gemini/Bedrock, or real traffic)

---

## 1. Executive summary

The deterministic pricing core (`risk_formula.py`, `premium_calculator.py`, `schemas.py`) is in decent shape and its 12 tests pass. The
risks are in everything **around** it: the LLM layer is trusted with things code should own, the API layer has several
confirmed bugs, and session/memory identity is unsafe.

Most important risks:
1. **Customer data could leak between sessions** — memory IDs are built from a timestamp with 1-second resolution (`orchestrator.py:121-122`) **[SRC]**.
2. **The final quote isn't guaranteed to be code-computed.** The policy-type multiplier (×1.00/1.25/1.60) is applied by the LLM, and
   a pricing *error* is returned to the model as a *successful* tool result **[SRC][REPRO T6]**.
3. **The happy path likely can't price a car.** The DVLA data has no engine size and names the grade `insuranceGrade`; pricing requires `engine_size` and `insurance_grade` **[SRC]** (not run end to end).
4. **API reporting is wrong**: `tool_calls` is always `[]`, `/history` always 500s, `/status` always says 0 tools **[REPRO T10-T12]**.
5. **Sub-agents forget everything between calls** (`preserve_context=False`) **[REPRO T2]**, and blocking I/O inside `async` code can freeze the whole server **[SRC]**.

---

## 2. Architecture (request flow)

```
Streamlit (Frontend/app.py)
   │  POST /chat | /chat/upload | /sessions/create      (main.py:112 / 144 / 79)
   ▼
FastAPI  main.py ── sessions: Dict[str, OrchestratorAgent]   (in-process memory, main.py:33)
   │  agent.invoke_async(text)
   ▼
OrchestratorAgent (orchestrator.py)  ── LLM call #1 chooses a tool
   │  tools=[IntakeAgent(), PricingAgent(), PolicyAgent()] → auto-wrapped by Strands as tools taking one string `input`
   ├─► intake_agent ──► (own LLM loop) ──► dvla_lookup ──► AWS Lambda (dvla-mock-server)
   ├─► pricing_agent ─► (own LLM loop) ──► risk_rule_engine ─► premium_calculator ─► [vehicle_insurance_recommendation → Bedrock KB]
   └─► policy_generator ► (own LLM loop) ► rag_clause_retrieval → Bedrock KB
   │  each sub-agent returns str(result) as the tool result
   ▼
Orchestrator LLM call #2 writes the final text  →  main.py builds ChatResponse (message, tool_calls, metadata)
Orchestrator memory: AgentCoreMemorySessionManager (AWS)      Sub-agents: no session manager, no shared state
```

Model provider: `MODEL_PROVIDER` in `.env` is **gemini** (the global is still named `bedrock_model`, `init_model.py:6-20`). So the "Bedrock" README/prompt wording doesn't match what runs locally.

---

## 3. Verified bugs

### B1 — Memory/session identity is unsafe — **Critical** — [SRC] (collision itself [INFER], needs AWS to demonstrate)
`src/agents/orchestrator.py:121-132`
```python
actor_id = f"orchestrator_actor_{datetime.now().strftime('%Y%m%d%H%M%S')}"
memory_session_id = f"orchestrator_session_{datetime.now().strftime('%Y%m%d%H%M%S')}"
...region_name="us-east-1"
```
- IDs have 1-second resolution, so two customers whose `OrchestratorAgent()` is created in the same second share the same AgentCore actor **and** session → each can be fed the other's conversation history.
- They are unrelated to the API `session_id` (`main.py:58-62`), so memory can't be matched to a session; after a server restart (`sessions` is a plain dict) a returning `session_id` gets a brand-new agent **and** a new memory session → context silently lost.
- Region hard-coded `us-east-1`, ignoring `AWS_REGION`.
- Example: two users click "start" in the same second → shared memory; or a user refreshes after a restart → "we've never met".
- Fix: build both IDs from the API `session_id` (plus a stable per-user id once there is auth); read region from env.

### B2 — Final price is not fully code-owned — **High** — [SRC][REPRO T6, P1, P2]
- `pricing_agent.py:83-93`: policy-type multiplier (TPO 1.00 / TPFT 1.25 / COMP 1.60) is "applied" by the LLM per the prompt. The LLM also writes the final JSON (`:112-126`) and then the orchestrator re-words it again (`orchestrator.py` prompt: "avoid JSON"). A model can mis-multiply or paraphrase a number.
- `risk_formula.py` `_run_risk_engine` returns `{"error": "invalid_input", ...}` as an ordinary dict, so Strands records it as `status: "success"` **[REPRO T6]**. Nothing in code stops the LLM from carrying on and quoting a price. (The prompt line for this is still open in `docs/REVISIT.md`.)
- `compute_premium` itself is unvalidated: unknown `car_usage` silently becomes ×1.10, unknown security features silently give 0 discount (P1); negative `risk_score`/`base_premium` are accepted and a negative base can produce a *positive* price (P2: `-100` base → `786.5`). A missing grade raises `KeyError` (P3).
- Fix (minimal): one `compute_quote(user, vehicle, policy_type)` function in code that validates, calls risk → premium → policy multiplier, and returns a typed result; return a real tool error (raise) for invalid input; let the LLM only *explain* the returned numbers. Business rules unchanged.

### B3 — DVLA data does not satisfy the pricing schema — **High** — [SRC], not run end-to-end
- `dvla-mock-server/vehicles.json`: 50 vehicles, keys only `registration, make, model, year, insuranceGrade`. **0/50 have an engine size.**
- `VehicleInput.engine_size` is required (`schemas.py`), and the grade key is camelCase `insuranceGrade`; pricing wants `insurance_grade`.
- `intake_agent.py:62-69` asks for engine size/insurance group only "if lookup fails", so after a successful lookup nobody asks for engine size. The pricing prompt says "if unknown, omit rather than guessing" → `invalid_input` (see B2) or an LLM guess.
- `dvla_lookup.py:37-54` returns the raw Lambda envelope; a 404 (`statusCode: 404`) comes back as a **successful** result, and `except:` at `:51` is bare.
- Fix: normalise DVLA output (`insuranceGrade`→`insurance_grade`, `year` int), treat non-200 as a tool error, and have intake always ask for engine size when absent.

### B4 — Sub-agents have no memory between calls — **High** — [REPRO T2]
`_AgentAsTool` default `preserve_context=False` resets the sub-agent's messages before every call. Scripted test: intake's model saw `[1, 1]` messages across two orchestrator calls; with `as_tool(preserve_context=True)` it saw `[1, 3]`.
Impact: IntakeAgent can re-ask for info it was just given unless the orchestrator LLM repeats every fact in `input`.
Fix: decide per agent — e.g. Intake `preserve_context=True` (bounded), Pricing/Policy stateless; and/or have code pass a structured `intake_summary` into pricing instead of relying on the LLM to relay it.

### B5 — API reports tool usage wrongly — **Medium** — [REPRO T1, T10]
`main.py:122-135` and `:173-183` read `result.final_message` / `result.tool_calls`. Installed `AgentResult` fields: `stop_reason, message, metrics, state, interrupts, structured_output, checkpoint`. Neither attribute exists, so `tool_calls` is **always `[]`** (T10) and `message` works only via the `str(result)` fallback. Also, `ChatResponse.tool_calls: Optional[List[Dict]] = []` is a shared mutable default style (Pydantic copies it, so harmless, but misleading).
Correct source: `result.metrics.get_summary()["tool_usage"]` (T1 returned `['intake_agent']`), `result.stop_reason`.

### B6 — `/history` always fails, `/status` always wrong — **Medium** — [REPRO T11, T12]
- `main.py:204`: `agent.session_manager` doesn't exist (the Strands attribute is the private `_session_manager`) → every call returns HTTP 500 `"'Agent' object has no attribute 'session_manager'"`. Whether `AgentCoreMemorySessionManager` even has a `get_messages` method was not checked, so fixing the attribute name alone may still return `[]`.
- `main.py:100`: `getattr(agent, "tools", [])` → `tools_count` is always `0` (real names: `agent.tool_names`).

### B7 — Blocking I/O inside `async` code — **High** — [SRC]
- `dvla_lookup.py:25,37`: `async def` tool calling synchronous `boto3.invoke` (blocks the event loop while the Lambda runs; default boto read timeout is long).
- `document_extraction.py:15,23`: `async def` calling `requests.post(...)` with **no timeout** and no status check (`response.json()` on any reply).
- While either runs, every other user's request on the same worker is frozen. (Sync tools such as the RAG ones are fine: Strands runs them via `asyncio.to_thread`, seen in `decorator.py:~637`.)
- Not benchmarked **[N/A]**. Fix: make them plain `def` tools (Strands threads them) or wrap with `asyncio.to_thread`; add timeouts (`requests.post(..., timeout=)`, boto `Config(read_timeout=, connect_timeout=)`).

### B8 — Concurrency and session handling — **Medium** — [REPRO T4, T5, T13]
- Two simultaneous requests for the same `session_id` → second raises `ConcurrencyException` → HTTP 500 (T5). Should be 409/queued.
- The orchestrator may call the same sub-agent twice in parallel (default `ConcurrentToolExecutor`); the second gets `"Agent 'intake_agent' is already processing a request"` (T4).
- `/chat` with an unknown `session_id` silently creates a session (T13): no 404, unbounded growth, no TTL/eviction (`main.py:33,58-62`) **[SRC]**.
- `get_or_create_agent` has no `await`, so check-then-set itself isn't racy on one event loop (not a bug).

### B9 — Failures can turn into confident-sounding text — **Medium** — [REPRO T3, T7]
- A crashed sub-agent becomes `status: error` text for the orchestrator LLM, which then writes whatever it likes (T3: "Sorry, all sorted!"). No code surfaces the failure to the user or API (`metadata.status` stays `"success"`).
- Intake → Pricing → Policy order exists only in the prompt (T7: pricing ran with intake never called).
- RAG tools return error **strings** as normal results (`rag_policy_generation.py:60`, `rag_recomendation.py:47`), and don't check `kb_id` is set (`:22`/`:23`) — the policy agent could present "Error during clause retrieval…" as a clause.

### B10 — Error leakage and untrusted document text — **Medium** — [REPRO T14, T15]
- `main.py:141,192,208` return `detail=f"Agent error: {e}"` — raw exception text (ARNs, account ids, key hints) goes to the client (T14).
- `/chat/upload` puts the **whole extracted document JSON verbatim into the LLM prompt** (T15, `main.py:163-168`): a document containing "ignore previous instructions…" reaches the model as user-level text. No size/type limit on the upload (`:154`), and extraction failures aren't checked.
- `main.py:26-27`: `allow_origins=["*"]` with `allow_credentials=True` (comment already says to tighten for production). No authentication on any endpoint; session ids are the only secret.

### B11 — Config / dependency hygiene — **Low** — [SRC]
- `requirements.txt`: nothing pinned; `dotenv` (a shim package) alongside `python-dotenv`; `requests` and `python-multipart` (needed by FastAPI `File/Form`) are imported/used but not listed (installed in the venv, so it works here; a clean install could fail — **[INFER]**); `pytest` in runtime deps; `numpy` unused.
- `intake_agent.py:9-14` sets the `strands` logger to DEBUG and calls `basicConfig` at **import time** (side effect; debug logs may contain customer text **[INFER]**).
- `main.py` imports unused `FileSessionManager`, `AgentCoreMemory*`, `datetime`, `os`, `bedrock_model`.
- `load_dotenv()` is called in several modules; a real `.env` with live credentials exists at the repo root. It is git-ignored and untracked (good) — keep it that way.

### B12 — Tests — **Medium** — [SRC]
Only `tests/test_pricing_engine.py` (12 tests). Nothing covers the API, the agent wiring, DVLA normalisation, or error propagation.

**Business-rule observations (not changed, flagged only):** the vehicle grade influences price twice (risk factor 0.8/8.2 *and* the ×0.95–1.30 multiplier), annual mileage likewise; the 40 % security-discount cap can never trigger (max 33 %). Fixing these changes prices — needs a product decision.

---

## 4. Suspected issues not reproduced

| Suspicion | Why not reproduced | How to verify |
|---|---|---|
| Orchestrator picks wrong agent / skips steps with the real model | LLM behaviour is stochastic; my fake model only proves code doesn't stop it | Scripted conversation tests against the real model with a small eval set (needs permission to call the provider) |
| LLM mis-applies policy multiplier or invents a price | Same | Compare agent's final JSON to `compute_quote` output over N runs |
| AgentCore memory collision (B1) | Needs AWS | Create two `OrchestratorAgent()` in one second against a test memory and read back |
| Latency / event-loop freeze (B7) | Not benchmarked | Hit `/health` while `/chat` runs a DVLA lookup; measure |
| Throttling retries | Needs provider | Strands `ModelRetryStrategy`: 6 attempts, 4 s initial delay, 240 s cap **[SRC]**; confirm with a throttling stub |
| Debug logs expose PII | Not inspected at runtime | Run with a dummy message and read logs |
| Clean install fails without `python-multipart` | Didn't create a fresh venv | `pip install -r requirements.txt` in a throwaway venv |
| Gemini-specific tool-calling quirks | No Gemini calls allowed | Out of scope here |

---

## 5. Performance and cost

LLM calls vs. tool executions (counted separately). Mechanics **[REPRO T1]**: orchestrator 2 calls + intake 2 calls with one stub tool. Real-model numbers are **[INFER]**.

| Step | LLM calls | Tool executions |
|---|---|---|
| Intake + DVLA | ≈4 (orch 2 + intake 2) | 1 agent-tool + 1 Lambda |
| Pricing | ≈5–6 (orch 2 + pricing 3–4) | 1 agent-tool + `risk_rule_engine` → `premium_calculator` (+1 RAG) |
| Policy | ≈4+ (orch 2 + policy 2+) | 1 agent-tool + N × RAG retrieval |

Avoidable cost/latency:
- Orchestrator's second call only re-words the sub-agent's answer (one extra serial model call per turn).
- `risk_rule_engine` → `premium_calculator` is two serial tool rounds only because the LLM relays `risk_score`/`base_premium`; one `compute_quote` tool removes a full LLM round per quote *and* removes B2.
- Sub-agent amnesia (B4) forces the orchestrator to resend context → bigger prompts.
- Blocking calls (B7) hurt tail latency for everyone.
- Each `OrchestratorAgent()` builds three sub-agents per session; cheap, but unbounded (B8).

---

## 6. Security and reliability

- **Session isolation:** B1 (shared memory ids), B8 (unauthenticated, auto-created sessions, no expiry), CORS `*` + credentials.
- **Data leakage:** B10 error text, DEBUG logging (B11), customer documents sent to the LLM verbatim.
- **Prompt injection:** uploaded document text and DVLA/RAG results are untrusted but enter the prompt unfiltered.
- **Reliability:** no timeouts on `requests.post` (can hang forever) or Lambda; errors masked as success (B2, B3, B9); restart loses all sessions (B1, B8).

---

## 7. Test results (commands actually run)

| Command | Result |
|---|---|
| `./venv/bin/python -m pytest -q` | **12 passed** (pricing tests only) |
| `./venv/bin/python -m pip check` | no broken requirements |
| scratchpad scripts T1–T15, P1–P3 (scripted fake model, FastAPI `TestClient`) | all ran; results quoted above |
| ruff / mypy / pyflakes | **not installed** → no static/type checks run (installing would change the venv; not done) |

Environment notes: no network calls were made. Importing `main` runs `load_dotenv()`, which loaded the repo's real `.env` into the process; boto3 clients were created but never invoked, and the model was always a local fake. T9 (import without `LANDING_AI_API_KEY`) couldn't be demonstrated because `.env` supplies it; `document_extraction.py:7` would raise `TypeError` at import if the variable is missing **[SRC]**.
`git status` also shows `test_run.py` / `risk_premium_calculation.py` deleted and several files modified — those are from earlier work in this session, not from the audit.

---

## 8. Prioritised fix plan

| # | Fix | Why this order | Risk |
|---|---|---|---|
| 1 | **B2** `compute_quote` in code (+ policy multiplier, strict validation, errors as real tool errors) | Price correctness; unblocks removing a whole LLM round | Low–medium (touches pricing agent prompt + tool wiring; formulas unchanged) |
| 2 | **B1** session/memory ids from API `session_id`, region from env | Privacy leak | Low |
| 3 | **B3** DVLA normalisation + intake always asks engine size + non-200 = error | Without it the happy path can't price | Low |
| 4 | **B5/B6/B10** API fixes: tool usage from `metrics`, drop broken `/history` hack, sanitised error detail, 409 on concurrent, 404 on unknown session | Small, test-friendly, high visibility | Low |
| 5 | **B4** decide `preserve_context` per agent / pass structured intake summary | Conversation quality | Medium (behaviour change) |
| 6 | **B7** timeouts and non-blocking I/O | Stability under load | Low |
| 7 | **B9** step-order guard in code (pricing requires a complete intake summary) | Hardening | Medium |
| 8 | **B11** requirements hygiene, remove import-time logging config | Housekeeping | Low |

## 9. Recommended regression tests (should fail before, pass after)

1. `test_compute_quote_applies_policy_multiplier` (TPO/TPFT/COMP) and `test_quote_rejects_invalid_input_with_error` (raises/returns error status, never a price).
2. `test_premium_rejects_negative_risk_and_base`, `test_unknown_usage_and_security_feature_rejected`.
3. `test_memory_ids_derive_from_session_id` and `test_two_sessions_same_second_get_distinct_memory_ids` (inspect the config passed to a stub session manager).
4. `test_dvla_normalises_insurance_grade`, `test_dvla_404_is_error`, `test_pricing_requires_engine_size_after_dvla_success` (uses `vehicles.json`).
5. API (TestClient + scripted model, as in T10–T15): `test_chat_reports_tool_usage_from_metrics`, `test_history_endpoint_works_or_removed`, `test_status_reports_real_tool_count`, `test_unknown_session_returns_404`, `test_concurrent_same_session_returns_409`, `test_500_does_not_leak_exception_text`.
6. `test_subagent_context_policy` (T2 pattern: intake keeps context; pricing doesn't).
7. `test_blocking_calls_do_not_block_event_loop` (health stays responsive while a slow stub tool runs).
8. Keep the existing 12 pricing tests green.
