"""
SDR PIPELINE DATA FLOW
══════════════════════════════════════════════════════════════════
APScheduler (weekly, per customer_id)
  │  on startup: SELECT * FROM customers WHERE active=true
  │              → register weekly job per customer
  ▼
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

[v1] human review step:
  └─ print to console / output to approval bot for manual send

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
from datetime import datetime
from typing import Literal

from pydantic import BaseModel
from typing_extensions import TypedDict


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
    leads: list[Lead]
    messages: list[Message]
    responses: list[Response]
    errors: list[str]
    stage: Literal["scout", "write", "qualify", "done"]


# ── Graph construction ────────────────────────────────────────────────────────

def build_pipeline():
    """
    Build and compile the LangGraph SDR pipeline.

    Imports are deferred to avoid circular imports between pipeline.py
    and the agent modules that import SDRState from this file.
    """
    from langgraph.graph import StateGraph, END
    from app.agents.scout import scout_node
    from app.agents.writer import writer_node

    graph = StateGraph(SDRState)

    graph.add_node("scout", scout_node)
    graph.add_node("writer", writer_node)

    graph.set_entry_point("scout")
    graph.add_edge("scout", "writer")
    graph.add_edge("writer", END)

    return graph.compile()
