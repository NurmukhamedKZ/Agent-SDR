"""
Scout Agent — LangGraph node backed by create_agent + MCP tools + structured output.

Uses two MCP servers:
  - web  (WEB_MCP_URL,   default http://localhost:8000/mcp): web_search, web_fetch
  - scout(SCOUT_MCP_URL, default http://localhost:8001/mcp): get_channels, get_groups,
                                                              read_channel_posts, read_group_messages

The agent returns structured output (ScoutOutput) via ToolStrategy so no text parsing
is required. Leads are directly available as validated Pydantic objects.

Error handling: any exception appends to state["errors"] — pipeline continues.
"""
import logging
import os

from langchain.agents import create_agent
from langchain.agents.structured_output import ToolStrategy
from langchain.messages import HumanMessage
from langchain_openai import ChatOpenAI
from langchain_mcp_adapters.client import MultiServerMCPClient
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import BaseModel, Field
from typing import Literal

from app.config import get_config
from app.graph.pipeline import Lead, SDRState

logger = logging.getLogger(__name__)

# ── MCP server endpoints ───────────────────────────────────────────────────────
WEB_MCP_URL = os.environ.get("WEB_MCP_URL", "http://localhost:8000/mcp")
SCOUT_MCP_URL = os.environ.get("SCOUT_MCP_URL", "http://localhost:8001/mcp")

# ── Structured output schema ───────────────────────────────────────────────────

class LeadOutput(BaseModel):
    """A single B2B lead found during scouting."""
    company_name: str = Field(description="Название компании или организации")
    contact: str = Field(
        description="Любой контакт для связи с лидом: Telegram @handle, номер телефона, email или URL сайта. "
                    "Укажи наиболее прямой способ связи из поста или страницы."
    )
    description: str = Field(
        description="Краткое описание компании (1–2 предложения) на основе поста или страницы. "
                    "Максимум 300 символов."
    )
    source: Literal["telegram_channel", "2gis"] = Field(
        description="Источник лида: 'telegram_channel' если найден в Telegram, '2gis' если найден в 2GIS"
    )


class ScoutOutput(BaseModel):
    """Structured result of one scouting run."""
    leads: list[LeadOutput] = Field(description="Список найденных B2B лидов")


# ── System prompt ──────────────────────────────────────────────────────────────
SYSTEM_PROMPT = """Ты — AI-скаут для B2B продаж на рынках СНГ (Казахстан, Россия).

Твоя задача — находить потенциальных B2B-клиентов (лидов) в Telegram-каналах, группах и в интернете.

## Процесс поиска лидов

1. Сначала вызови get_channels и get_groups, чтобы получить список доступных каналов и групп.
2. Выбери наиболее релевантные для запроса пользователя.
3. Для каналов используй read_channel_posts, для групп — read_group_messages.
4. Проанализируй сообщения и извлеки лидов.
5. **Если в Telegram найдено недостаточно лидов (меньше запрошенного количества или тема не представлена) — обязательно используй web_search для поиска в интернете.** Составляй точные поисковые запросы на русском или казахском языке. При необходимости используй web_fetch для получения контактов с найденных сайтов.
6. Комбинируй результаты из Telegram и интернета в единый список лидов.

## Критерии лида

Лид — это компания или организация, которые:
- Предоставляют конкретный продукт, сервис или решение (агентство, ИП, ТОО, ООО, платформа, SaaS и т.д.)
- Соответствуют теме запроса пользователя
- Имеют контактные данные (Telegram, сайт, телефон, email)

Игнорируй: новостные репосты, вакансии для физлиц, личные посты без упоминания организации, спам.
"""

# ── LangGraph node ─────────────────────────────────────────────────────────────

async def scout_node(state: SDRState, instructions: str = "") -> SDRState:
    """
    LangGraph node. Populates state["leads"] via an LLM agent with structured output.

    Never raises — errors append to state["errors"] and the pipeline continues
    with whatever leads were successfully collected.
    """
    config = get_config()

    icp_description = os.environ.get(
        "CUSTOMER_ICP_DESCRIPTION",
        "SaaS и IT компании в Алматы и Астане, 10-50 сотрудников, B2B",
    )
    extra = f"\nДополнительные инструкции от супервизора: {instructions}" if instructions else ""
    user_prompt = (
        f"Найди 10 B2B лидов по следующему описанию целевой аудитории: {icp_description}{extra}"
    )

    try:
        mcp_client = MultiServerMCPClient(
            {
                "web": {
                    "url": WEB_MCP_URL,
                    "transport": "streamable_http",
                },
                "scout": {
                    "url": SCOUT_MCP_URL,
                    "transport": "streamable_http",
                },
            }
        )
        tools = await mcp_client.get_tools()

        model = ChatOpenAI(
            model="gpt-5.4-nano",
            api_key=config.openai_api_key,
        )

        agent = create_agent(
            model=model,
            tools=tools,
            system_prompt=SYSTEM_PROMPT,
            response_format=ToolStrategy(ScoutOutput),
            checkpointer=InMemorySaver(),
        )

        agent_config = {
            "configurable": {"thread_id": state["customer_id"]},
            "recursion_limit": 100,
        }

        result = await agent.ainvoke(
            {"messages": [HumanMessage(user_prompt)]},
            config=agent_config,
        )

        scout_output: ScoutOutput = result["structured_response"]

    except Exception as exc:
        msg = f"scout_node error: {type(exc).__name__}: {exc}"
        logger.error(msg, exc_info=True)
        state["errors"].append(msg)
        return state

    # Convert LeadOutput → Lead, dedup against leads already in state
    existing_contacts: set[str] = {
        lead.telegram_handle.lower() for lead in state.get("leads", [])
    }
    new_leads: list[Lead] = []
    for lo in scout_output.leads:
        contact_key = lo.contact.lower()
        if contact_key in existing_contacts:
            continue
        existing_contacts.add(contact_key)
        description = lo.description[:300] + "..." if len(lo.description) > 300 else lo.description
        new_leads.append(
            Lead(
                company_name=lo.company_name,
                telegram_handle=lo.contact,
                description=description,
                source=lo.source,
            )
        )

    all_leads = list(state.get("leads", [])) + new_leads
    state["leads"] = all_leads
    state["stage"] = "write"

    logger.info(
        "scout_node done: customer=%s new=%d total=%d errors=%d",
        state["customer_id"],
        len(new_leads),
        len(all_leads),
        len(state["errors"]),
    )
    return state
