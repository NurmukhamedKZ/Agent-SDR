"""
/scout command — runs Scout Agent from within the Telegram bot.

Flow:
  1. Load target channels from DB for this customer
  2. Send "loading" message with channel list + ETA
  3. Run scout_node (Telethon parses channels, extracts leads)
  4. Save found leads to DB (ON CONFLICT DO NOTHING dedup)
  5. Edit message with results: found leads + any errors

Leads are shown as a numbered list (capped at 30 in one message).
If Telegram's 4096-char limit is hit, results are split into chunks.
"""
import logging

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from app.agents.scout import scout_node
from app.config import get_config
from app.db.repository import get_customer_channels, insert_leads
from app.db.session import get_session_factory
from app.graph.pipeline import Lead, SDRState

logger = logging.getLogger(__name__)
router = Router(name="scout")

_MAX_LEADS_SHOWN = 30
_TELEGRAM_MSG_LIMIT = 4000  # leave 96-char buffer under 4096


@router.message(Command("scout"))
async def cmd_scout(message: Message) -> None:
    """Trigger Scout Agent manually and display results in chat."""
    config = get_config()

    # ── 1. Load configured channels ───────────────────────────────────────────
    async with get_session_factory()() as session:
        channels = await get_customer_channels(session, config.customer_id)

    if not channels:
        await message.answer(
            "⚠️ <b>Каналы не настроены.</b>\n\n"
            "Используй /channels чтобы выбрать Telegram-каналы для мониторинга.",
            parse_mode="HTML",
        )
        return

    # ── 2. Send "loading" message ─────────────────────────────────────────────
    ch_preview = "\n".join(f"  • {ch}" for ch in channels[:5])
    if len(channels) > 5:
        ch_preview += f"\n  <i>... и ещё {len(channels) - 5}</i>"

    eta_sec = len(channels) * 3  # 3 sec rate limit per channel + parse time
    status_msg = await message.answer(
        f"⏳ <b>Запускаю Scout Agent...</b>\n\n"
        f"<b>Каналов:</b> {len(channels)}\n{ch_preview}\n\n"
        f"<i>Rate limit: 3 сек/канал · ~{eta_sec}с+</i>",
        parse_mode="HTML",
    )

    # ── 3. Build initial SDRState and run scout ───────────────────────────────
    state: SDRState = {
        "customer_id": config.customer_id,
        "leads": [],
        "messages": [],
        "responses": [],
        "errors": [],
        "stage": "scout",
    }

    try:
        result = await scout_node(state, instructions="")
    except Exception as exc:
        logger.exception("scout_node raised unexpectedly")
        await status_msg.edit_text(
            f"❌ <b>Scout завершился с необработанной ошибкой:</b>\n<code>{exc}</code>",
            parse_mode="HTML",
        )
        return

    leads: list[Lead] = result.get("leads", [])
    errors: list[str] = result.get("errors", [])

    # ── 4. Save leads to DB ───────────────────────────────────────────────────
    saved_count = 0
    if leads:
        try:
            async with get_session_factory()() as session:
                saved_count = await insert_leads(
                    session,
                    config.customer_id,
                    [
                        {
                            "company_name": lead.company_name,
                            "telegram_handle": lead.telegram_handle,
                            "description": lead.description,
                            "source": lead.source,
                        }
                        for lead in leads
                    ],
                )
        except Exception as exc:
            logger.error("Failed to save leads to DB: %s", exc)
            errors.append(f"DB save error: {exc}")

    # ── 5. Format and send results ────────────────────────────────────────────
    if not leads and not errors:
        await status_msg.edit_text(
            "😕 <b>Лиды не найдены.</b>\n\n"
            "Возможные причины:\n"
            "• В выбранных каналах нет постов с @handle или упоминанием компании\n"
            "• Попробуй добавить другие каналы через /channels",
            parse_mode="HTML",
        )
        return

    # Build result chunks (Telegram limit: 4096 chars per message)
    header = (
        f"✅ <b>Scout завершён</b>\n"
        f"Найдено: <b>{len(leads)}</b> лидов · Новых в БД: <b>{saved_count}</b>\n"
    )
    if errors:
        header += f"Ошибок: <b>{len(errors)}</b>\n"
    header += "\n"

    lead_lines: list[str] = []
    for i, lead in enumerate(leads[:_MAX_LEADS_SHOWN], 1):
        desc = lead.description.replace("\n", " ")
        if len(desc) > 90:
            desc = desc[:90] + "..."
        lead_lines.append(
            f"<b>{i}. {_escape(lead.company_name)}</b> · {lead.telegram_handle}\n"
            f"<i>{_escape(desc)}</i>"
        )

    if len(leads) > _MAX_LEADS_SHOWN:
        lead_lines.append(f"\n<i>... и ещё {len(leads) - _MAX_LEADS_SHOWN} лидов</i>")

    error_block = ""
    if errors:
        shown_errors = errors[:5]
        error_block = "\n\n⚠️ <b>Ошибки:</b>\n" + "\n".join(
            f"• <code>{_escape(e[:120])}</code>" for e in shown_errors
        )
        if len(errors) > 5:
            error_block += f"\n<i>... и ещё {len(errors) - 5}</i>"

    # Split into ≤4000-char chunks to avoid Telegram limit
    chunks = _build_chunks(header, lead_lines, error_block)

    # Edit the status message with the first chunk, send the rest as new messages
    await status_msg.edit_text(chunks[0], parse_mode="HTML")
    for chunk in chunks[1:]:
        await message.answer(chunk, parse_mode="HTML")


# ── Helpers ───────────────────────────────────────────────────────────────────

def _escape(text: str) -> str:
    """Minimal HTML escaping for dynamic content in HTML parse mode."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _build_chunks(header: str, lead_lines: list[str], error_block: str) -> list[str]:
    """
    Pack lead_lines into ≤4000-char messages.
    First chunk starts with header; last chunk appends error_block.
    """
    chunks: list[str] = []
    current = header

    for line in lead_lines:
        candidate = current + "\n" + line
        if len(candidate) + len(error_block) > _TELEGRAM_MSG_LIMIT and current != header:
            chunks.append(current)
            current = line
        else:
            current = candidate

    current += error_block
    chunks.append(current)
    return chunks
