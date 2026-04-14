# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

ALWAYS use context7 to get the actual documentation when you write any code in LangChain/LangGraph

## Project Overview

AI SDR (Sales Development Representative) agent for B2B outbound in CIS markets (Kazakhstan, Russia). Finds leads via Telegram channels and 2GIS, generates personalized messages in Russian/Kazakh, and (in v2) qualifies responses. Operated via human-in-the-loop approval before sending.

## Commands

```bash
# Install dependencies
uv sync

# Run the Telegram config bot (channel picker UI)
uv run python -m app.bot.main

# Run the pipeline (entry point TBD — app/main.py is currently empty)
# uv run python -m app.main

# Generate a Telethon StringSession (interactive, run once)
uv run python scripts/generate_session.py

# Run tests
uv run pytest tests/

# Run a single test file
uv run pytest tests/test_scout.py

# Run LLM evals (manually, before Week 5 and Week 7)
uv run python evals/run_evals.py
```

## Architecture

### Agent Pipeline (LangGraph)

The core is a sequential LangGraph pipeline in `app/graph/pipeline.py`:

```
scout_node → writer_node → [qualifier_node v2] → human escalation
```

`SDRState` (TypedDict with Pydantic models) flows through all nodes. All nodes **must be `async def`** — Telethon is an asyncio library and will not work in sync nodes.

- **Scout** (`app/agents/scout.py`): Reads public Telegram channels via Telethon + 2GIS API → produces `list[Lead]`
- **Writer** (`app/agents/writer.py`): **Currently a stub** (sets `stage = "done"`). Full Claude Sonnet implementation planned for Week 5–6.
- **Qualifier** (`app/agents/qualifier.py`): v2 (Week 7+), Claude Haiku classifies replies as `interested / not_interested / question`

### Critical Telegram Architecture Rule

**Telethon MTProto (personal account) for everything.** Bot API is NOT used anywhere. Bot API cannot read replies to messages sent from a personal account — mixing the two breaks the architecture. One `TelegramClient(StringSession(...))` per `sender_account`, created/connected/disconnected per pipeline run in a `finally` block.

### Telethon Session Persistence

StringSession is stored in PostgreSQL (not a file) — Railway restarts containers on every deploy, which would lose a file-based session. Pattern:

```python
session_str = await db.fetchval("SELECT session FROM accounts WHERE phone=$1", phone)
client = TelegramClient(StringSession(session_str), api_id, api_hash)
await client.connect()
```

### State Schema

Defined in `app/graph/pipeline.py`. Use **Pydantic `BaseModel`** for `Lead`, `Message`, `Response` (not `@dataclass`) — LangGraph checkpointing serializes state to JSON; `@dataclass` causes `TypeError`. `SDRState` itself is a `TypedDict`.

### Error Handling

Per-lead `try/except` in every node. Errors go to `state.errors`, pipeline continues. Telethon-specific exceptions to catch: `FloodWaitError`, `PhoneNumberBannedError`, `AuthKeyError` → append to `state.errors` + send Telegram notification to founder.

### Scheduler

`app/scheduler/weekly.py`: APScheduler `AsyncIOScheduler`. On startup, loads all `active=True` customers from PostgreSQL and registers weekly jobs — this is the recovery mechanism for Railway restarts (not just initial setup).

### Telegram Config Bot (`app/bot/`)

Separate aiogram bot (long-polling) for operator setup — not part of the outreach pipeline. Entry: `app/bot/main.py`. Key flow:

- `/channels` — fetches all joined channels from the Telethon personal account, displays paginated inline keyboard with ✅/⬜ toggles and search
- Selected channels are persisted to `local/channels.json` as `{"target_channels": ["@ch1", ...]}`
- FSM states: `ChannelPicker.browsing` / `ChannelPicker.searching` (aiogram FSM, `MemoryStorage`)

Requires `TELEGRAM_BOT_TOKEN` (aiogram) + `TELEGRAM_SESSION` (Telethon, for fetching the channel list).

### Human-in-the-Loop Approval

`app/approval/` handles the v1 flow: Writer outputs draft messages → human approves → `sender.py` sends via Telethon. Currently stubbed.

## Key Design Decisions

- **LangGraph, not CrewAI** — single orchestrator choice
- **claude-sonnet-4-6** for Writer, **claude-haiku-4-5-20251001** for Qualifier (5x cost difference)
- **PostgreSQL** with `customer_id` isolation on every query; batch dedup: `WHERE handle = ANY($1)` (not N+1)
- **No dashboard in v1** — CLI/console output until 3 paying customers
- **No LinkedIn** in v1 — Scout uses only Telegram channels + 2GIS
- **WhatsApp** deferred to Week 9+ (2–4 week verification process)

## Deployment

Railway (auto-deploy from `main` branch). CI gate: `.github/workflows/ci.yml` runs `pytest tests/` on every push — Railway only deploys if CI passes.

## Eval Thresholds

- `evals/writer_ru_20.json`: 17/20 messages must contain all expected elements
- `evals/writer_kz_20.json`: 15/20 (Kazakh is weaker in Claude — verify before Week 5)
- `evals/qualifier_intents_30.json`: 27/30 (90%+ accuracy — fix prompts before Week 7 if below)
