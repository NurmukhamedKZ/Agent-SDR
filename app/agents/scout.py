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
from langchain_core.messages import HumanMessage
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

Твоя задача — находить потенциальных B2B-клиентов (лидов) из любых доступных источников: интернет, Telegram, бизнес-каталоги, отраслевые ресурсы.

## Процесс поиска лидов (цепочка шагов)

Работай последовательно — каждый шаг строится на результатах предыдущего.

### Шаг 1 — Планирование запросов
Проанализируй описание целевой аудитории и составь список конкретных поисковых запросов:
- На русском и казахском языке
- По разным углам: тип компании, ниша, география, боль/задача, отрасль
- Минимум 3–5 уникальных запроса для охвата разных сегментов

### Шаг 2 — Широкий поиск (веб — главный источник)
Используй web_search для каждого запроса из шага 1:
- Ищи в бизнес-каталогах (2GIS, Яндекс Карты, Kaspi Business, ТПП РК, Atameken)
- Ищи на отраслевых площадках, форумах, маркетплейсах, сайтах ассоциаций
- Ищи в новостях и СМИ: кто анонсировал продукты, получил инвестиции, расширяется
- Используй web_fetch для извлечения контактов с перспективных сайтов

### Шаг 3 — Поиск в Telegram (дополнительный источник)
Если Telegram-инструменты доступны — используй их как дополнение к вебу:
- Вызови get_channels и get_groups, выбери релевантные
- Используй read_channel_posts / read_group_messages для извлечения упоминаний компаний
- Telegram ценен для ниш, где компании активны в сообществах (IT, стартапы, агентства)

### Шаг 4 — Проверка и обогащение
Для перспективных лидов без контактов:
- Используй web_fetch на их сайт, чтобы найти email, телефон, Telegram
- Убедись, что компания реально предоставляет услуги (не пустая страница)

### Шаг 5 — Сборка результатов
- Объедини лидов из всех источников в один список
- Убери дубликаты (одна компания из нескольких источников = один лид)
- Для каждого лида убедись, что есть: название, контакт, краткое описание, источник

## Критерии лида

Лид — это компания или организация, которые:
- Предоставляют конкретный продукт, сервис или решение (агентство, ИП, ТОО, ООО, платформа, SaaS и т.д.)
- Соответствуют теме запроса пользователя
- Имеют контактные данные (Telegram, сайт, телефон, email)

Игнорируй: новостные репосты, вакансии для физлиц, личные посты без упоминания организации, спам, компании без каких-либо контактов.
"""

# ── Agent factory ─────────────────────────────────────────────────────────────

async def build_scout_agent(config, *, thread_id: str):
    """
    Create and return the Scout LLM agent with all MCP tools loaded.

    Callers control invocation style:
      - ainvoke()        for a single blocking call (scout_node)
      - astream_events() for live event streaming (verbose bot handler)
    """
    mcp_client = MultiServerMCPClient(
        {
            "web":   {"url": WEB_MCP_URL,   "transport": "streamable_http"},
            "scout": {"url": SCOUT_MCP_URL, "transport": "streamable_http"},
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
        "configurable": {"thread_id": thread_id},
        "recursion_limit": 100,
    }

    return agent, tools, agent_config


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
    user_prompt = f"Найди 10 B2B лидов по следующему описанию целевой аудитории: {icp_description}{extra}"

    try:
        scout_thread_id = state["thread_id"] + "_scout"
        agent, _tools, agent_config = await build_scout_agent(
            config, thread_id=scout_thread_id
        )

        result = await agent.ainvoke(
            {"messages": [HumanMessage(content=user_prompt)]},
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
