# Supervisor Agent Design

**Date:** 2026-04-14  
**Status:** Approved  
**Scope:** Replace the LangGraph `StateGraph` pipeline with an LLM-backed supervisor that owns the execution loop and orchestrates all pipeline agents.

---

## 1. Architecture Overview

The LangGraph `StateGraph` is removed. `build_pipeline()` in `pipeline.py` is replaced by `run_pipeline(customer_id: str) -> SDRState` — a plain async function that owns the full execution loop.

```
run_pipeline(customer_id)
  │
  ├── initialize SDRState
  │
  └── loop (max 10 iterations):
        supervisor_node(state, iteration)   ← gpt-5.4-nano, returns SupervisorDecision
          │
          ├── next_action = "scout"    → scout_node(state, instructions)
          ├── next_action = "write"    → writer_node(state, instructions)
          ├── next_action = "qualify"  → qualifier_node(state, instructions)
          ├── next_action = "escalate" → notify_founder(state, reason) → break
          └── next_action = "done"    → break
```

`pipeline.py` still defines `SDRState`, `Lead`, `Message`, `Response` — only `build_pipeline()` is replaced by `run_pipeline()`. The scheduler calls `run_pipeline(customer_id)` directly with no changes needed.

---

## 2. SupervisorDecision Schema

Defined in `app/agents/supervisor.py`:

```python
class SupervisorDecision(BaseModel):
    next_action: Literal["scout", "write", "qualify", "escalate", "done"]
    reason: str          # logged every iteration for auditability
    instructions: str    # injected into the chosen node's user prompt
    retry_count: int = 0 # supervisor self-tracks retries
```

The supervisor receives a compact snapshot of `SDRState` as context:
- `iteration`, `stage`
- `leads_count`, `messages_count`, `responses_count`
- `errors` list (full)

`instructions` is the power lever: the supervisor can tell scout "focus on SaaS companies only" or tell writer "use informal tone, reference their recent Telegram post."

---

## 3. Supervisor Node

A single `gpt-5.4-nano` call per iteration — not an agent loop, just one inference:

```python
async def supervisor_node(state: SDRState, iteration: int) -> SupervisorDecision:
    # Build compact snapshot
    # Single gpt-5.4-nano call with structured output (SupervisorDecision)
    # Returns decision — no tool loop
```

**System prompt decision rules:**
- No leads after scout → retry scout with broader ICP (up to 2 retries), then escalate
- Leads found → go to write
- Messages written → go to qualify (once qualifier is implemented)
- 3+ critical errors → escalate
- `iteration >= 10` → executor forces `done` regardless of model output

Uses `ChatOpenAI(model="gpt-5.4-nano")` with `.with_structured_output(SupervisorDecision)` via `langchain-openai` — same client already used in `scout.py`.

---

## 4. Executor Loop

```python
MAX_ITERATIONS = 10
MAX_ERRORS = 5

NODE_MAP = {
    "scout":   scout_node,
    "write":   writer_node,
    "qualify": qualifier_node,
}

async def run_pipeline(customer_id: str) -> SDRState:
    state: SDRState = {
        "customer_id": customer_id,
        "leads": [], "messages": [], "responses": [], "errors": [],
        "stage": "scout",
    }

    for iteration in range(MAX_ITERATIONS):
        if len(state["errors"]) >= MAX_ERRORS:
            await notify_founder(state, "MAX_ERRORS exceeded")
            break

        decision = await supervisor_node(state, iteration)
        logger.info(
            "supervisor[%d]: %s — %s",
            iteration, decision.next_action, decision.reason
        )

        if decision.next_action == "done":
            break
        if decision.next_action == "escalate":
            await notify_founder(state, decision.reason)
            break

        node = NODE_MAP[decision.next_action]
        state = await node(state, decision.instructions)

    state["stage"] = "done"
    return state
```

Adding a new agent = one entry in `NODE_MAP`. Every supervisor decision is logged with iteration number, action, and reason.

---

## 5. Instruction Injection

Each node gets a minimal signature change:

```python
async def scout_node(state: SDRState, instructions: str = "") -> SDRState:
    extra = f"\nДополнительные инструкции от супервизора: {instructions}" if instructions else ""
    user_prompt = f"Найди 10 B2B лидов по следующему описанию: {icp_description}{extra}"
```

Instructions are appended to the `HumanMessage` user prompt, not the system prompt. The node's `SYSTEM_PROMPT` stays untouched. This keeps node behavior stable while allowing supervisor steering.

Same pattern applies to `writer_node` and `qualifier_node` — the signature change is trivial now, avoiding a breaking change when stubs are implemented.

---

## 6. Error Handling & Escalation

Three layers, each independent:

**Node-level (unchanged):** Each node catches its own exceptions and appends to `state["errors"]`. Already implemented in `scout.py`. Pipeline never crashes from a node failure.

**Supervisor-level:** Supervisor reads `state["errors"]` each iteration:
- 1–2 errors on scout → retry with broader instructions
- 3+ errors OR `PhoneNumberBannedError`/`AuthKeyError` in errors → `next_action = "escalate"`
- Writer/qualifier errors → skip that stage, move to `done`

**Executor-level (hard caps, cannot be overridden):**
- `iteration >= MAX_ITERATIONS (10)` → break
- `len(state["errors"]) >= MAX_ERRORS (5)` → force escalate

**Escalation:** `notify_founder(state, reason)` sends a Telegram alert to `FOUNDER_CHAT_ID` with the error list and supervisor's reason. Needs to be extracted as a standalone async function callable outside the bot context.

---

## 7. Files Changed

| File | Change |
|------|--------|
| `app/graph/pipeline.py` | Replace `build_pipeline()` with `run_pipeline()`. Keep all models. |
| `app/agents/supervisor.py` | New: `SupervisorDecision`, `supervisor_node()`, system prompt |
| `app/agents/scout.py` | Add `instructions: str = ""` parameter, inject into user prompt |
| `app/agents/writer.py` | Add `instructions: str = ""` parameter (stub, no logic change) |
| `app/agents/qualifier.py` | Add `instructions: str = ""` parameter (stub, no logic change) |
| `app/utils/notify.py` (new) | Extract `notify_founder()` as standalone async function |
| `app/scheduler/weekly.py` | Replace `build_pipeline()` call with `run_pipeline()` |

---

## 8. Out of Scope

- Parallel execution (`asyncio.gather` for multiple scout runs) — natural upgrade once writer/qualifier are real
- Persistent supervisor memory across pipeline runs
- Supervisor accessing MCP tools directly
