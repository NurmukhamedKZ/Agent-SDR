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
async def get_channels() -> list[str]:
    """Use get_channels to get all the channels that the user follows"""
    client = TelegramClient(StringSession(config.telegram_session), config.telegram_api_id, config.telegram_api_hash)
    await client.connect()
    channels = []
    try:
        async for dialog in client.iter_dialogs():
            entity = dialog.entity
            if hasattr(entity, 'broadcast') and entity.broadcast:
                channels.append(f"Channel: {dialog.name} | id: {entity.id} | username: {getattr(entity, 'username', None)}")
        return channels
    except Exception as e:
        return channels.append(f"Error: {e}")
    finally:
        await client.disconnect()

@tool
async def get_groups() -> list[str]:
    """Use get_groups to get all the groups where the user is a member"""
    client = TelegramClient(StringSession(config.telegram_session), config.telegram_api_id, config.telegram_api_hash)
    await client.connect()
    groups = []
    try:
        async for dialog in client.iter_dialogs():
            entity = dialog.entity
            if hasattr(entity, 'megagroup') and entity.megagroup:
                groups.append(f"Supergroup: {dialog.name} | id: {entity.id}")
        return groups
    except Exception as e:
        return groups.append(f"Error: {e}")
    finally:
        await client.disconnect()

@tool
async def read_channel_posts(channel_id: int, limit: int = 10) -> str:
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


async def read_group_messages(group_id: int, limit: int = 500) -> str:
    """Use read_group_messages to read the last (limit) messages for a group """
    client = TelegramClient(StringSession(config.telegram_session), config.telegram_api_id, config.telegram_api_hash)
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