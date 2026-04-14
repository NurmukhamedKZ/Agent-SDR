from langchain_anthropic import ChatAnthropic
from langchain_openai import ChatOpenAI
from langchain.messages import HumanMessage, AIMessage, SystemMessage
from langchain.tools import tool
from langchain.agents import create_agent

from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.tl import types
from dotenv import load_dotenv
import asyncio
import os

from app.config import get_config

config = get_config()

channels_range = 0

@tool
async def get_channels(limit: int = 10) -> str:
    """Use get_channels to get all the channels that the user follows,
    limit: sets the number of returning channels"""
    print("TOOL USED: get_channels")

    client = TelegramClient(StringSession(config.telegram_session), config.telegram_api_id, config.telegram_api_hash)
    await client.connect()
    channels = []
    cnt = 0
    try:
        async for dialog in client.iter_dialogs():
            entity = dialog.entity
            if hasattr(entity, 'broadcast') and entity.broadcast:
                if cnt > channels_range:
                    channels.append(f"Channel: {dialog.name} | id: {entity.id}")
                cnt += 1
                if cnt >= limit:
                    channels_range += cnt
                    break

    except Exception as e:
        channels.append(f"Error: {e}")
    finally:
        await client.disconnect()
    return "\n".join(channels)


@tool
async def get_groups(limit: int = 10) -> list[str]:
    """Use get_groups to get all the groups where the user is a member,
    limit: sets the number of returning groups
    """
    print(f"TOOL USED: get_groups | {limit=}")

    client = TelegramClient(StringSession(config.telegram_session), config.telegram_api_id, config.telegram_api_hash)
    await client.connect()
    groups = []
    try:
        async for dialog in client.iter_dialogs():
            entity = dialog.entity
            if hasattr(entity, 'megagroup') and entity.megagroup:
                groups.append(f"Supergroup: {dialog.name} | id: {entity.id}")
    except Exception as e:
        groups.append(f"Error: {e}")
    finally:
        await client.disconnect()
    return "\n".join(groups)

@tool
async def read_channel_posts(channel_id: int, limit: int = 5) -> str:
    """Use read_channel_posts to get the posts with comments for one channel,
    channel_id: id of the channel,
    limit: the number of returning channel's posts"""
    from telethon.tl.functions.messages import GetRepliesRequest
    print(f"TOOL USED: Read_channel_posts - {channel_id=} - {limit=}")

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


@tool
async def read_group_messages(group_id: int, limit: int = 50) -> str:
    """Use read_group_messages to read the last messages for a group,
    group_id: the id of the group
    limit: the number of last returning messages"""
    print(f"TOOL USED: Read_group_messages - {group_id=} - {limit=}")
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

@tool
async def save_lead()


# Agent

SYSTEM_PROMPT = """Ты — AI-скаут для B2B продаж на рынках СНГ (Казахстан, Россия).

Твоя задача — находить потенциальных B2B-клиентов (лидов) в Telegram-каналах и группах.

## Процесс поиска лидов

1. Сначала вызови get_channels и get_groups, чтобы получить список доступных каналов и групп.
2. Выбери наиболее релевантные для B2B (IT, SaaS, стартапы, бизнес, автоматизация).
3. Для каналов используй read_channel_posts, для групп — read_group_messages.
4. Проанализируй сообщения и извлеки лидов.

## Критерии лида

Лид — это компания или предприниматель, которые:
- Упоминают свой продукт, сервис или решение (SaaS, платформа, агентство, студия, ИП, ТОО, ООО и т.д.)
- Ищут клиентов, партнёров или инвестиции
- Занимаются B2B: разработка, автоматизация, интеграция, CRM/ERP, маркетинг, IT-услуги
- Имеют Telegram-контакт (@handle)

Игнорируй: новостные репосты, вакансии для физлиц, личные посты без упоминания компании, спам.

## Формат вывода

Для каждого найденного лида выводи:
- **Компания**: название (из юридической формы или @handle)
- **Контакт**: телефон, email, telegram, web-site (как связаться с Лидом)
- **Источник**: название канала/группы
- **Описание**: краткое (1–2 предложения) о чём компания, на основе текста поста
- **Релевантность**: почему это B2B-лид (что именно предлагают)

В конце выведи итог: сколько лидов найдено и из каких источников.
"""

model_haiku = ChatAnthropic(
    model="claude-haiku-4-5-20251001",
    api_key=config.anthropic_api_key
)

model_gpt = ChatOpenAI(
    model="gpt-5.4-nano",
    api_key=config.openai_api_key
)

scout_agent = create_agent(
    model=model_gpt,
    tools=[get_channels, get_groups, read_channel_posts, read_group_messages],
    system_prompt=SYSTEM_PROMPT,
)

async def main():
    result = await scout_agent.ainvoke({
        "messages": [HumanMessage(content="Найди B2B лидов в доступных Telegram каналах и группах.")]
    })
    for msg in result["messages"]:
        msg.pretty_print()


if __name__ == "__main__":
    asyncio.run(main())