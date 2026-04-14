from fastmcp import FastMCP
from fastmcp.exceptions import ToolError

from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.tl import types

mcp = FastMCP("Scout-MCP", instructions="Server for Scout Agent")

from app.config import get_config

_channels_offset = 0
_groups_offset = 0

@mcp.tool
async def get_channels(limit: int = 10) -> str:
    """Use get_channels to get channels that the user follows, in batches.
    Each call returns the next batch of `limit` channels.
    Returns 'No more channels.' when all channels have been returned.
    limit: number of channels to return per call"""
    global _channels_offset
    # print(f"TOOL USED: get_channels | offset={_channels_offset}")

    config = get_config()

    client = TelegramClient(StringSession(config.telegram_session), config.telegram_api_id, config.telegram_api_hash)
    await client.connect()
    channels = []
    seen = 0
    try:
        async for dialog in client.iter_dialogs():
            entity = dialog.entity
            if hasattr(entity, 'broadcast') and entity.broadcast:
                if seen < _channels_offset:
                    seen += 1
                    continue
                channels.append(f"Channel: {dialog.name} | id: {entity.id}")
                seen += 1
                if len(channels) >= limit:
                    break
    except Exception as e:
        return f"Error: {e}"
    finally:
        await client.disconnect()

    if not channels:
        return "No more channels."

    _channels_offset += len(channels)
    return "\n".join(channels)


@mcp.tool
async def get_groups(limit: int = 10) -> str:
    """Use get_groups to get groups where the user is a member, in batches.
    Each call returns the next batch of `limit` groups.
    Returns 'No more groups.' when all groups have been returned.
    limit: number of groups to return per call"""
    global _groups_offset
    # print(f"TOOL USED: get_groups | offset={_groups_offset}")
    config = get_config()

    client = TelegramClient(StringSession(config.telegram_session), config.telegram_api_id, config.telegram_api_hash)
    await client.connect()
    groups = []
    seen = 0
    try:
        async for dialog in client.iter_dialogs():
            entity = dialog.entity
            if hasattr(entity, 'megagroup') and entity.megagroup:
                if seen < _groups_offset:
                    seen += 1
                    continue
                groups.append(f"Supergroup: {dialog.name} | id: {entity.id}")
                seen += 1
                if len(groups) >= limit:
                    break
    except Exception as e:
        return f"Error: {e}"
    finally:
        await client.disconnect()

    if not groups:
        return "No more groups."

    _groups_offset += len(groups)
    return "\n".join(groups)

@mcp.tool
async def read_channel_posts(channel_id: int, limit: int = 5) -> str:
    """Use read_channel_posts to get the posts with comments for one channel,
    channel_id: id of the channel,
    limit: the number of returning channel's posts"""
    from telethon.tl.functions.messages import GetRepliesRequest
    # print(f"TOOL USED: Read_channel_posts - {channel_id=} - {limit=}")
    config = get_config()

    client = TelegramClient(StringSession(config.telegram_session), config.telegram_api_id, config.telegram_api_hash)
    await client.connect()
    lines = []
    try:
        entity = await client.get_entity(types.PeerChannel(channel_id))
        posts = []
        async for msg in client.iter_messages(entity, limit=limit):
            posts.append(msg)

        for post in reversed(posts):
            lines.append(f"\n--- Post {post.id} [{post.date}] ---")
            lines.append(post.text or "(no text)")

            if not post.replies or post.replies.replies == 0:
                lines.append("  (no comments)")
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
                lines.append(f"    {len(replies.messages)} comment(s):")
                for comment in replies.messages[::-1]:
                    sender = comment.sender_id
                    text = comment.message or "(media/sticker)"
                    lines.append(f"    [{comment.date}] {sender}: {text}")
            except Exception as e:
                lines.append(f"  (could not fetch comments: {e})")
    except Exception as e:
        return lines.append(f"Error: {e}")
    finally:
        await client.disconnect()
    return "\n".join(lines)


@mcp.tool
async def read_group_messages(group_id: int, limit: int = 50) -> str:
    """Use read_group_messages to read the last messages for a group,
    group_id: the id of the group
    limit: the number of last returning messages"""
    # print(f"TOOL USED: Read_group_messages - {group_id=} - {limit=}")
    config = get_config()

    client = TelegramClient(StringSession(config.telegram_session), config.telegram_api_id, config.telegram_api_hash)
    await client.connect()
    lines = []
    try:
        entity = await client.get_entity(types.PeerChannel(group_id))
        messages = []
        async for message in client.iter_messages(entity, limit=limit):
            messages.append(message)
        messages.reverse()
        for msg in messages:
            lines.append(f"[{msg.date}] {msg.username}: {msg.text}")
    except Exception as e:
        return lines.append(f"Error: {e}")
    finally:
        await client.disconnect()
    return "\n".join(lines)


if __name__ == "__main__":
    mcp.run(transport="streamable-http", host="0.0.0.0", port=8001)