# Supervisor Agent Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Replace the LangGraph `StateGraph` pipeline with an LLM-backed supervisor (`gpt-5.4-nano`) that owns the execution loop and dynamically orchestrates scout, writer, and qualifier agents.

**Architecture:** `run_pipeline(customer_id)` is a plain async loop. Each iteration calls `supervisor_node()` — a single `gpt-5.4-nano` structured-output call that returns a `SupervisorDecision`. The executor runs the chosen node, feeds updated state back, and loops until `done` or `escalate`. LangGraph `StateGraph` is removed entirely.

**Tech Stack:** `langchain-openai` (`ChatOpenAI` + `.with_structured_output`), `pydantic`, `aiogram` (Bot for escalation alerts), `pytest` + `pytest-asyncio`, `unittest.mock`

---

## File Map

| File | Action | Responsibility |
|------|--------|----------------|
| `app/utils/notify.py` | **Create** | `notify_founder(state, reason)` — sends Telegram alert to founder |
| `app/agents/supervisor.py` | **Implement** | `SupervisorDecision` schema + `supervisor_node()` + system prompt |
| `app/graph/pipeline.py` | **Modify** | Replace `build_pipeline()` with `run_pipeline()` |
| `app/agents/scout.py` | **Modify** | Add `instructions: str = ""` parameter |
| `app/agents/writer.py` | **Modify** | Add `instructions: str = ""` parameter |
| `app/agents/qualifier.py` | **Modify** | Add `instructions: str = ""` parameter |
| `app/bot/handlers/scout.py` | **Modify** | Update `scout_node(state)` call → `scout_node(state, "")` |
| `tests/__init__.py` | **Create** | Empty, marks tests as package |
| `tests/test_notify.py` | **Create** | Tests for `notify_founder` |
| `tests/test_supervisor.py` | **Create** | Tests for `SupervisorDecision`, `supervisor_node`, `run_pipeline` |

---

## Task 1: Create `app/utils/notify.py`

**Files:**
- Create: `app/utils/__init__.py`
- Create: `app/utils/notify.py`
- Create: `tests/__init__.py`
- Create: `tests/test_notify.py`

- [ ] **Step 1: Create test file**

```python
# tests/__init__.py
# (empty)
```

```python
# tests/test_notify.py
import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from app.graph.pipeline import SDRState


def _make_state(errors: list[str] | None = None) -> SDRState:
    return {
        "customer_id": "test-customer-123",
        "leads": [],
        "messages": [],
        "responses": [],
        "errors": errors or [],
        "stage": "scout",
    }


@pytest.mark.asyncio
async def test_notify_founder_sends_message():
    """notify_founder sends a Telegram message to FOUNDER_CHAT_ID."""
    state = _make_state(errors=["scout_node error: FloodWaitError: 30"])

    mock_bot = AsyncMock()
    mock_bot.send_message = AsyncMock()
    mock_bot.session = MagicMock()
    mock_bot.session.close = AsyncMock()

    with patch("app.utils.notify.Bot", return_value=mock_bot), \
         patch("app.utils.notify.get_config") as mock_cfg:
        mock_cfg.return_value.founder_chat_id = 123456
        mock_cfg.return_value.bot_token = "test-token"

        from app.utils.notify import notify_founder
        await notify_founder(state, "MAX_ERRORS exceeded")

    mock_bot.send_message.assert_awaited_once()
    call_kwargs = mock_bot.send_message.call_args
    assert call_kwargs.kwargs["chat_id"] == 123456
    assert "MAX_ERRORS exceeded" in call_kwargs.kwargs["text"]
    assert "FloodWaitError" in call_kwargs.kwargs["text"]


@pytest.mark.asyncio
async def test_notify_founder_no_op_when_unconfigured():
    """notify_founder silently returns if FOUNDER_CHAT_ID is 0."""
    state = _make_state()

    with patch("app.utils.notify.get_config") as mock_cfg:
        mock_cfg.return_value.founder_chat_id = 0
        mock_cfg.return_value.bot_token = ""

        from app.utils.notify import notify_founder
        # Should not raise
        await notify_founder(state, "some reason")
```

