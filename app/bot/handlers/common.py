"""Common bot commands: /start, /help, /status."""
import json
import logging
from pathlib import Path

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from app.config import get_config

logger = logging.getLogger(__name__)
router = Router(name="common")

_CONFIG_FILE = Path("local/channels.json")


@router.message(Command("start"))
async def cmd_start(message: Message) -> None:
    await message.answer(
        "👋 <b>SDR Agent — панель управления</b>\n\n"
        "Команды:\n"
        "  /channels — выбрать каналы для мониторинга\n"
        "  /status   — текущая конфигурация\n"
        "  /help     — справка\n\n"
        "Начни с <b>/channels</b> чтобы указать, где агент будет искать лиды.",
        parse_mode="HTML",
    )


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(
        "<b>Как это работает:</b>\n\n"
        "1. /channels → выбери Telegram-каналы\n"
        "2. Агент читает последние 50 сообщений в каждом канале\n"
        "3. Claude генерирует персонализированные сообщения для найденных компаний\n"
        "4. Ты одобряешь → агент отправляет\n\n"
        "<b>Источники лидов:</b> публичные Telegram-каналы (@it_almaty, @saas_kz и т.д.)\n"
        "<b>Язык:</b> русский / казахский\n"
        "<b>Rate limit:</b> 1 канал / 3 сек (защита от бана)",
        parse_mode="HTML",
    )


@router.message(Command("status"))
async def cmd_status(message: Message) -> None:
    if _CONFIG_FILE.exists():
        data = json.loads(_CONFIG_FILE.read_text())
        channels = data.get("target_channels", [])
    else:
        channels = []

    if channels:
        ch_list = "\n".join(f"  • {ch}" for ch in channels)
        text = f"<b>Активные каналы для мониторинга ({len(channels)}):</b>\n{ch_list}"
    else:
        text = "⚠️ Каналы не выбраны. Используй /channels чтобы добавить."

    await message.answer(text, parse_mode="HTML")
