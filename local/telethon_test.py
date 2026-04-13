from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.tl import types
from dotenv import load_dotenv
import asyncio
import os

load_dotenv()

TELEGRAM_API_ID = int(os.getenv("TELEGRAM_API_ID"))
TELEGRAM_API_HASH = os.getenv("TELEGRAM_API_HASH")
TELEGRAM_SESSION = os.getenv("TELEGRAM_SESSION")

TARGET_GROUP = "https://t.me/c/3053780253/14388"

async def main():
    client = TelegramClient(StringSession(TELEGRAM_SESSION), TELEGRAM_API_ID, TELEGRAM_API_HASH)
    await client.connect()
    try:
        supergroups = []
        async for dialog in client.iter_dialogs():
            entity = dialog.entity
            if hasattr(entity, 'megagroup') and entity.megagroup:
                supergroups.append(entity)
                print(f"Monitoring: {dialog.name} | id: {entity.id}")

        @client.on(events.NewMessage(chats=supergroups))
        async def handle_message(event):
            print(f"\n[{event.chat_id}] From {event.sender_id}: {event.message.text}")

        print(f"\nListening to {len(supergroups)} supergroups...")
        await client.run_until_disconnected()
    finally:
        await client.disconnect()

async def read_channel_posts(channel_id: int, limit: int = 10):
    from telethon.tl.functions.messages import GetRepliesRequest

    client = TelegramClient(StringSession(TELEGRAM_SESSION), TELEGRAM_API_ID, TELEGRAM_API_HASH)
    await client.connect()
    try:
        entity = await client.get_entity(types.PeerChannel(channel_id))
        posts = []
        async for msg in client.iter_messages(entity, limit=limit):
            posts.append(msg)

        for post in reversed(posts):
            print(f"\n--- Post {post.id} [{post.date}] ---")
            print(post.text or "(no text)")

            if not post.replies or post.replies.replies == 0:
                print("  (no comments)")
                continue

            try:
                replies = await client(GetRepliesRequest(
                    peer=entity,
                    msg_id=post.id,
                    offset_id=0,
                    offset_date=None,
                    add_offset=0,
                    limit=100,
                    max_id=0,
                    min_id=0,
                    hash=0,
                ))
                print(f"    {len(replies.messages)} comment(s):")
                for comment in replies.messages[::-1]:
                    sender = comment.sender_id
                    text = comment.message or "(media/sticker)"
                    print(f"    [{comment.date}] {sender}: {text}")
            except Exception as e:
                print(f"  (could not fetch comments: {e})")
    finally:
        await client.disconnect()

async def list_channels():
    client = TelegramClient(StringSession(TELEGRAM_SESSION), TELEGRAM_API_ID, TELEGRAM_API_HASH)
    await client.connect()
    try:
        async for dialog in client.iter_dialogs():
            entity = dialog.entity
            # if hasattr(entity, 'broadcast') and entity.broadcast:
            #     print(f"Channel: {dialog.name} | id: {entity.id} | username: {getattr(entity, 'username', None)}")
            if hasattr(entity, 'megagroup') and entity.megagroup:
                print(f"Supergroup: {dialog.name} | id: {entity.id}")
    finally:
        await client.disconnect()


async def fetch_history(group_id: int = 2557404694, limit: int = 500):
    client = TelegramClient(StringSession(TELEGRAM_SESSION), TELEGRAM_API_ID, TELEGRAM_API_HASH)
    await client.connect()
    try:
        entity = await client.get_entity(types.PeerChannel(group_id))
        messages = []
        async for message in client.iter_messages(entity, limit=limit):
            messages.append(message)
        messages.reverse()
        for msg in messages:
            print(f"[{msg.date}] {msg.sender_id}: {msg.text}")
    finally:
        await client.disconnect()


if __name__ == "__main__":
    asyncio.run(read_channel_posts(-1001846371414))