- [ ] **Step 2: Run test to verify it fails**

```bash
cd /Users/nurma/vscode_projects/Agent-Accountant
uv run pytest tests/test_notify.py -v
```

Expected: `ModuleNotFoundError: No module named 'app.utils.notify'`

- [ ] **Step 3: Create `app/utils/__init__.py`**

```python
# app/utils/__init__.py
# (empty)
```

- [ ] **Step 4: Implement `app/utils/notify.py`**

```python
"""
Founder escalation alert — standalone async function callable from any context.

Sends a Telegram message to FOUNDER_CHAT_ID via a short-lived Bot instance.
Silently no-ops if FOUNDER_CHAT_ID or TELEGRAM_BOT_TOKEN is not configured.
"""
import logging

from aiogram import Bot

from app.config import get_config
from app.graph.pipeline import SDRState

logger = logging.getLogger(__name__)


async def notify_founder(state: SDRState, reason: str) -> None:
    """Send a Telegram escalation alert to the founder."""
    config = get_config()

    if not config.founder_chat_id or not config.bot_token:
        logger.warning("notify_founder: FOUNDER_CHAT_ID or TELEGRAM_BOT_TOKEN not set, skipping")
        return

    errors = state["errors"]
    errors_text = "\n".join(f"• {e[:120]}" for e in errors[:5])
    if len(errors) > 5:
        errors_text += f"\n• ... and {len(errors) - 5} more"

    text = (
        f"⚠️ <b>Pipeline Alert</b>\n\n"
        f"<b>Customer:</b> <code>{state['customer_id'][:8]}...</code>\n"
        f"<b>Reason:</b> {reason}\n\n"
        f"<b>Errors ({len(errors)}):</b>\n{errors_text or '(none)'}"
    )

    bot = Bot(token=config.bot_token)
    try:
        await bot.send_message(chat_id=config.founder_chat_id, text=text, parse_mode="HTML")
        logger.info("notify_founder: alert sent to %d", config.founder_chat_id)
    except Exception as exc:
        logger.error("notify_founder: failed to send alert: %s", exc)
    finally:
        await bot.session.close()
```

- [ ] **Step 5: Run tests to verify they pass**

```bash
uv run pytest tests/test_notify.py -v
```

Expected: `2 passed`

- [ ] **Step 6: Commit**

```bash
git add app/utils/__init__.py app/utils/notify.py tests/__init__.py tests/test_notify.py
git commit -m "feat: add notify_founder utility for escalation alerts"
```

---

## Task 2: Implement `SupervisorDecision` Schema

**Files:**
- Implement: `app/agents/supervisor.py`
- Create: `tests/test_supervisor.py` (schema tests only)

- [ ] **Step 1: Write failing schema tests**

```python
# tests/test_supervisor.py
import pytest
from pydantic import ValidationError

from app.agents.supervisor import SupervisorDecision


def test_supervisor_decision_valid():
    d = SupervisorDecision(
        next_action="scout",
        reason="No leads found yet",
        instructions="Focus on SaaS companies in Almaty",
        retry_count=0,
    )
    assert d.next_action == "scout"
    assert d.retry_count == 0


def test_supervisor_decision_defaults():
    d = SupervisorDecision(
        next_action="done",
        reason="Pipeline complete",
        instructions="",
    )
    assert d.retry_count == 0


def test_supervisor_decision_invalid_action():
    with pytest.raises(ValidationError):
        SupervisorDecision(
            next_action="invalid_action",
            reason="test",
            instructions="",
        )


def test_supervisor_decision_all_actions():
    for action in ("scout", "write", "qualify", "escalate", "done"):
        d = SupervisorDecision(next_action=action, reason="r", instructions="i")
        assert d.next_action == action
```

- [ ] **Step 2: Run to verify failure**

```bash
uv run pytest tests/test_supervisor.py -v
```

