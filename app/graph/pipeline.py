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
    leads: list[Lead]
    messages: list[Message]
    responses: list[Response]
    errors: list[str]
    stage: Literal["scout", "write", "qualify", "done"]


# ── Module-level references (populated lazily to avoid circular imports) ──────
# These None sentinels exist so that unittest.mock.patch can find and replace
# them by name. run_pipeline populates them on first call if still None.

supervisor_node = None  # app.agents.supervisor.supervisor_node
scout_node = None       # app.agents.scout.scout_node
writer_node = None      # app.agents.writer.writer_node
qualifier_node = None   # app.agents.qualifier.qualifier_node
notify_founder = None   # app.utils.notify.notify_founder


def _load_dependencies():
    """Lazily import agent functions to break circular import cycle."""
    import sys
    module = sys.modules[__name__]
    if module.supervisor_node is None:
        try:
            from app.agents.supervisor import supervisor_node as _sv
            from app.agents.scout import scout_node as _sc
            from app.agents.writer import writer_node as _wr
            from app.agents.qualifier import qualifier_node as _ql
            from app.utils.notify import notify_founder as _nf
            module.supervisor_node = _sv
            module.scout_node = _sc
            module.writer_node = _wr
            module.qualifier_node = _ql
            module.notify_founder = _nf
        except Exception:
            # Reset all sentinels so the next call retries cleanly
            module.supervisor_node = None
            module.scout_node = None
            module.writer_node = None
            module.qualifier_node = None
            module.notify_founder = None
            raise


# ── Pipeline runner ───────────────────────────────────────────────────────────

async def run_pipeline(customer_id: str) -> SDRState:
    """
    Execute the SDR pipeline for a single customer.

    A supervisor decides the next action each iteration.
    Hard caps: MAX_ITERATIONS=10, MAX_ERRORS=5.

    Dependencies are loaded lazily via _load_dependencies() to prevent
    circular imports — agent modules import SDRState from this file.
    When running under tests, patch("app.graph.pipeline.X") replaces the
    module-level sentinels before _load_dependencies() can overwrite them.
    """
    import sys
    _module = sys.modules[__name__]
    _load_dependencies()

    state: SDRState = {
        "customer_id": customer_id,
        "leads": [],
        "messages": [],
        "responses": [],
        "errors": [],
        "stage": "scout",
    }

    node_map = {
        "scout":   _module.scout_node,
        "write":   _module.writer_node,
        "qualify": _module.qualifier_node,
    }

    previous_retry_count = 0
    completed_normally = False

    for iteration in range(MAX_ITERATIONS):
        if len(state["errors"]) >= MAX_ERRORS:
            logger.warning("run_pipeline: MAX_ERRORS reached, escalating")
            await _module.notify_founder(state["customer_id"], "MAX_ERRORS exceeded", state["errors"])
            completed_normally = True
            break

        try:
            decision = await _module.supervisor_node(state, iteration, previous_retry_count)
        except Exception as exc:
            reason = f"Supervisor LLM failure: {type(exc).__name__}: {exc}"
            logger.error("run_pipeline: %s", reason)
            state["errors"].append(reason)
            await _module.notify_founder(state["customer_id"], reason, state["errors"])
            completed_normally = True
            break

        logger.info(
            "run_pipeline[%d]: action=%s reason=%s",
            iteration, decision.next_action, decision.reason,
        )

        previous_retry_count = decision.retry_count

        if decision.next_action == "done":
            completed_normally = True
            break
        if decision.next_action == "escalate":
            await _module.notify_founder(state["customer_id"], decision.reason, state["errors"])
            completed_normally = True
            break

        node = node_map.get(decision.next_action)
        if node is None:
            reason = f"Supervisor returned unknown action {decision.next_action!r}"
            logger.error("run_pipeline: %s", reason)
            state["errors"].append(reason)
            await _module.notify_founder(state["customer_id"], reason, state["errors"])
            completed_normally = True
            break

        state = await node(state, decision.instructions)

    if not completed_normally:
        logger.warning("run_pipeline: MAX_ITERATIONS reached without completion")
        await _module.notify_founder(
            state["customer_id"],
            f"Pipeline did not complete after {MAX_ITERATIONS} iterations",
            state["errors"],
        )

    state["stage"] = "done"
    return state
