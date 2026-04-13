"""
One-time interactive script to generate a Telethon StringSession.

Run once:
    python scripts/generate_session.py

Then copy the printed string into your .env file as:
    TELEGRAM_SESSION=<the printed string>

The StringSession gives full access to the Telegram account.
Treat it like a private key — never commit it to git.
"""
import asyncio
import os

from dotenv import load_dotenv
from telethon import TelegramClient
from telethon.sessions import StringSession

load_dotenv()


async def main() -> None:
    api_id = os.environ.get("TELEGRAM_API_ID")
    api_hash = os.environ.get("TELEGRAM_API_HASH")

    if not api_id or not api_hash:
        print("ERROR: Set TELEGRAM_API_ID and TELEGRAM_API_HASH in your .env first.")
        print("Get them from https://my.telegram.org/apps")
        return

    client = TelegramClient(StringSession(), int(api_id), api_hash)

    print("Connecting to Telegram...")
    await client.start(phone=lambda: input("Phone number (e.g. +77001234567): "))

    session_str = client.session.save()

    print("\n" + "=" * 60)
    print("Add this to your .env file:")
    print(f"TELEGRAM_SESSION={session_str}")
    print("=" * 60 + "\n")

    await client.disconnect()


if __name__ == "__main__":
    asyncio.run(main())