Expected: `ImportError` or `ModuleNotFoundError` for `app.agents.supervisor`

- [ ] **Step 3: Implement `SupervisorDecision` in `app/agents/supervisor.py`**

```python
"""
Supervisor Agent — LLM-backed orchestrator that owns the SDR pipeline execution loop.

Uses gpt-5.4-nano with structured output to decide the next action each iteration.
Not an agent loop — one inference call per iteration.
"""
import json
import logging
from typing import Literal

from pydantic import BaseModel

logger = logging.getLogger(__name__)


class SupervisorDecision(BaseModel):
    next_action: Literal["scout", "write", "qualify", "escalate", "done"]
    reason: str          # logged every iteration for auditability
    instructions: str    # injected into the chosen node's user prompt
    retry_count: int = 0 # supervisor self-tracks retries across iterations
```

- [ ] **Step 4: Run tests to verify they pass**

```bash
uv run pytest tests/test_supervisor.py -v
```

Expected: `4 passed`

- [ ] **Step 5: Commit**

```bash
git add app/agents/supervisor.py tests/test_supervisor.py
git commit -m "feat: add SupervisorDecision schema"
```

---

## Task 3: Implement `supervisor_node()`

**Files:**
- Modify: `app/agents/supervisor.py`
- Modify: `tests/test_supervisor.py` (add supervisor_node tests)

- [ ] **Step 1: Add supervisor_node tests to `tests/test_supervisor.py`**

Append to the existing file:

```python
# Add these imports at the top of tests/test_supervisor.py
from unittest.mock import AsyncMock, MagicMock, patch

from app.graph.pipeline import SDRState


def _make_state(
    leads: int = 0,
    messages: int = 0,
    responses: int = 0,
    errors: list[str] | None = None,
    stage: str = "scout",
) -> SDRState:
    return {
        "customer_id": "customer-001",
        "leads": [MagicMock()] * leads,
        "messages": [MagicMock()] * messages,
        "responses": [MagicMock()] * responses,
        "errors": errors or [],
        "stage": stage,
    }


@pytest.mark.asyncio
async def test_supervisor_node_returns_decision():
    """supervisor_node calls the LLM and returns a SupervisorDecision."""
    state = _make_state()
    expected = SupervisorDecision(
        next_action="scout",
        reason="No leads yet",
        instructions="Search SaaS companies",
    )

    mock_model = MagicMock()
    mock_model.ainvoke = AsyncMock(return_value=expected)

    with patch("app.agents.supervisor.ChatOpenAI") as MockChat, \
         patch("app.agents.supervisor.get_config") as mock_cfg:
        mock_cfg.return_value.openai_api_key = "test-key"
        MockChat.return_value.with_structured_output.return_value = mock_model

        from app.agents.supervisor import supervisor_node
        decision = await supervisor_node(state, iteration=0)

    assert decision.next_action == "scout"
    assert decision.reason == "No leads yet"


@pytest.mark.asyncio
async def test_supervisor_node_passes_snapshot_to_llm():
    """supervisor_node includes leads_count and errors in the LLM prompt."""
    state = _make_state(leads=3, errors=["some error"])
    expected = SupervisorDecision(next_action="write", reason="leads found", instructions="")

    mock_model = MagicMock()
    mock_model.ainvoke = AsyncMock(return_value=expected)
    captured_messages = []

    async def capture(msgs):
        captured_messages.extend(msgs)
        return expected

    mock_model.ainvoke = capture

    with patch("app.agents.supervisor.ChatOpenAI") as MockChat, \
         patch("app.agents.supervisor.get_config") as mock_cfg:
        mock_cfg.return_value.openai_api_key = "test-key"
        MockChat.return_value.with_structured_output.return_value = mock_model

        from app.agents.supervisor import supervisor_node
        await supervisor_node(state, iteration=1)

    # The human message content should include state snapshot with leads_count=3
    human_content = captured_messages[-1].content
    snapshot = json.loads(human_content)
    assert snapshot["leads_count"] == 3
    assert snapshot["iteration"] == 1
    assert "some error" in snapshot["errors"]
```

