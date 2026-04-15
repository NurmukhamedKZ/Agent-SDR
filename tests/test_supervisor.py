import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from langchain_core.messages import AIMessage


# ── Helpers ───────────────────────────────────────────────────────────────────

def _ai_with_tool(name: str, args: dict, call_id: str = "call_1") -> AIMessage:
    """AIMessage that triggers a single tool call."""
    return AIMessage(
        content="",
        tool_calls=[{"name": name, "args": args, "id": call_id, "type": "tool_call"}],
    )


def _ai_done(text: str = "Pipeline complete") -> AIMessage:
    """AIMessage with no tool calls — signals the supervisor to stop."""
    return AIMessage(content=text, tool_calls=[])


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


def _make_mock_llm(*responses: AIMessage) -> MagicMock:
    """Return a mock LLM that yields responses in order."""
    it = iter(responses)
    mock = MagicMock()
    mock.ainvoke = AsyncMock(side_effect=lambda msgs: next(it))
    return mock


# ── run_sdr_pipeline tests ────────────────────────────────────────────────────
# The tools inside run_sdr_pipeline use lazy imports from app.agents.scout/writer/notify.
# Patch those source-module attributes so the lazy imports pick up the mocks.

@pytest.mark.asyncio
async def test_run_sdr_pipeline_happy_path():
    """Supervisor calls scout → writer → done; state has leads and messages."""
    async def mock_scout(state, instructions=""):
        state["leads"] = [MagicMock()]
        state["stage"] = "write"
        return state

    async def mock_writer(state, instructions=""):
        state["messages"] = [MagicMock()]
        state["stage"] = "done"
        return state

    mock_llm = _make_mock_llm(
        _ai_with_tool("run_scout", {"instructions": "find leads"}, "c1"),
        _ai_with_tool("run_writer", {"instructions": "write messages"}, "c2"),
        _ai_done(),
    )

    with patch("app.agents.supervisor.ChatOpenAI") as MockChat, \
         patch("app.agents.supervisor.get_config") as mock_cfg, \
         patch("app.agents.scout.scout_node", mock_scout), \
         patch("app.agents.writer.writer_node", mock_writer), \
         patch("app.utils.notify.notify_founder", AsyncMock()):
        mock_cfg.return_value.openai_api_key = "test-key"
        MockChat.return_value.bind_tools.return_value = mock_llm

        from app.agents.supervisor import run_sdr_pipeline
        result = await run_sdr_pipeline("customer-001")

    assert result["stage"] == "done"
    assert len(result["leads"]) == 1
    assert len(result["messages"]) == 1


@pytest.mark.asyncio
async def test_run_sdr_pipeline_stops_when_no_tool_calls():
    """Supervisor stops immediately when LLM returns no tool calls."""
    mock_llm = _make_mock_llm(_ai_done("nothing to do"))

    with patch("app.agents.supervisor.ChatOpenAI") as MockChat, \
         patch("app.agents.supervisor.get_config") as mock_cfg, \
         patch("app.utils.notify.notify_founder", AsyncMock()):
        mock_cfg.return_value.openai_api_key = "test-key"
        MockChat.return_value.bind_tools.return_value = mock_llm

        from app.agents.supervisor import run_sdr_pipeline
        result = await run_sdr_pipeline("customer-001")

    assert result["stage"] == "done"
    assert mock_llm.ainvoke.call_count == 1


@pytest.mark.asyncio
async def test_run_sdr_pipeline_escalates_on_max_errors():
    """Supervisor escalates and stops when errors >= MAX_ERRORS."""
    mock_notify = AsyncMock()

    async def mock_scout(state, instructions=""):
        state["errors"].extend(f"error {i}" for i in range(5))
        return state

    mock_llm = _make_mock_llm(
        _ai_with_tool("run_scout", {"instructions": "find leads"}, "c1"),
        _ai_done(),
    )

    with patch("app.agents.supervisor.ChatOpenAI") as MockChat, \
         patch("app.agents.supervisor.get_config") as mock_cfg, \
         patch("app.agents.scout.scout_node", mock_scout), \
         patch("app.utils.notify.notify_founder", mock_notify):
        mock_cfg.return_value.openai_api_key = "test-key"
        MockChat.return_value.bind_tools.return_value = mock_llm

        from app.agents.supervisor import run_sdr_pipeline
        result = await run_sdr_pipeline("customer-001")

    mock_notify.assert_called_once()
    assert "MAX_ERRORS" in mock_notify.call_args[0][1]
    assert result["stage"] == "done"


@pytest.mark.asyncio
async def test_run_sdr_pipeline_llm_failure_notifies_founder():
    """LLM exception triggers founder notification and stops the pipeline."""
    mock_notify = AsyncMock()

    mock_llm = MagicMock()
    mock_llm.ainvoke = AsyncMock(side_effect=RuntimeError("LLM unavailable"))

    with patch("app.agents.supervisor.ChatOpenAI") as MockChat, \
         patch("app.agents.supervisor.get_config") as mock_cfg, \
         patch("app.utils.notify.notify_founder", mock_notify):
        mock_cfg.return_value.openai_api_key = "test-key"
        MockChat.return_value.bind_tools.return_value = mock_llm

        from app.agents.supervisor import run_sdr_pipeline
        result = await run_sdr_pipeline("customer-001")

    mock_notify.assert_called_once()
    assert "Supervisor LLM failure" in mock_notify.call_args[0][1]
    assert result["stage"] == "done"


@pytest.mark.asyncio
async def test_run_sdr_pipeline_iteration_cap_notifies_founder():
    """Pipeline notifies founder when MAX_ITERATIONS exhausted."""
    from app.graph.pipeline import MAX_ITERATIONS

    mock_notify = AsyncMock()

    async def mock_scout(state, instructions=""):
        return state

    # LLM always requests run_scout — never stops on its own
    mock_llm = MagicMock()
    mock_llm.ainvoke = AsyncMock(
        return_value=_ai_with_tool("run_scout", {"instructions": "keep trying"}, "c1")
    )

    with patch("app.agents.supervisor.ChatOpenAI") as MockChat, \
         patch("app.agents.supervisor.get_config") as mock_cfg, \
         patch("app.agents.scout.scout_node", mock_scout), \
         patch("app.utils.notify.notify_founder", mock_notify):
        mock_cfg.return_value.openai_api_key = "test-key"
        MockChat.return_value.bind_tools.return_value = mock_llm

        from app.agents.supervisor import run_sdr_pipeline
        result = await run_sdr_pipeline("customer-001")

    mock_notify.assert_called_once()
    reason = mock_notify.call_args[0][1]
    assert str(MAX_ITERATIONS) in reason or "iterations" in reason.lower()
    assert result["stage"] == "done"


# ── run_pipeline thin-wrapper test ────────────────────────────────────────────

@pytest.mark.asyncio
async def test_run_pipeline_delegates_to_supervisor():
    """run_pipeline is a thin wrapper — it calls run_sdr_pipeline and returns its result."""
    from app.graph.pipeline import run_pipeline

    expected_state = _make_state(leads=2, messages=2, stage="done")

    with patch("app.agents.supervisor.run_sdr_pipeline", AsyncMock(return_value=expected_state)):
        result = await run_pipeline("customer-001")

    assert result is expected_state


# ── scout_node signature test (unchanged) ─────────────────────────────────────

@pytest.mark.asyncio
async def test_scout_node_accepts_instructions():
    """scout_node accepts an instructions parameter without breaking."""
    from app.agents.scout import scout_node
    import inspect
    sig = inspect.signature(scout_node)
    assert "instructions" in sig.parameters
    assert sig.parameters["instructions"].default == ""
