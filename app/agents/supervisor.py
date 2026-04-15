"""
Supervisor Agent — tool-calling orchestrator that owns the full SDR pipeline loop.

Uses gpt-5.4-nano via langchain.agents.create_agent with two @tool-decorated
subagents (scout, writer). The agent loop runs natively — no manual iteration needed.
MAX_ITERATIONS is enforced via ModelCallLimitMiddleware.
"""
import json
import logging
import uuid
from typing import Awaitable, Callable

from langchain.agents import create_agent
from langchain.agents.middleware import ModelCallLimitMiddleware
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI
from langgraph.checkpoint.memory import InMemorySaver

from app.config import get_config
from app.graph.pipeline import MAX_ERRORS, MAX_ITERATIONS, SDRState

StatusCallback = Callable[[str], Awaitable[None]]

logger = logging.getLogger(__name__)


SUPERVISOR_SYSTEM_PROMPT = """You are the orchestrator of an AI SDR (Sales Development Representative) pipeline.

You control two tools that form the pipeline chain:
- run_scout(instructions): Discovers B2B leads via Telegram channels and web search
- run_writer(instructions): Writes and sends personalized outreach messages to all discovered leads

## Pipeline Chain

Execute in order based on state returned by each tool:

**Step 1 — Scout:**
- If leads_found == 0: call run_scout() with targeted search instructions
- If leads_found == 0 after 2 attempts: stop — no leads found, manual intervention needed
- If leads_found > 0: proceed to Step 2

**Step 2 — Write:**
- If leads exist but messages_sent == 0: call run_writer() with messaging instructions
- If messages_sent > 0: pipeline complete — stop

**Stop immediately if:**
- errors list contains "PhoneNumberBannedError" or "AuthKeyError"
- errors list has 3 or more entries — escalation needed

## Instructions Field
Always pass specific, actionable instructions tailored to the current context.

Examples:
- run_scout: "Focus on IT companies with 10-50 employees in Almaty, broaden to consulting firms if initial results are sparse"
- run_writer: "Use informal tone, keep opening under 2 sentences, reference company's Telegram activity if available"

## Stopping
When the pipeline is complete or on unrecoverable error, stop calling tools.
Your final response should briefly state the outcome (e.g. "3 leads found and messaged successfully" or "Escalation needed: account banned")."""


async def run_sdr_pipeline(
    customer_id: str,
    user_instruction: str = "",
    status_callback: StatusCallback | None = None,
    thread_id: str | None = None,
) -> SDRState:
    """
    Full agentic SDR pipeline. The supervisor owns the loop via create_agent().

    Args:
        customer_id:       Customer to run the pipeline for.
        user_instruction:  Optional free-text hint from the user (e.g. sent via Telegram).
                           Included in the initial snapshot so the supervisor can
                           pass it as context to the scout/writer tools.
        status_callback:   Optional async callable that receives human-readable status
                           strings. Used by the Telegram bot handler to stream progress.
                           The scheduler path leaves this None.

    Tool closures capture `state` by reference so mutations from scout_node/writer_node
    are reflected across iterations. Iteration cap enforced by ModelCallLimitMiddleware.
    Post-loop: escalates via notify_founder if MAX_ERRORS hit or agent raised.
    """
    config = get_config()
    resolved_thread_id = thread_id or uuid.uuid4().hex

    state: SDRState = {
        "customer_id": customer_id,
        "thread_id": resolved_thread_id,
        "leads": [],
        "messages": [],
        "responses": [],
        "errors": [],
        "stage": "scout",
    }

    async def _emit(text: str) -> None:
        if status_callback:
            await status_callback(text)

    # Lazy imports to break circular dependency:
    # scout/writer import SDRState from pipeline, pipeline calls this module.
    from app.agents.scout import scout_node
    from app.agents.writer import writer_node
    from app.utils.notify import notify_founder

    @tool
    async def run_scout(instructions: str) -> str:
        """Find B2B leads via Telegram channels and web search."""
        nonlocal state
        await _emit(f"🔍 <b>Scout Agent</b> starting…\n<i>{instructions[:150]}</i>")
        logger.info("supervisor: → scout_node  instructions=%s", instructions[:80])
        state = await scout_node(state, instructions)
        result = {"leads_found": len(state["leads"]), "errors": state["errors"]}
        await _emit(f"✅ <b>Scout done</b> — <b>{len(state['leads'])}</b> leads found")
        return json.dumps(result, ensure_ascii=False)

    @tool
    async def run_writer(instructions: str) -> str:
        """Write and send personalized outreach messages to all discovered leads."""
        nonlocal state
        await _emit(f"✍️ <b>Writer Agent</b> starting…\n<i>{instructions[:150]}</i>")
        logger.info("supervisor: → writer_node  instructions=%s", instructions[:80])
        state = await writer_node(state, instructions)
        result = {"messages_sent": len(state["messages"]), "errors": state["errors"]}
        await _emit(f"✅ <b>Writer done</b> — <b>{len(state['messages'])}</b> messages sent")
        return json.dumps(result, ensure_ascii=False)

    model = ChatOpenAI(
        model="gpt-5.4-nano",
        api_key=config.openai_api_key,
    )

    agent = create_agent(
        model=model,
        tools=[run_scout, run_writer],
        system_prompt=SUPERVISOR_SYSTEM_PROMPT,
        middleware=[
            ModelCallLimitMiddleware(run_limit=MAX_ITERATIONS, exit_behavior="end"),
        ],
        checkpointer=InMemorySaver()
    )

    initial_snapshot = json.dumps(
        {
            "customer_id": customer_id,
            "user_instruction": user_instruction,
            "leads_count": 0,
            "messages_count": 0,
            "responses_count": 0,
            "errors": [],
        },
        ensure_ascii=False,
        indent=2,
    )

    try:
        await agent.ainvoke(
            {"messages": [{"role": "user", "content": initial_snapshot}]},
            config={"configurable": {"thread_id": resolved_thread_id}},
        )
        logger.info("supervisor: agent loop complete for customer=%s", customer_id)
    except Exception as exc:
        reason = f"Supervisor failure: {type(exc).__name__}: {exc}"
        logger.error("supervisor: %s", reason)
        state["errors"].append(reason)
        await notify_founder(customer_id, reason, state["errors"])
        await _emit(f"❌ <b>Supervisor error:</b> {reason[:200]}")

    if len(state["errors"]) >= MAX_ERRORS:
        await notify_founder(customer_id, "MAX_ERRORS exceeded", state["errors"])

    state["stage"] = "done"
    return state