- [ ] **Step 2: Run to verify new tests fail**

```bash
uv run pytest tests/test_supervisor.py::test_supervisor_node_returns_decision tests/test_supervisor.py::test_supervisor_node_passes_snapshot_to_llm -v
```

Expected: `ImportError` — `supervisor_node` not defined yet

- [ ] **Step 3: Add system prompt and `supervisor_node()` to `app/agents/supervisor.py`**

```python
# Add these imports at the top of app/agents/supervisor.py
import json
import logging
from typing import Literal

from langchain.schema import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel

from app.config import get_config
from app.graph.pipeline import SDRState

# (SupervisorDecision class stays as defined in Task 2)

SUPERVISOR_SYSTEM_PROMPT = """You are the orchestrator of an AI SDR (Sales Development Representative) pipeline.

Your job: read the current pipeline state and decide the single next action.

## Decision Rules

**scout:**
- leads_count == 0 AND iteration < 2 → retry scout (set retry_count = iteration + 1)
- leads_count == 0 AND iteration >= 2 → escalate

**write:**
- leads_count > 0 AND messages_count == 0 → go to write

**qualify:**
- messages_count > 0 AND responses_count == 0 → go to qualify

**done:**
- responses_count > 0 → done
- messages_count > 0 AND qualify is not yet implemented → done
- stage == "done" → done

**escalate immediately if:**
- Any error contains "PhoneNumberBannedError" or "AuthKeyError"
- len(errors) >= 3

## Instructions Field
Always provide specific, actionable instructions for the next agent.
Examples:
- scout: "Focus on IT companies with 10-50 employees in Almaty, broaden search to include consulting firms"
- write: "Use informal tone, reference the company's recent Telegram activity"
- qualify: "Mark as interested if they ask about pricing or request a demo"
- escalate: "Telegram account may be banned, manual intervention required"
"""


async def supervisor_node(state: SDRState, iteration: int) -> SupervisorDecision:
    """
    Single LLM call that reads SDRState and returns the next pipeline action.
    Not an agent loop — one inference per iteration.
    """
    config = get_config()

    snapshot = {
        "iteration": iteration,
        "stage": state["stage"],
        "leads_count": len(state["leads"]),
        "messages_count": len(state["messages"]),
        "responses_count": len(state["responses"]),
        "errors": state["errors"],
    }

    model = ChatOpenAI(
        model="gpt-5.4-nano",
        api_key=config.openai_api_key,
    ).with_structured_output(SupervisorDecision)

    messages = [
        SystemMessage(content=SUPERVISOR_SYSTEM_PROMPT),
        HumanMessage(content=json.dumps(snapshot, ensure_ascii=False, indent=2)),
    ]

    decision: SupervisorDecision = await model.ainvoke(messages)

    logger.info(
        "supervisor[iter=%d]: action=%s retry=%d reason=%s",
        iteration, decision.next_action, decision.retry_count, decision.reason,
    )
    return decision
```

- [ ] **Step 4: Run all supervisor tests**

```bash
uv run pytest tests/test_supervisor.py -v
```

Expected: `6 passed`

- [ ] **Step 5: Commit**

```bash
git add app/agents/supervisor.py tests/test_supervisor.py
git commit -m "feat: implement supervisor_node with gpt-5.4-nano structured output"
```

---

## Task 4: Update Node Signatures

**Files:**
- Modify: `app/agents/scout.py:84,99`
- Modify: `app/agents/writer.py`
- Modify: `app/agents/qualifier.py`

- [ ] **Step 1: Add instruction injection test for scout**

Append to `tests/test_supervisor.py`:

```python
@pytest.mark.asyncio
async def test_scout_node_accepts_instructions():
    """scout_node accepts an instructions parameter without breaking."""
    # Minimal test — just verifies signature accepts instructions kwarg
    # and that instructions appear in the agent invocation context.
    # Full scout integration test requires live MCP servers.
    from app.agents.scout import scout_node
    import inspect
    sig = inspect.signature(scout_node)
    assert "instructions" in sig.parameters
    assert sig.parameters["instructions"].default == ""
```

