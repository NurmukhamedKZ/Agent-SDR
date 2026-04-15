import json
import pytest
from pydantic import ValidationError
from unittest.mock import AsyncMock, MagicMock, patch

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


def _make_state(
    leads: int = 0,
    messages: int = 0,
    responses: int = 0,
    errors: list[str] | None = None,
    stage: str = "scout",
):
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
        decision = await supervisor_node(state, iteration=0, previous_retry_count=0)

    assert decision.next_action == "scout"
    assert decision.reason == "No leads yet"


@pytest.mark.asyncio
async def test_supervisor_node_passes_snapshot_to_llm():
    """supervisor_node includes leads_count and errors in the LLM prompt."""
    state = _make_state(leads=3, errors=["some error"])
    expected = SupervisorDecision(next_action="write", reason="leads found", instructions="")

    captured_messages = []

    async def capture(msgs):
        captured_messages.extend(msgs)
        return expected

    mock_model = MagicMock()
    mock_model.ainvoke = capture

    with patch("app.agents.supervisor.ChatOpenAI") as MockChat, \
         patch("app.agents.supervisor.get_config") as mock_cfg:
        mock_cfg.return_value.openai_api_key = "test-key"
        MockChat.return_value.with_structured_output.return_value = mock_model

        from app.agents.supervisor import supervisor_node
        await supervisor_node(state, iteration=1)

    human_content = captured_messages[-1].content
    snapshot = json.loads(human_content)
    assert snapshot["leads_count"] == 3
    assert snapshot["iteration"] == 1
    assert snapshot["previous_retry_count"] == 0
    assert "some error" in snapshot["errors"]


@pytest.mark.asyncio
async def test_scout_node_accepts_instructions():
    """scout_node accepts an instructions parameter without breaking."""
    from app.agents.scout import scout_node
    import inspect
    sig = inspect.signature(scout_node)
    assert "instructions" in sig.parameters
    assert sig.parameters["instructions"].default == ""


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

    async def mock_supervisor(state, iteration, previous_retry_count=0):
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

    async def mock_supervisor(state, iteration, previous_retry_count=0):
        return SupervisorDecision(next_action="scout", reason="retry", instructions="")

    async def mock_scout(state, instructions=""):
        for i in range(5):
            state["errors"].append(f"error {i}")
        return state

    async def mock_notify(customer_id, reason, errors):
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

    async def mock_supervisor(state, iteration, previous_retry_count=0):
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


@pytest.mark.asyncio
async def test_run_pipeline_supervisor_escalate():
    """run_pipeline calls notify_founder when supervisor returns escalate."""
    from app.graph.pipeline import run_pipeline

    async def mock_supervisor(state, iteration, previous_retry_count=0):
        return SupervisorDecision(
            next_action="escalate",
            reason="AuthKeyError detected",
            instructions="",
        )

    async def mock_notify(customer_id, reason, errors):
        mock_notify.reason = reason

    mock_notify.reason = None

    with patch("app.graph.pipeline.supervisor_node", mock_supervisor), \
         patch("app.graph.pipeline.scout_node", AsyncMock()), \
         patch("app.graph.pipeline.writer_node", AsyncMock()), \
         patch("app.graph.pipeline.qualifier_node", AsyncMock()), \
         patch("app.graph.pipeline.notify_founder", mock_notify):
        result = await run_pipeline("customer-001")

    assert mock_notify.reason == "AuthKeyError detected"
    assert result["stage"] == "done"


@pytest.mark.asyncio
async def test_run_pipeline_iteration_cap_notifies_founder():
    """run_pipeline calls notify_founder when MAX_ITERATIONS exhausted."""
    from app.graph.pipeline import run_pipeline

    async def mock_supervisor(state, iteration, previous_retry_count=0):
        return SupervisorDecision(next_action="scout", reason="keep going", instructions="")

    async def mock_scout(state, instructions=""):
        return state

    async def mock_notify(customer_id, reason, errors):
        mock_notify.calls.append(reason)

    mock_notify.calls = []

    with patch("app.graph.pipeline.supervisor_node", mock_supervisor), \
         patch("app.graph.pipeline.scout_node", mock_scout), \
         patch("app.graph.pipeline.writer_node", AsyncMock()), \
         patch("app.graph.pipeline.qualifier_node", AsyncMock()), \
         patch("app.graph.pipeline.notify_founder", mock_notify):
        result = await run_pipeline("customer-001")

    assert len(mock_notify.calls) == 1
    assert "MAX_ITERATIONS" in mock_notify.calls[0] or "iterations" in mock_notify.calls[0].lower()
    assert result["stage"] == "done"


@pytest.mark.asyncio
async def test_run_pipeline_propagates_retry_count():
    """run_pipeline passes previous decision's retry_count to next supervisor call."""
    from app.graph.pipeline import run_pipeline

    received_retry_counts = []

    decisions = [
        SupervisorDecision(next_action="scout", reason="try 1", instructions="", retry_count=1),
        SupervisorDecision(next_action="done", reason="done", instructions=""),
    ]
    decision_iter = iter(decisions)

    async def mock_supervisor(state, iteration, previous_retry_count=0):
        received_retry_counts.append(previous_retry_count)
        return next(decision_iter)

    async def mock_scout(state, instructions=""):
        return state

    with patch("app.graph.pipeline.supervisor_node", mock_supervisor), \
         patch("app.graph.pipeline.scout_node", mock_scout), \
         patch("app.graph.pipeline.writer_node", AsyncMock()), \
         patch("app.graph.pipeline.qualifier_node", AsyncMock()), \
         patch("app.graph.pipeline.notify_founder", AsyncMock()):
        await run_pipeline("customer-001")

    # First call: previous_retry_count=0 (initial)
    assert received_retry_counts[0] == 0
    # Second call: previous_retry_count=1 (from first decision's retry_count)
    assert received_retry_counts[1] == 1
