from langchain_anthropic import ChatAnthropic
from langchain.messages import HumanMessage, AIMessage, SystemMessage
from langchain.tools import tool

from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.tl import types
from dotenv import load_dotenv
import asyncio
import os

from app.config import get_config

config = get_config()

model = ChatAnthropic(
    model = "claude-haiku-4-5-20251001",
    api_key=config.anthropic_api_key
)

SYSTEM_PROMPT = SystemMessage("""

""")

def invoke_per_message(message: str, group: str) -> dict:
    model.invoke()


@tool
async def get_channels():
    """Use get_channels to get all the channels that the user follows"""
    client = TelegramClient(StringSession(config.telegram_session), config.telegram_api_id, config.telegram_api_hash)
    await client.connect()
    try:
        async for dialog in client.iter_dialogs():
            entity = dialog.entity
            if hasattr(entity, 'broadcast') and entity.broadcast:
                print(f"Channel: {dialog.name} | id: {entity.id} | username: {getattr(entity, 'username', None)}")
            if hasattr(entity, 'megagroup') and entity.megagroup:
                print(f"Supergroup: {dialog.name} | id: {entity.id}")
    finally:
        await client.disconnect()
    



@tool
async def read_channel_posts(channel_id: int, limit: int = 10):
    """Use read_channel_posts to get the posts with comments for one channel"""
    from telethon.tl.functions.messages import GetRepliesRequest

    client = TelegramClient(StringSession(config.telegram_session), config.telegram_api_id, config.telegram_api_hash)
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