- [ ] **Step 2: Run to verify failure**

```bash
uv run pytest tests/test_supervisor.py::test_scout_node_accepts_instructions -v
```

Expected: `AssertionError` — parameter not present yet

- [ ] **Step 3: Update `app/agents/scout.py`**

Change line 84:
```python
# Before:
async def scout_node(state: SDRState) -> SDRState:

# After:
async def scout_node(state: SDRState, instructions: str = "") -> SDRState:
```

Change line 98-99 (user_prompt construction):
```python
# Before:
    user_prompt = (
        f"Найди 10 B2B лидов по следующему описанию целевой аудитории: {icp_description}"
    )

# After:
    extra = f"\nДополнительные инструкции от супервизора: {instructions}" if instructions else ""
    user_prompt = (
        f"Найди 10 B2B лидов по следующему описанию целевой аудитории: {icp_description}{extra}"
    )
```

- [ ] **Step 4: Update `app/agents/writer.py`**

```python
"""
Writer Agent — generates personalized outreach messages via Claude Sonnet.

v1 stub: marks stage as done and passes state through.
Full implementation planned for Week 5-6.
"""
from app.graph.pipeline import SDRState


async def writer_node(state: SDRState, instructions: str = "") -> SDRState:
    state["stage"] = "done"
    return state
```

- [ ] **Step 5: Update `app/agents/qualifier.py`**

```python
"""
Qualifier Agent — classifies incoming replies as interested/not_interested/question.

Stub: planned for Week 7+.
"""
from app.graph.pipeline import SDRState


async def qualifier_node(state: SDRState, instructions: str = "") -> SDRState:
    state["stage"] = "done"
    return state
```

- [ ] **Step 6: Run signature test**

```bash
uv run pytest tests/test_supervisor.py::test_scout_node_accepts_instructions -v
```

Expected: `1 passed`

- [ ] **Step 7: Commit**

```bash
git add app/agents/scout.py app/agents/writer.py app/agents/qualifier.py
git commit -m "feat: add instructions parameter to all pipeline nodes"
```

---

## Task 5: Replace `build_pipeline()` with `run_pipeline()`

**Files:**
- Modify: `app/graph/pipeline.py`
- Modify: `tests/test_supervisor.py` (add run_pipeline tests)

- [ ] **Step 1: Add `run_pipeline` tests**

Append to `tests/test_supervisor.py`:

