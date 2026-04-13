"""
Channel picker flow.

/channels
  → Telethon fetches all joined channels/groups from the personal account
  → Paginated inline keyboard with ✅/⬜ toggles
  → User can search by typing after pressing "🔍 Поиск"
  → "💾 Сохранить" writes selected channels to local/channels.json

FSM data stored in state.data:
  channels   list[dict]  — full channel list [{username, title, selected}]
  page       int         — current page
  search     str         — active search filter (empty = all)
  msg_id     int         — ID of the picker message (for editing)
"""
import json
import logging
from pathlib import Path

from aiogram import F, Router
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.types import CallbackQuery, Message
from telethon import TelegramClient
from telethon.sessions import StringSession
from telethon.tl.types import Channel, Chat

from app.bot.keyboards.channel_picker import channel_list_keyboard
from app.bot.states import ChannelPicker
from app.config import get_config

logger = logging.getLogger(__name__)
router = Router(name="channels")

_CONFIG_FILE = Path("local/channels.json")


# ── /channels entry point ─────────────────────────────────────────────────────

@router.message(Command("channels"))
async def cmd_channels(message: Message, state: FSMContext) -> None:
    """Fetch the user's joined channels via Telethon and open the picker."""
    wait_msg = await message.answer("⏳ Загружаю список каналов...")

    try:
        channels = await _fetch_joined_channels()
    except Exception as exc:
        logger.error("Failed to fetch channels: %s", exc)
        await wait_msg.edit_text(
            f"❌ Не удалось загрузить каналы: {exc}\n\n"
            "Проверь TELEGRAM_SESSION и перезапусти."
        )
        return

    if not channels:
        await wait_msg.edit_text(
            "😕 Аккаунт не состоит ни в одном публичном канале.\n"
            "Вступи в каналы через Telegram и попробуй снова."
        )
        return

    # Pre-select channels that are already in config
    saved = _load_saved_channels()
    for ch in channels:
        ch["selected"] = ch["username"] in saved

    markup, page, total = channel_list_keyboard(channels, page=0)

    picker_msg = await wait_msg.edit_text(
        _picker_header(channels, page, total),
        reply_markup=markup,
        parse_mode="HTML",
    )

    await state.set_state(ChannelPicker.browsing)
    await state.update_data(
        channels=channels,
        page=page,
        search="",
        msg_id=picker_msg.message_id,
    )


# ── Toggle channel ─────────────────────────────────────────────────────────────

