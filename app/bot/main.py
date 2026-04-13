"""
Telegram bot entry point.

Start with:
    uv run python -m app.bot.main

Required env vars:
    TELEGRAM_BOT_TOKEN   — from @BotFather
    TELEGRAM_API_ID      — from https://my.telegram.org/apps (for Telethon)
    TELEGRAM_API_HASH    — from https://my.telegram.org/apps (for Telethon)
    TELEGRAM_SESSION     — Telethon StringSession (for fetching channel list)
"""
import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.fsm.storage.memory import MemoryStorage

from app.bot.handlers import channels, common
from app.config import get_config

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

    bot = Bot(
        token=config.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = Dispatcher(storage=MemoryStorage())

    dp.include_router(common.router)
    dp.include_router(channels.router)

    logger.info("Starting SDR bot (long-polling)...")
    await dp.start_polling(bot, allowed_updates=dp.resolve_used_update_types())


if __name__ == "__main__":
    asyncio.run(main())
