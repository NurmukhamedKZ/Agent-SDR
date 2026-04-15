"""
Telegram bot entry point.

Start with:
    uv run python -m app.bot.main

Required env vars:
    TELEGRAM_BOT_TOKEN   — from @BotFather
    TELEGRAM_API_ID      — from https://my.telegram.org/apps (for Telethon)
    TELEGRAM_API_HASH    — from https://my.telegram.org/apps (for Telethon)
    TELEGRAM_SESSION     — Telethon StringSession (for fetching channel list)
    DATABASE_URL         — PostgreSQL DSN
"""
import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import BotCommand

from app.bot.handlers import channels, common, run, scout
from app.config import get_config
from app.db.session import create_tables, init_db

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


async def main() -> None:
    config = get_config()

    if not config.bot_token:
        raise RuntimeError(
            "TELEGRAM_BOT_TOKEN is not set. "
            "Create a bot via @BotFather and add the token to your .env file."
        )

    # Initialise DB — creates tables if they don't exist yet
    init_db(config.database_url)
    await create_tables()
    logger.info("Database ready (customer_id=%s)", config.customer_id)

    bot = Bot(
        token=config.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())

    dp.include_router(common.router)
    dp.include_router(channels.router)
    dp.include_router(scout.router)
    dp.include_router(run.router)   # catch-all: any plain text triggers verbose pipeline

    await _setup_commands(bot)
    logger.info("Starting SDR bot (long-polling)...")
    await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())


async def _setup_commands(bot: Bot) -> None:
    commands = [
        BotCommand(command="start",    description="Начать / инструкция"),
        BotCommand(command="new_chat", description="Начать новый чат (сбросить память агентов)"),
        BotCommand(command="channels", description="Выбрать каналы для мониторинга"),
        BotCommand(command="scout",    description="Запустить поиск лидов"),
        BotCommand(command="status",   description="Текущая конфигурация"),
        BotCommand(command="help",     description="Справка"),
    ]
    await bot.set_my_commands(commands)


if __name__ == "__main__":
    asyncio.run(main())