```python
@pytest.mark.asyncio
async def test_run_pipeline_happy_path():
    """run_pipeline: scout → write → done in 3 supervisor iterations."""
    from app.graph.pipeline import run_pipeline

    decisions = [
        SupervisorDecision(next_action="scout", reason="start", instructions="find leads"),
        SupervisorDecision(next_action="write", reason="leads found", instructions="write messages"),
        SupervisorDecision(next_action="done", reason="complete", instructions=""),
    ]
    decision_iter = iter(decisions)

    async def mock_supervisor(state, iteration):
        return next(decision_iter)

    async def mock_scout(state, instructions=""):
        state["leads"] = [MagicMock()]
        state["stage"] = "write"
        return state

    async def mock_writer(state, instructions=""):
        state["messages"] = [MagicMock()]
        state["stage"] = "done"
        return state

    async def mock_qualifier(state, instructions=""):
        return state

    with patch("app.graph.pipeline.supervisor_node", mock_supervisor), \
         patch("app.graph.pipeline.scout_node", mock_scout), \
         patch("app.graph.pipeline.writer_node", mock_writer), \
         patch("app.graph.pipeline.qualifier_node", mock_qualifier):
        result = await run_pipeline("customer-001")

    assert result["stage"] == "done"
    assert len(result["leads"]) == 1
    assert len(result["messages"]) == 1


@pytest.mark.asyncio
async def test_run_pipeline_escalates_on_max_errors():
    """run_pipeline escalates immediately when errors >= MAX_ERRORS."""
    from app.graph.pipeline import run_pipeline

    async def mock_supervisor(state, iteration):
        return SupervisorDecision(next_action="scout", reason="retry", instructions="")

    async def mock_scout(state, instructions=""):
        for i in range(5):
            state["errors"].append(f"error {i}")
        return state

    async def mock_notify(state, reason):
        mock_notify.called_with = reason

    mock_notify.called_with = None

    with patch("app.graph.pipeline.supervisor_node", mock_supervisor), \
         patch("app.graph.pipeline.scout_node", mock_scout), \
         patch("app.graph.pipeline.writer_node", AsyncMock()), \
         patch("app.graph.pipeline.qualifier_node", AsyncMock()), \
         patch("app.graph.pipeline.notify_founder", mock_notify):
        result = await run_pipeline("customer-001")

    assert mock_notify.called_with == "MAX_ERRORS exceeded"
    assert result["stage"] == "done"


@pytest.mark.asyncio
async def test_run_pipeline_respects_iteration_cap():
    """run_pipeline stops after MAX_ITERATIONS even if supervisor never returns done."""
    from app.graph.pipeline import run_pipeline, MAX_ITERATIONS

    call_count = 0

    async def mock_supervisor(state, iteration):
        nonlocal call_count
        call_count += 1
        return SupervisorDecision(next_action="scout", reason="keep going", instructions="")

    async def mock_scout(state, instructions=""):
        return state

    with patch("app.graph.pipeline.supervisor_node", mock_supervisor), \
         patch("app.graph.pipeline.scout_node", mock_scout), \
         patch("app.graph.pipeline.writer_node", AsyncMock()), \
         patch("app.graph.pipeline.qualifier_node", AsyncMock()), \
         patch("app.graph.pipeline.notify_founder", AsyncMock()):
        result = await run_pipeline("customer-001")

    assert call_count == MAX_ITERATIONS
    assert result["stage"] == "done"
```

- [ ] **Step 2: Run to verify failure**

```bash
uv run pytest tests/test_supervisor.py::test_run_pipeline_happy_path tests/test_supervisor.py::test_run_pipeline_escalates_on_max_errors tests/test_supervisor.py::test_run_pipeline_respects_iteration_cap -v
```

Expected: `ImportError` — `run_pipeline` not defined

- [ ] **Step 3: Replace `build_pipeline()` with `run_pipeline()` in `app/graph/pipeline.py`**

Replace lines 84–104 (the `build_pipeline` function) with:

```python
import logging

logger = logging.getLogger(__name__)

MAX_ITERATIONS = 10
MAX_ERRORS = 5


async def run_pipeline(customer_id: str) -> "SDRState":
    """
    Execute the SDR pipeline for a single customer.

    A supervisor (gpt-5.4-nano) decides the next action each iteration.
    Hard caps: MAX_ITERATIONS=10, MAX_ERRORS=5.
    """
    # Deferred imports to avoid circular imports
    from app.agents.supervisor import supervisor_node
    from app.agents.scout import scout_node
    from app.agents.writer import writer_node
    from app.agents.qualifier import qualifier_node
    from app.utils.notify import notify_founder

    NODE_MAP = {
        "scout":   scout_node,
        "write":   writer_node,
        "qualify": qualifier_node,
    }

    state: SDRState = {
        "customer_id": customer_id,
        "leads": [],
        "messages": [],
        "responses": [],
        "errors": [],
        "stage": "scout",
    }

    for iteration in range(MAX_ITERATIONS):
        if len(state["errors"]) >= MAX_ERRORS:
            logger.warning("run_pipeline: MAX_ERRORS reached, escalating")
            await notify_founder(state, "MAX_ERRORS exceeded")
            break

        decision = await supervisor_node(state, iteration)
        logger.info(
            "run_pipeline[%d]: action=%s reason=%s",
            iteration, decision.next_action, decision.reason,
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

Also **remove** the old `build_pipeline` function (lines 84–104):
```python
# DELETE this entire function:
def build_pipeline():
    """..."""
    from langgraph.graph import StateGraph, END
    from app.agents.scout import scout_node
    from app.agents.writer import writer_node

    graph = StateGraph(SDRState)
    graph.add_node("scout", scout_node)
    graph.add_node("writer", writer_node)
    graph.set_entry_point("scout")
    graph.add_edge("scout", "writer")
    graph.add_edge("writer", END)
    return graph.compile()
