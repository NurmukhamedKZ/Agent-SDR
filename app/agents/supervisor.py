"""
Supervisor Agent — tool-calling orchestrator that owns the full SDR pipeline loop.

Uses gpt-5.4-nano with two @tool-decorated subagents (scout, writer).
The supervisor LLM decides which tool to call each iteration based on current state
returned by the previous tool call. No external loop driver needed — the agent
runs until it stops emitting tool calls or MAX_ITERATIONS is reached.
"""
import json
import logging

from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langchain_openai import ChatOpenAI

from app.config import get_config
from app.graph.pipeline import MAX_ERRORS, MAX_ITERATIONS, SDRState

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


async def run_sdr_pipeline(customer_id: str) -> SDRState:
    """
    Full agentic SDR pipeline. The supervisor owns the loop.

    Calls scout then writer via tool-calling LLM (gpt-5.4-nano) until done or
    error threshold reached. Tool closures capture `state` by reference so
    mutations from scout_node/writer_node are reflected across iterations.

    Exceptions from the LLM propagate as critical faults and trigger founder notification.
    """
    config = get_config()

    state: SDRState = {
        "customer_id": customer_id,
        "leads": [],
        "messages": [],
        "responses": [],
        "errors": [],
        "stage": "scout",
    }

    # Lazy imports to break circular dependency:
    # scout/writer import SDRState from pipeline, pipeline calls this module.
    from app.agents.scout import scout_node
    from app.agents.writer import writer_node
    from app.utils.notify import notify_founder

    @tool
    async def run_scout(instructions: str) -> str:
        """Find B2B leads via Telegram channels and web search."""
        nonlocal state
        logger.info("supervisor: → scout_node  instructions=%s", instructions[:80])
        state = await scout_node(state, instructions)
        return json.dumps(
            {"leads_found": len(state["leads"]), "errors": state["errors"]},
            ensure_ascii=False,
        )

    @tool
    async def run_writer(instructions: str) -> str:
        """Write and send personalized outreach messages to all discovered leads."""
        nonlocal state
        logger.info("supervisor: → writer_node  instructions=%s", instructions[:80])
        state = await writer_node(state, instructions)
        return json.dumps(
            {"messages_sent": len(state["messages"]), "errors": state["errors"]},
            ensure_ascii=False,
        )

    tools = [run_scout, run_writer]
    tools_map = {t.name: t for t in tools}

    llm = ChatOpenAI(
        model="gpt-5.4-nano",
        api_key=config.openai_api_key,
    ).bind_tools(tools)

    initial_snapshot = json.dumps(
        {
            "customer_id": customer_id,
            "leads_count": 0,
            "messages_count": 0,
            "responses_count": 0,
            "errors": [],
        },
        ensure_ascii=False,
        indent=2,
    )

    messages = [
        SystemMessage(content=SUPERVISOR_SYSTEM_PROMPT),
        HumanMessage(content=initial_snapshot),
    ]

    completed_normally = False

    for iteration in range(MAX_ITERATIONS):
        if len(state["errors"]) >= MAX_ERRORS:
            reason = "MAX_ERRORS exceeded"
            logger.warning("supervisor[iter=%d]: %s", iteration, reason)
            await notify_founder(customer_id, reason, state["errors"])
            completed_normally = True
            break

        try:
            response = await llm.ainvoke(messages)
        except Exception as exc:
            reason = f"Supervisor LLM failure: {type(exc).__name__}: {exc}"
            logger.error("supervisor[iter=%d]: %s", iteration, reason)
            state["errors"].append(reason)
            await notify_founder(customer_id, reason, state["errors"])
            completed_normally = True
            break

        messages.append(response)

        if not response.tool_calls:
            logger.info("supervisor[iter=%d]: no tool calls — pipeline complete", iteration)
            completed_normally = True
            break

        for tool_call in response.tool_calls:
            tool_name = tool_call["name"]
            logger.info("supervisor[iter=%d]: tool_call=%s", iteration, tool_name)

            tool_fn = tools_map.get(tool_name)
            if tool_fn is None:
                result = json.dumps({"error": f"Unknown tool: {tool_name}"})
                logger.error("supervisor[iter=%d]: unknown tool %r", iteration, tool_name)
            else:
                result = await tool_fn.ainvoke(tool_call["args"])

            messages.append(ToolMessage(content=result, tool_call_id=tool_call["id"]))

    if not completed_normally:
        reason = f"Pipeline did not complete after {MAX_ITERATIONS} iterations"
        logger.warning("supervisor: %s", reason)
        await notify_founder(customer_id, reason, state["errors"])

    state["stage"] = "done"
    return state
