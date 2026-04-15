"""
SDR PIPELINE DATA FLOW
══════════════════════════════════════════════════════════════════
APScheduler (weekly, per customer_id)
  │  on startup: SELECT * FROM customers WHERE active=true
  │              → register weekly job per customer
  ▼
run_pipeline(customer_id)
  └── run_sdr_pipeline(customer_id)   ← supervisor owns the loop
        └── gpt-5.4-nano agent loop (max 10 iterations)
              ├── run_scout(instructions)  @tool → scout_node()
              └── run_writer(instructions) @tool → writer_node()

scout_node(SDRState)
  ├─ TelegramClient(StringSession from env/PostgreSQL)  ← create per run
  ├─ connect()  ← catch AuthKeyError/BannedError → escalate, return state
  ├─ iter_messages(@ch1, @ch2, ...) → extract companies  [per-channel try/except]
  ├─ dedup: in-memory set (v1) / SELECT handle = ANY($1) (v2)
  ├─ rate limit: asyncio.sleep(3) between channels
  ├─ disconnect()  ← in finally block
  └─ SDRState.leads: list[Lead]  ← ~50 companies/week

writer_node(SDRState)  [per-lead try/except]
  ├─ if state["leads"] is empty → return state unchanged
  ├─ for each Lead:
  │   ├─ Claude Sonnet API (RU/KZ prompt)  ← try/except timeout/empty
  │   ├─ success → append Message to state["messages"]
  │   └─ failure → append to state["errors"], continue next lead
  └─ SDRState.messages: list[Message]

[v2, Week 7+] qualifier_node(SDRState)
  ├─ Telethon: read incoming replies
  ├─ Claude Haiku: classify intent
  ├─ interested → send Calendly link via Telethon
  └─ question   → Claude answer → Telethon send

ERROR PATHS (all nodes):
  FloodWaitError / PhoneNumberBannedError → state.errors + Telegram alert
  AuthKeyError / SessionExpiredError      → state.errors + Telegram alert
  Claude timeout / empty response         → state.errors, skip lead, continue
  DB connection fail                      → raise (crash + Railway auto-restart)
══════════════════════════════════════════════════════════════════
"""
import logging
from datetime import datetime
from typing import Literal

from pydantic import BaseModel
from typing_extensions import TypedDict

logger = logging.getLogger(__name__)

MAX_ITERATIONS = 10
MAX_ERRORS = 5


# ── Pydantic models (LangGraph-serializable via JSON) ─────────────────────────

class Lead(BaseModel):
    company_name: str
    telegram_handle: str
    description: str
    source: Literal["telegram_channel", "2gis"]


class Message(BaseModel):
    lead: Lead
    text: str
    approved: bool = False
    sent_at: datetime | None = None


class Response(BaseModel):
    message: Message
    reply_text: str
    intent: Literal["interested", "not_interested", "question"] | None = None
    received_at: datetime | None = None


# ── LangGraph state ───────────────────────────────────────────────────────────

class SDRState(TypedDict):
    customer_id: str
    thread_id: str
    leads: list[Lead]
    messages: list[Message]
    responses: list[Response]
    errors: list[str]
    stage: Literal["scout", "write", "qualify", "done"]


# ── Pipeline entry point ──────────────────────────────────────────────────────

async def run_pipeline(customer_id: str) -> SDRState:
    """
    Execute the SDR pipeline for a single customer.

    Delegates entirely to run_sdr_pipeline() in supervisor.py, which owns the
    tool-calling agent loop. The lazy import breaks the circular dependency:
    supervisor.py imports SDRState/MAX_* from this module.
    """
    from app.agents.supervisor import run_sdr_pipeline
    return await run_sdr_pipeline(customer_id)
