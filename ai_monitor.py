from langchain_anthropic import ChatAnthropic
from langchain_openai import ChatOpenAI
from langchain.messages import HumanMessage, AIMessageChunk
from langchain.agents import create_agent
from langgraph.checkpoint.memory import InMemorySaver
from langchain_mcp_adapters.client import MultiServerMCPClient

import asyncio

from app.config import get_config


# Agent

SYSTEM_PROMPT = """Ты — AI-скаут для B2B продаж на рынках СНГ (Казахстан, Россия).

Твоя задача — находить потенциальных B2B-клиентов (лидов) в Telegram-каналах, группах и в интернете.

## Процесс поиска лидов

1. Сначала вызови get_channels и get_groups, чтобы получить список доступных каналов и групп.
2. Выбери наиболее релевантные для запроса пользователя.
3. Для каналов используй read_channel_posts, для групп — read_group_messages.
4. Проанализируй сообщения и извлеки лидов.
5. **Если в Telegram найдено недостаточно лидов (меньше запрошенного количества или тема не представлена) — обязательно используй web_search для поиска в интернете.** Составляй точные поисковые запросы на русском или казахском языке (например: "школы подготовки ЕНТ Алматы сайт", "центры подготовки к ЕНТ Казахстан контакты"). При необходимости используй web_fetch для получения контактов с найденных сайтов.
6. Комбинируй результаты из Telegram и интернета в единый список лидов.

## Критерии лида

Лид — это компания или организация, которые:
- Предоставляют конкретный продукт, сервис или решение (школа, курсы, платформа, агентство, ИП, ТОО, ООО и т.д.)
- Соответствуют теме запроса пользователя
- Имеют контактные данные (Telegram, сайт, телефон, email)

Игнорируй: новостные репосты, вакансии для физлиц, личные посты без упоминания организации, спам.

## Формат вывода

Для каждого найденного лида выводи:
- **Компания**: название организации
- **Контакт**: телефон, email, telegram, web-site (как связаться с Лидом)
- **Источник**: название канала/группы или URL сайта
- **Описание**: краткое (1–2 предложения) о чём компания, на основе текста поста или страницы
- **Релевантность**: почему это подходящий лид под запрос пользователя

В конце выведи итог: сколько лидов найдено и из каких источников (Telegram / интернет).
"""

config = get_config()

model_haiku = ChatAnthropic(
    model="claude-haiku-4-5-20251001",
    api_key=config.anthropic_api_key
)

model_gpt = ChatOpenAI(
    model="gpt-5.4-nano",
    api_key=config.openai_api_key
)

async def main():
    client = MultiServerMCPClient(
        {
            "web": {
                "url": "http://localhost:8000/mcp",
                "transport": "streamable_http",
            },
            "scout": {
                "url": "http://localhost:8001/mcp",
                "transport": "streamable_http",
            },
        }
    )
    tools = await client.get_tools()

    scout_agent = create_agent(
        model=model_gpt,
        tools=tools,
        system_prompt=SYSTEM_PROMPT,
        checkpointer=InMemorySaver()
    )

    agent_config = {"configurable": {"thread_id": "test_02"}}

    while True:
        user_prompt = input("\nUser: ")

        async for stream_mode, chunks in scout_agent.astream(
            {"messages": [HumanMessage(user_prompt)]},
            stream_mode=["messages", "updates"],
            config=agent_config,
        ):
            if stream_mode == "messages":
                token, _ = chunks
                if isinstance(token, AIMessageChunk) and token.content:
                    print(token.content, end="", flush=True)
            elif stream_mode == "updates":
                for source, update in chunks.items():
                    if source == "model":
                        msgs = update.get("messages", [])
                        ai_msg = msgs[-1] if msgs else None
                        if ai_msg:
                            for tc in getattr(ai_msg, "tool_calls", []):
                                print("Tool used:", tc["name"])


if __name__ == "__main__":
    asyncio.run(main())