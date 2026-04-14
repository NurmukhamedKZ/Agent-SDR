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
