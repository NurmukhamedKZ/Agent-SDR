# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Install dependencies
uv sync

# Run the Telegram bot
uv run python -m app.bot.main

# Run MCP servers (each in its own terminal)
uv run python web_mcp.py      # Web search server — port 8000
uv run python scout_mcp.py    # Telegram scout server — port 8001

# Run tests
uv run pytest tests/

# Run a single test file
uv run pytest tests/test_scout.py -v

# Generate a Telethon StringSession (one-time interactive setup)
uv run python scripts/generate_session.py
```

## Required Environment Variables

Copy to `.env` (never commit this file):

```
TELEGRAM_API_ID=       # integer, from https://my.telegram.org/apps
TELEGRAM_API_HASH=     # string,  from https://my.telegram.org/apps
TELEGRAM_SESSION=      # Telethon StringSession (generated via scripts/generate_session.py)
TELEGRAM_BOT_TOKEN=    # from @BotFather
ANTHROPIC_API_KEY=
OPENAI_API_KEY=
DATABASE_URL=          # PostgreSQL DSN, e.g. postgresql://user:pass@host/db
FOUNDER_CHAT_ID=       # Telegram user ID for escalation alerts
TWOGIS_API_KEY=        # optional, for 2GIS search in Scout
SEARXNG_URL=           # optional, default http://localhost:8888 for web_search tool
WEB_MCP_URL=           # optional, default http://localhost:8000/mcp
SCOUT_MCP_URL=         # optional, default http://localhost:8001/mcp
```

## Architecture

This is an AI SDR (Sales Development Representative) system for B2B outreach in CIS markets (Kazakhstan, Russia) via Telegram.

### Pipeline (Supervisor Loop)

```
run_pipeline(customer_id)
  └── loop (max 10 iterations):
        supervisor_node  ← gpt-5.4-nano decides next action
          ├── "scout"    → scout_node(state, instructions)
          ├── "write"    → writer_node(state, instructions)
          ├── "qualify"  → qualifier_node(state, instructions)
          ├── "escalate" → notify_founder + break
          └── "done"     → break
```

`SDRState` (TypedDict) flows through all nodes. Pydantic `BaseModel` (not `@dataclass`) is used for `Lead`, `Message`, `Response`. **All nodes must be `async def`** — Telethon is asyncio.

- **`app/graph/pipeline.py`** — defines `SDRState`, `Lead`, `Message`, `Response`, `MAX_ITERATIONS=10`, `MAX_ERRORS=5`, and `run_pipeline()`
- **`app/agents/supervisor.py`** — `supervisor_node(state, iteration, previous_retry_count)` — single `gpt-5.4-nano` call returning `SupervisorDecision`; owns routing, retry, escalation logic
- **`app/agents/scout.py`** — finds B2B leads via `MultiServerMCPClient` + MCP tools; accepts `instructions` param injected by supervisor
- **`app/agents/writer.py`** — stub (v1); will generate personalized outreach messages via Claude Sonnet
- **`app/agents/qualifier.py`** — stub; planned for Week 7+; classifies replies as interested/not_interested/question
- **`app/utils/notify.py`** — `notify_founder(customer_id, reason, errors)` — standalone Telegram alert callable from any context

### MCP Servers

Two FastMCP servers expose tools to the Scout agent:

- **`web_mcp.py`** (port 8000) — `web_search` (via SearXNG), `web_fetch`
- **`scout_mcp.py`** (port 8001) — `get_channels`, `get_groups`, `read_channel_posts`, `read_group_messages` (all via Telethon)

### Telegram Stack

**All Telegram interaction uses Telethon MTProto (personal account), not Bot API.** Bot API cannot read replies to messages sent from a personal account — mixing them is broken.

Telethon `StringSession` is stored in PostgreSQL (table `accounts`) so it survives Railway container restarts. Generate once with `scripts/generate_session.py`.

Telethon client lifecycle per pipeline run: create `TelegramClient(StringSession(...))` → `connect()` → do work → `disconnect()` in `finally`. Catch `FloodWaitError`, `PhoneNumberBannedError`, `AuthKeyError` → append to `state["errors"]` + notify founder; never crash the pipeline.

### Database (PostgreSQL + SQLAlchemy async)

- **`app/db/models.py`** — `Customer`, `Account`, `Lead` tables
- **`app/db/session.py`** — async engine/session factory; call `init_db(url)` then `await create_tables()` at startup
- `DATABASE_URL` must be converted to `postgresql+asyncpg://` dialect — `session.py` handles this automatically

### Aiogram Bot

- **`app/bot/main.py`** — entry point; initializes DB, registers routers, starts long-polling
- **`app/bot/handlers/`** — `common.py`, `channels.py`, `scout.py` routers
- Bot commands: `/start`, `/channels`, `/scout`, `/status`, `/help`

### Scheduler

- **`app/scheduler/weekly.py`** — APScheduler `AsyncIOScheduler`; on startup loads all `active=True` customers from DB and registers weekly pipeline jobs per customer

### Configuration

- **`app/config.py`** — `AppConfig` (reads env vars, raises on missing required), `CustomerConfig` (Pydantic model with `language` validator: `"ru" | "kz" | "ru+kz"`)
- Singleton via `get_config()` — constructed once per process

## Error Handling Pattern

All pipeline nodes follow this pattern — errors never crash the pipeline:
```python
try:
    # per-lead work
except Exception as exc:
    state["errors"].append(f"node_name error: {type(exc).__name__}: {exc}")
    return state  # pipeline continues
```

DB connection failures are the exception — let them raise so Railway auto-restarts the container.

## Key Design Decisions

- **Supervisor loop** (plain async, not LangGraph StateGraph) for orchestration — `gpt-5.4-nano` supervisor decides routing each iteration
- **claude-haiku-4-5-20251001** for Scout/Qualifier (5x cheaper), **claude-sonnet-4-6** for Writer
- Dedup leads with a single batch query `WHERE handle = ANY($1)` — not N+1 queries
- `CUSTOMER_ICP_DESCRIPTION` env var drives Scout's search prompt (single-tenant v1 fallback)
- Deploy target: Railway (auto-deploy from GitHub `main`)
