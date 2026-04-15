"""
Free-text message handler — runs the full SDR pipeline with live status updates.

The user sends any non-command text (e.g. "Find IT companies in Almaty").
run_sdr_pipeline() is called with a status_callback that forwards progress
messages to the Telegram chat as the supervisor calls its scout/writer tools.

Usage: send any non-command text to the bot.
"""
import logging
import uuid

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.types import Message

from app.agents.supervisor import run_sdr_pipeline
from app.config import get_config

logger = logging.getLogger(__name__)
router = Router(name="run")

# ── Thread ID management ──────────────────────────────────────────────────────

_current_thread_id: str = uuid.uuid4().hex


def get_thread_id() -> str:
    return _current_thread_id


def reset_thread_id() -> str:
    global _current_thread_id
    _current_thread_id = uuid.uuid4().hex
    return _current_thread_id


_MAX_MSG = 3800  # safe Telegram limit (4096 - buffer)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _esc(text: str) -> str:
    """Minimal HTML escaping for safe insertion into parse_mode=HTML messages."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _truncate(text: str, n: int = 400) -> str:
    s = str(text)
    return s[:n] + "…" if len(s) > n else s


async def _send(message: Message, text: str) -> None:
    """Send a message, splitting into chunks if it exceeds Telegram's limit."""
    for i in range(0, max(1, len(text)), _MAX_MSG):
        chunk = text[i : i + _MAX_MSG]
        try:
            await message.answer(chunk, parse_mode="HTML")
        except Exception as exc:
            logger.warning("Failed to send chunk to Telegram: %s", exc)


# ── Handlers ──────────────────────────────────────────────────────────────────

@router.message(Command("new_chat"))
async def cmd_new_chat(message: Message) -> None:
    """Generate a new thread_id, starting a fresh conversation context."""
    new_id = reset_thread_id()
    await message.answer(
        f"🔄 <b>New chat started</b>\n"
        f"Thread: <code>{new_id}</code>\n\n"
        "Supervisor and Scout agents will use fresh conversation memory.\n"
        "Send any text to begin the pipeline.",
        parse_mode="HTML",
    )


@router.message(F.text & ~F.text.startswith("/"))
async def handle_run_message(message: Message) -> None:
    """Receive any plain text and run the full SDR pipeline with live updates."""
    config = get_config()
    user_instruction = (message.text or "").strip()

    async def report(text: str) -> None:
        await _send(message, text)

    await report(
        f"▶️ <b>Pipeline started</b>\n"
        f"Instruction: <i>{_esc(_truncate(user_instruction, 200))}</i>"
    )

    state = await run_sdr_pipeline(
        customer_id=config.customer_id,
        user_instruction=user_instruction,
        status_callback=report,
        thread_id=get_thread_id(),
    )

    # ── Final summary ─────────────────────────────────────────────────────────
    leads = state.get("leads", [])
    messages_sent = state.get("messages", [])
    errors = state.get("errors", [])

    summary_lines = [
        "📊 <b>Pipeline summary</b>",
        f"Leads found:    <b>{len(leads)}</b>",
        f"Messages sent:  <b>{len(messages_sent)}</b>",
        f"Errors:         <b>{len(errors)}</b>",
    ]

    if leads:
        summary_lines.append("")
        for i, lead in enumerate(leads[:20], 1):
            summary_lines.append(
                f"<b>{i}. {_esc(lead.company_name)}</b> · {_esc(lead.telegram_handle)}\n"
                f"<i>{_esc(_truncate(lead.description, 120))}</i>"
            )
        if len(leads) > 20:
            summary_lines.append(f"<i>… and {len(leads) - 20} more</i>")

    if errors:
        summary_lines.append("\n⚠️ <b>Errors:</b>")
        for e in errors[:5]:
            summary_lines.append(f"• <code>{_esc(_truncate(e, 150))}</code>")
        if len(errors) > 5:
            summary_lines.append(f"<i>… and {len(errors) - 5} more</i>")

    await report("\n".join(summary_lines))