@router.callback_query(ChannelPicker.browsing, F.data.startswith("cht:"))
async def cb_toggle(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    channels: list[dict] = data["channels"]
    idx = int(callback.data.split(":")[1])

    if 0 <= idx < len(channels):
        channels[idx]["selected"] = not channels[idx]["selected"]

    markup, page, total = channel_list_keyboard(channels, data["page"], data["search"])
    await callback.message.edit_text(
        _picker_header(channels, page, total),
        reply_markup=markup,
        parse_mode="HTML",
    )
    await state.update_data(channels=channels)
    await callback.answer()


# ── Pagination ────────────────────────────────────────────────────────────────

@router.callback_query(ChannelPicker.browsing, F.data.startswith("chp:"))
async def cb_page(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    page = int(callback.data.split(":")[1])

    markup, clamped_page, total = channel_list_keyboard(
        data["channels"], page, data["search"]
    )
    await callback.message.edit_text(
        _picker_header(data["channels"], clamped_page, total),
        reply_markup=markup,
        parse_mode="HTML",
    )
    await state.update_data(page=clamped_page)
    await callback.answer()


# ── Search ────────────────────────────────────────────────────────────────────

@router.callback_query(ChannelPicker.browsing, F.data == "ch_search")
async def cb_search_prompt(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.message.answer(
        "🔍 Введи название или @username канала для фильтрации.\n"
        "Отправь пустое сообщение чтобы сбросить фильтр."
    )
    await state.set_state(ChannelPicker.searching)
    await callback.answer()


@router.message(ChannelPicker.searching)
async def handle_search_input(message: Message, state: FSMContext) -> None:
    search_query = message.text.strip() if message.text else ""
    data = await state.get_data()
    channels: list[dict] = data["channels"]

    markup, page, total = channel_list_keyboard(channels, page=0, search=search_query)

    # Edit the original picker message
    try:
        await message.bot.edit_message_text(
            chat_id=message.chat.id,
            message_id=data["msg_id"],
            text=_picker_header(channels, page, total, search=search_query),
            reply_markup=markup,
            parse_mode="HTML",
        )
    except Exception:
        # Message not editable — send a fresh one
        new_msg = await message.answer(
            _picker_header(channels, page, total, search=search_query),
            reply_markup=markup,
            parse_mode="HTML",
        )
        await state.update_data(msg_id=new_msg.message_id)

    await state.set_state(ChannelPicker.browsing)
    await state.update_data(page=page, search=search_query)


# ── Save ──────────────────────────────────────────────────────────────────────

@router.callback_query(ChannelPicker.browsing, F.data == "ch_save")
async def cb_save(callback: CallbackQuery, state: FSMContext) -> None:
    data = await state.get_data()
    channels: list[dict] = data["channels"]
    selected = [f"@{ch['username']}" for ch in channels if ch["selected"] and ch["username"]]

    _save_channels(selected)

    await callback.message.edit_text(
        f"✅ <b>Сохранено {len(selected)} каналов:</b>\n"
        + ("\n".join(f"  • {ch}" for ch in selected) if selected else "  (пусто)"),
        parse_mode="HTML",
    )
    await state.clear()
    await callback.answer("Сохранено!")


# ── Cancel ────────────────────────────────────────────────────────────────────

@router.callback_query(ChannelPicker.browsing, F.data == "ch_cancel")
async def cb_cancel(callback: CallbackQuery, state: FSMContext) -> None:
    await callback.message.edit_text("❌ Изменения отменены.")
    await state.clear()
    await callback.answer()


# ── Telethon helpers ──────────────────────────────────────────────────────────

async def _fetch_joined_channels() -> list[dict]:
    """
    Use the personal Telethon account to list all joined channels and groups.
    Returns list of {username, title, selected=False}.
    Only includes entities that have a public @username (needed for Scout).
    """
    config = get_config()
    client = TelegramClient(
        StringSession(config.telegram_session),
        config.telegram_api_id,
        config.telegram_api_hash,
    )
    channels: list[dict] = []
    try:
        await client.connect()
        async for dialog in client.iter_dialogs():
            entity = dialog.entity
            if not isinstance(entity, (Channel, Chat)):
                continue
            username = getattr(entity, "username", None)
            if not username:
                continue  # skip private channels without @handle
            channels.append(
                {
                    "username": username,
                    "title": dialog.name or username,
                    "selected": False,
                }
            )
    finally:
        await client.disconnect()

    # Sort alphabetically by title
    channels.sort(key=lambda c: c["title"].lower())
    return channels


# ── Persistence helpers ───────────────────────────────────────────────────────

def _load_saved_channels() -> set[str]:
    """Return the set of @usernames currently saved in local/channels.json."""
    if not _CONFIG_FILE.exists():
        return set()
    try:
        data = json.loads(_CONFIG_FILE.read_text())
        return {ch.lstrip("@") for ch in data.get("target_channels", [])}
    except Exception:
        return set()


def _save_channels(channels: list[str]) -> None:
    """Persist selected channels to local/channels.json."""
    _CONFIG_FILE.parent.mkdir(parents=True, exist_ok=True)
    _CONFIG_FILE.write_text(json.dumps({"target_channels": channels}, ensure_ascii=False, indent=2))


# ── UI helpers ────────────────────────────────────────────────────────────────

def _picker_header(
    channels: list[dict],
    page: int,
    total_pages: int,
    search: str = "",
) -> str:
    selected_count = sum(1 for ch in channels if ch["selected"])
    header = f"<b>Выбор каналов для мониторинга</b> ({selected_count} выбрано)\n"
    if search:
        header += f"🔍 Фильтр: <code>{search}</code>\n"
    header += f"\nСтр. {page + 1} / {total_pages}  ·  Нажми на канал чтобы выбрать/снять"
    return header
