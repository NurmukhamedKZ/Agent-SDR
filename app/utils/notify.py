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
