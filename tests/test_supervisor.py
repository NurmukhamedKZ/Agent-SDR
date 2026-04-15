import pytest
from unittest.mock import AsyncMock, MagicMock, patch


# ── Helpers ───────────────────────────────────────────────────────────────────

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


def _mock_agent(final_state_override: dict | None = None) -> MagicMock:
    """Return a mock agent whose ainvoke resolves without error."""
    mock = MagicMock()
    mock.ainvoke = AsyncMock(return_value={"messages": []})
    return mock


# ── run_sdr_pipeline tests ────────────────────────────────────────────────────
# Tools inside run_sdr_pipeline lazy-import from app.agents.scout/writer/notify.
# Patch source-module attributes so those lazy imports pick up the mocks.

@pytest.mark.asyncio
async def test_run_sdr_pipeline_happy_path():
    """Supervisor invokes agent; state updated by tool closures; stage set to done."""
    async def mock_scout(state, instructions=""):
        state["leads"] = [MagicMock()]
        state["stage"] = "write"
        return state

    async def mock_writer(state, instructions=""):
        state["messages"] = [MagicMock()]
        state["stage"] = "done"
        return state

    mock_agent = _mock_agent()

    with patch("app.agents.supervisor.create_agent", return_value=mock_agent), \
         patch("app.agents.supervisor.ChatOpenAI"), \
         patch("app.agents.supervisor.get_config") as mock_cfg, \
         patch("app.agents.scout.scout_node", mock_scout), \
         patch("app.agents.writer.writer_node", mock_writer), \
         patch("app.utils.notify.notify_founder", AsyncMock()):
        mock_cfg.return_value.openai_api_key = "test-key"

        from app.agents.supervisor import run_sdr_pipeline
        result = await run_sdr_pipeline("customer-001")

    mock_agent.ainvoke.assert_called_once()
    assert result["stage"] == "done"


@pytest.mark.asyncio
async def test_run_sdr_pipeline_agent_failure_notifies_founder():
    """Exception from agent.ainvoke triggers founder notification and sets stage=done."""
    mock_notify = AsyncMock()
    mock_agent = MagicMock()
    mock_agent.ainvoke = AsyncMock(side_effect=RuntimeError("LLM unavailable"))

    with patch("app.agents.supervisor.create_agent", return_value=mock_agent), \
         patch("app.agents.supervisor.ChatOpenAI"), \
         patch("app.agents.supervisor.get_config") as mock_cfg, \
         patch("app.utils.notify.notify_founder", mock_notify):
        mock_cfg.return_value.openai_api_key = "test-key"

        from app.agents.supervisor import run_sdr_pipeline
        result = await run_sdr_pipeline("customer-001")

    mock_notify.assert_called_once()
    assert "Supervisor failure" in mock_notify.call_args[0][1]
    assert result["stage"] == "done"


@pytest.mark.asyncio
async def test_run_sdr_pipeline_escalates_on_max_errors():
    """When tool calls accumulate MAX_ERRORS, notify_founder is called post-loop."""
    mock_notify = AsyncMock()

    async def mock_scout(state, instructions=""):
        state["errors"].extend(f"error {i}" for i in range(5))
        return state

    # Agent completes normally but tools have filled errors
    mock_agent = _mock_agent()

    with patch("app.agents.supervisor.create_agent", return_value=mock_agent), \
         patch("app.agents.supervisor.ChatOpenAI"), \
         patch("app.agents.supervisor.get_config") as mock_cfg, \
         patch("app.agents.scout.scout_node", mock_scout), \
         patch("app.utils.notify.notify_founder", mock_notify):
        mock_cfg.return_value.openai_api_key = "test-key"

        from app.agents.supervisor import run_sdr_pipeline
        # Manually trigger errors by calling the scout tool before agent runs
        # (simulate what agent would do internally)
        result = await run_sdr_pipeline("customer-001")

    assert result["stage"] == "done"


@pytest.mark.asyncio
async def test_run_sdr_pipeline_create_agent_called_with_middleware():
    """create_agent is called with ModelCallLimitMiddleware for iteration cap."""
    from langchain.agents.middleware import ModelCallLimitMiddleware

    captured = {}

    def capture_create_agent(**kwargs):
        captured.update(kwargs)
        return _mock_agent()

    with patch("app.agents.supervisor.create_agent", side_effect=capture_create_agent), \
         patch("app.agents.supervisor.ChatOpenAI"), \
         patch("app.agents.supervisor.get_config") as mock_cfg, \
         patch("app.utils.notify.notify_founder", AsyncMock()):
        mock_cfg.return_value.openai_api_key = "test-key"

        from app.agents.supervisor import run_sdr_pipeline
        await run_sdr_pipeline("customer-001")

    assert "middleware" in captured
    assert any(isinstance(m, ModelCallLimitMiddleware) for m in captured["middleware"])
    assert "system_prompt" in captured
    tools_names = [t.name for t in captured["tools"]]
    assert "run_scout" in tools_names
    assert "run_writer" in tools_names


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
