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
