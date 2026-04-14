"""
Supervisor Agent — LLM-backed orchestrator that owns the SDR pipeline execution loop.

Uses gpt-5.4-nano with structured output to decide the next action each iteration.
Not an agent loop — one inference call per iteration.
"""
import json
import logging
from typing import Literal

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from pydantic import BaseModel

from app.config import get_config
from app.graph.pipeline import SDRState

logger = logging.getLogger(__name__)


class SupervisorDecision(BaseModel):
    """Supervisor's routing decision returned after each pipeline iteration."""

    next_action: Literal["scout", "write", "qualify", "escalate", "done"]
    reason: str          # logged every iteration for auditability
    instructions: str    # injected into the chosen node's user prompt
    retry_count: int = 0 # supervisor self-tracks retries across iterations


SUPERVISOR_SYSTEM_PROMPT = """You are the orchestrator of an AI SDR (Sales Development Representative) pipeline.

Your job: read the current pipeline state and decide the single next action.

## Decision Rules

**scout:**
- leads_count == 0 AND iteration < 2 → retry scout (set retry_count = iteration + 1)
- leads_count == 0 AND iteration >= 2 → escalate

**write:**
- leads_count > 0 AND messages_count == 0 → go to write

**qualify:**
- messages_count > 0 AND responses_count == 0 → go to qualify

**done:**
- responses_count > 0 → done
- messages_count > 0 AND qualify is not yet implemented → done
- stage == "done" → done

**escalate immediately if:**
- Any error contains "PhoneNumberBannedError" or "AuthKeyError"
- len(errors) >= 3

## Instructions Field
Always provide specific, actionable instructions for the next agent.
Examples:
- scout: "Focus on IT companies with 10-50 employees in Almaty, broaden search to include consulting firms"
- write: "Use informal tone, reference the company's recent Telegram activity"
- qualify: "Mark as interested if they ask about pricing or request a demo"
- escalate: "Telegram account may be banned, manual intervention required"
"""


async def supervisor_node(state: SDRState, iteration: int, previous_retry_count: int = 0) -> SupervisorDecision:
    """
    Single LLM call that reads SDRState and returns the next pipeline action.
    Not an agent loop — one inference per iteration.

    Exceptions propagate to the caller (run_pipeline executor). Unlike regular
    pipeline nodes, the supervisor does not catch its own errors — an LLM failure
    here is a critical fault that should crash the iteration and be handled by
    the executor.
    """
    config = get_config()

    snapshot = {
        "iteration": iteration,
        "previous_retry_count": previous_retry_count,
        "stage": state["stage"],
        "leads_count": len(state["leads"]),
        "messages_count": len(state["messages"]),
        "responses_count": len(state["responses"]),
        "errors": state["errors"],
    }

    model = ChatOpenAI(
        model="gpt-5.4-nano",
        api_key=config.openai_api_key,
    ).with_structured_output(SupervisorDecision)

    messages = [
        SystemMessage(content=SUPERVISOR_SYSTEM_PROMPT),
        HumanMessage(content=json.dumps(snapshot, ensure_ascii=False, indent=2)),
    ]

    decision: SupervisorDecision = await model.ainvoke(messages)

    logger.info(
        "supervisor[iter=%d]: action=%s retry=%d reason=%s",
        iteration, decision.next_action, decision.retry_count, decision.reason,
    )
    return decision