```

- [ ] **Step 4: Run all tests**

```bash
uv run pytest tests/ -v
```

Expected: all tests pass

- [ ] **Step 5: Commit**

```bash
git add app/graph/pipeline.py tests/test_supervisor.py
git commit -m "feat: replace build_pipeline with run_pipeline supervisor loop"
```

---

## Task 6: Update Scheduler

**Files:**
- Modify: `app/scheduler/weekly.py`

- [ ] **Step 1: Implement `app/scheduler/weekly.py`**

```python
"""
Weekly SDR pipeline scheduler.

Registers one APScheduler job per active customer on startup.
Each job calls run_pipeline(customer_id) on a weekly interval.
"""
import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.graph.pipeline import run_pipeline

logger = logging.getLogger(__name__)

_scheduler: AsyncIOScheduler | None = None


async def start_scheduler(customer_ids: list[str]) -> None:
    """Register weekly pipeline jobs for each customer and start the scheduler."""
    global _scheduler
    _scheduler = AsyncIOScheduler()

    for customer_id in customer_ids:
        _scheduler.add_job(
            run_pipeline,
            trigger="interval",
            weeks=1,
            args=[customer_id],
            id=f"sdr_pipeline_{customer_id}",
            replace_existing=True,
            misfire_grace_time=3600,
        )
        logger.info("Scheduled weekly pipeline for customer %s", customer_id[:8])

    _scheduler.start()
    logger.info("Scheduler started with %d job(s)", len(customer_ids))


async def stop_scheduler() -> None:
    """Gracefully shut down the scheduler."""
    global _scheduler
    if _scheduler and _scheduler.running:
        _scheduler.shutdown(wait=False)
        logger.info("Scheduler stopped")
```

- [ ] **Step 2: Verify no import errors**

```bash
uv run python -c "from app.scheduler.weekly import start_scheduler; print('OK')"
```

Expected: `OK`

- [ ] **Step 3: Commit**

```bash
git add app/scheduler/weekly.py
git commit -m "feat: implement weekly scheduler using run_pipeline"
```

---

## Task 7: Update Bot Handler

**Files:**
- Modify: `app/bot/handlers/scout.py:74`

- [ ] **Step 1: Update `scout_node` call in bot handler**

In `app/bot/handlers/scout.py`, line 74, change:

```python
# Before:
        result = await scout_node(state)

# After:
        result = await scout_node(state, instructions="")
```

- [ ] **Step 2: Verify no import errors and run all tests**

```bash
uv run python -c "from app.bot.handlers.scout import router; print('OK')"
uv run pytest tests/ -v
```

Expected: `OK` and all tests pass

- [ ] **Step 3: Commit**

```bash
git add app/bot/handlers/scout.py
git commit -m "fix: update bot scout handler for new node signature"
```

---

## Task 8: Smoke Test End-to-End Import

- [ ] **Step 1: Verify full import chain is clean**

```bash
uv run python -c "
from app.graph.pipeline import run_pipeline, SDRState, Lead, Message, Response
from app.agents.supervisor import supervisor_node, SupervisorDecision
from app.utils.notify import notify_founder
from app.scheduler.weekly import start_scheduler
print('All imports OK')
"
```

Expected: `All imports OK`

- [ ] **Step 2: Run full test suite**

```bash
uv run pytest tests/ -v --tb=short
```

Expected: all tests pass

- [ ] **Step 3: Final commit**

```bash
git add -A
git commit -m "chore: supervisor agent implementation complete"
```
