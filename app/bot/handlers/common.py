"""Common bot commands: /start, /help, /status."""
import logging

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from app.config import get_config
from app.db.repository import get_customer_channels
from app.db.session import get_session_factory

logger = logging.getLogger(__name__)
router = Router(name="common")


@router.message(Command("start"))
async def cmd_start(message: Message) -> None:
    await message.answer(
        "👋 <b>SDR Agent — панель управления</b>\n\n"
        "Команды:\n"
        "  /new_chat — начать новый чат (сбросить память агентов)\n"
        "  /channels — выбрать каналы для мониторинга\n"
        "  /scout    — запустить Scout Agent (найти лиды)\n"
        "  /status   — текущая конфигурация\n"
        "  /help     — справка\n\n"
        "💬 <b>Или просто напиши любой текст</b> — супервизор запустит полный\n"
        "пайплайн в verbose-режиме: все вызовы инструментов, ответы\n"
        "субагентов и финальные лиды будут выведены в чат.\n\n"
        "Начни с <b>/channels</b> → потом <b>/scout</b> (или напиши запрос).",
        parse_mode="HTML",
    )


@router.message(Command("help"))
async def cmd_help(message: Message) -> None:
    await message.answer(
        "<b>Как это работает:</b>\n\n"
        "1. /channels → выбери Telegram-каналы для мониторинга\n"
        "2. /scout → агент читает последние 50 сообщений из каждого канала\n"
        "   — Извлекает компании по @handle, юридической форме (ТОО/ООО) и ключевым словам\n"
        "   — Сохраняет новые лиды в БД (дедупликация автоматически)\n"
        "3. Writer Agent (Week 5–6) сгенерирует персонализированные сообщения\n"
        "4. Ты одобряешь → агент отправляет через Telethon\n\n"
        "<b>Rate limit:</b> 3 сек/канал (защита от бана Telegram)",
        parse_mode="HTML",
    )


@router.message(Command("status"))
async def cmd_status(message: Message) -> None:
    config = get_config()
    try:
        async with get_session_factory()() as session:
            channels = await get_customer_channels(session, config.customer_id)
    except Exception as exc:
        await message.answer(f"❌ Ошибка подключения к БД: <code>{exc}</code>", parse_mode="HTML")
        return

    if channels:
        ch_list = "\n".join(f"  • {ch}" for ch in channels)
        text = (
            f"<b>Конфигурация (customer: <code>{config.customer_id[:8]}...</code>)</b>\n\n"
            f"<b>Каналы для мониторинга ({len(channels)}):</b>\n{ch_list}\n\n"
            f"Команды: /channels · /scout"
        )
    else:
        text = (
            f"<b>Конфигурация (customer: <code>{config.customer_id[:8]}...</code>)</b>\n\n"
            "⚠️ Каналы не выбраны.\n"
            "Используй /channels чтобы добавить каналы для мониторинга."
        )

    await message.answer(text, parse_mode="HTML")
