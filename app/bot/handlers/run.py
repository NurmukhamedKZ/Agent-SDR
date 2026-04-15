"""
Free-text message handler — runs the full SDR pipeline with verbose output.

Every supervisor decision, tool call, tool result, and subagent output is
streamed back to the Telegram chat as individual messages, mirroring the
visibility that tool_tester.py provides in the Streamlit UI.

Usage: just send any non-command text to the bot.
"""
import json
import logging
import os
from typing import Awaitable, Callable

from aiogram import F, Router
from aiogram.types import Message
from langchain_core.messages import HumanMessage

from app.agents.supervisor import supervisor_node
from app.config import get_config
from app.graph.pipeline import Lead, SDRState, MAX_ERRORS, MAX_ITERATIONS

logger = logging.getLogger(__name__)
router = Router(name="run")

_MAX_MSG = 3800  # safe Telegram limit (4096 - buffer)


# ── Helpers ───────────────────────────────────────────────────────────────────

def _esc(text: str) -> str:
    """Minimal HTML escaping for safe insertion into parse_mode=HTML messages."""
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _truncate(text: str, n: int = 400) -> str:
    s = str(text)
    return s[:n] + "…" if len(s) > n else s


async def _send(message: Message, text: str) -> None:
    """Send a message, splitting into chunks if it exceeds Telegram's limit."""
    for i in range(0, max(1, len(text)), _MAX_MSG):
        chunk = text[i : i + _MAX_MSG]
        try:
            await message.answer(chunk, parse_mode="HTML")
        except Exception as exc:
            logger.warning("Failed to send chunk to Telegram: %s", exc)


# ── Handler ───────────────────────────────────────────────────────────────────

@router.message(F.text & ~F.text.startswith("/"))
async def handle_run_message(message: Message) -> None:
    """Receive any plain text and run the full SDR pipeline with verbose output."""
    config = get_config()
    user_instruction = (message.text or "").strip()

    report: Callable[[str], Awaitable[None]] = lambda text: _send(message, text)

    await report(
        f"▶️ <b>Pipeline started</b>\n"
        f"Instruction: <i>{_esc(_truncate(user_instruction, 200))}</i>"
    )

    state: SDRState = {
        "customer_id": config.customer_id,
        "leads": [],
        "messages": [],
        "responses": [],
        "errors": [],
        "stage": "scout",
    }

    previous_retry_count = 0
    completed_normally = False

    for iteration in range(MAX_ITERATIONS):
        # ── Error guard ───────────────────────────────────────────────────────
        if len(state["errors"]) >= MAX_ERRORS:
            await report(f"⛔ <b>MAX_ERRORS ({MAX_ERRORS}) reached — stopping pipeline.</b>")
            completed_normally = True
            break

        # ── Supervisor ────────────────────────────────────────────────────────
        await report(f"🤖 <b>Supervisor</b> [iter {iteration}] — deciding next action…")
        try:
            decision = await supervisor_node(state, iteration, previous_retry_count)
        except Exception as exc:
            await report(
                f"❌ <b>Supervisor LLM failed:</b>\n"
                f"<code>{_esc(_truncate(str(exc), 300))}</code>"
            )
            state["errors"].append(f"Supervisor LLM failure: {type(exc).__name__}: {exc}")
            completed_normally = True
            break

        await report(
            f"🧠 <b>Supervisor decision</b> [iter {iteration}]\n"
            f"Action:       <code>{_esc(decision.next_action)}</code>\n"
            f"Reason:       {_esc(_truncate(decision.reason, 200))}\n"
            f"Instructions: {_esc(_truncate(decision.instructions, 200))}\n"
            f"Retry count:  {decision.retry_count}"
        )

        previous_retry_count = decision.retry_count

        if decision.next_action == "done":
            await report("✅ <b>Pipeline complete.</b>")
            completed_normally = True
            break

        if decision.next_action == "escalate":
            await report(f"🚨 <b>Escalating:</b> {_esc(_truncate(decision.reason, 300))}")
            completed_normally = True
            break

        # ── Route to node ─────────────────────────────────────────────────────
        if decision.next_action == "scout":
            state = await _run_scout_verbose(
                state, decision.instructions, user_instruction, report, config
            )

        elif decision.next_action == "write":
            await report("✍️ <b>Writer Agent</b> (stub — Week 5–6)")
            from app.agents.writer import writer_node
            state = await writer_node(state, decision.instructions)

        elif decision.next_action == "qualify":
            await report("🔎 <b>Qualifier Agent</b> (stub — Week 7+)")
            from app.agents.qualifier import qualifier_node
            state = await qualifier_node(state, decision.instructions)

        else:
            await report(f"⚠️ Unknown supervisor action: <code>{_esc(decision.next_action)}</code>")
            state["errors"].append(f"Unknown supervisor action: {decision.next_action!r}")
            completed_normally = True
            break

    if not completed_normally:
        await report(
            f"⏱ <b>MAX_ITERATIONS ({MAX_ITERATIONS}) reached without completion.</b>"
        )

    # ── Final summary ─────────────────────────────────────────────────────────
    leads = state.get("leads", [])
    errors = state.get("errors", [])

    summary_lines = [
        f"📊 <b>Pipeline summary</b>",
        f"Leads found: <b>{len(leads)}</b>",
        f"Errors:      <b>{len(errors)}</b>",
    ]

    if leads:
        summary_lines.append("")
        for i, lead in enumerate(leads[:20], 1):
            summary_lines.append(
                f"<b>{i}. {_esc(lead.company_name)}</b> · {_esc(lead.telegram_handle)}\n"
                f"<i>{_esc(_truncate(lead.description, 120))}</i>"
            )
        if len(leads) > 20:
            summary_lines.append(f"<i>… and {len(leads) - 20} more</i>")

    if errors:
        summary_lines.append("\n⚠️ <b>Errors:</b>")
        for e in errors[:5]:
            summary_lines.append(f"• <code>{_esc(_truncate(e, 150))}</code>")
        if len(errors) > 5:
            summary_lines.append(f"<i>… and {len(errors) - 5} more</i>")

    await report("\n".join(summary_lines))


# ── Verbose Scout ─────────────────────────────────────────────────────────────

async def _run_scout_verbose(
    state: SDRState,
    instructions: str,
    user_instruction: str,
    report: Callable[[str], Awaitable[None]],
    config,
) -> SDRState:
    """
    Re-implements scout_node with astream_events so every tool call and
    tool result is reported back to the Telegram chat in real time.
    """
    from app.agents.scout import (
        SCOUT_MCP_URL,
        SYSTEM_PROMPT,
        ScoutOutput,
        WEB_MCP_URL,
    )
    from langchain_mcp_adapters.client import MultiServerMCPClient
    from langchain_openai import ChatOpenAI
    from langchain.agents import create_agent
    from langchain.agents.structured_output import ToolStrategy
    from langgraph.checkpoint.memory import InMemorySaver

    icp_description = os.environ.get(
        "CUSTOMER_ICP_DESCRIPTION",
        "SaaS и IT компании в Алматы и Астане, 10-50 сотрудников, B2B",
    )

    extra = ""
    if user_instruction:
        extra += f"\nПользовательский запрос: {user_instruction}"
    if instructions:
        extra += f"\nИнструкции супервизора: {instructions}"

    user_prompt = (
        f"Найди 10 B2B лидов по следующему описанию целевой аудитории: "
        f"{icp_description}{extra}"
    )

    await report("🔍 <b>Scout Agent starting…</b>")

    try:
        mcp_client = MultiServerMCPClient(
            {
                "web":   {"url": WEB_MCP_URL,   "transport": "streamable_http"},
                "scout": {"url": SCOUT_MCP_URL, "transport": "streamable_http"},
            }
        )
        tools = await mcp_client.get_tools()
        tool_names = ", ".join(f"<code>{_esc(t.name)}</code>" for t in tools)
        await report(f"🔧 <b>MCP tools loaded:</b> {tool_names}")

        model = ChatOpenAI(model="gpt-5.4-nano", api_key=config.openai_api_key)

        agent = create_agent(
            model=model,
            tools=tools,
            system_prompt=SYSTEM_PROMPT,
            response_format=ToolStrategy(ScoutOutput),
            checkpointer=InMemorySaver(),
        )

        # Unique thread per verbose run so it doesn't share state with the
        # regular pipeline checkpointer.
        agent_config = {
            "configurable": {"thread_id": f"{state['customer_id']}_verbose"},
            "recursion_limit": 100,
        }

        scout_output: ScoutOutput | None = None

        async for event in agent.astream_events(
            {"messages": [HumanMessage(content=user_prompt)]},
            config=agent_config,
            version="v2",
        ):
            kind = event.get("event", "")
            name = event.get("name", "")
            data = event.get("data", {})

            if kind == "on_tool_start":
                tool_input = data.get("input", {})
                input_str = _truncate(
                    json.dumps(tool_input, ensure_ascii=False), 300
                )
                await report(
                    f"🔧 <b>Tool call:</b> <code>{_esc(name)}</code>\n"
                    f"Input: <code>{_esc(input_str)}</code>"
                )

            elif kind == "on_tool_end":
                output = data.get("output", "")
                output_str = _truncate(str(output), 500)
                await report(
                    f"📤 <b>Tool result:</b> <code>{_esc(name)}</code>\n"
                    f"<pre>{_esc(output_str)}</pre>"
                )

            elif kind == "on_chat_model_start":
                # Show which model is thinking (skip streaming tokens — too noisy)
                model_name = (
                    event.get("metadata", {}).get("ls_model_name", name) or name
                )
                await report(f"💭 <b>LLM thinking:</b> <code>{_esc(model_name)}</code>")

            elif kind == "on_chain_end" and name == "LangGraph":
                # Top-level graph completion — grab structured response
                output = data.get("output", {})
                if isinstance(output, dict) and "structured_response" in output:
                    scout_output = output["structured_response"]

    except Exception as exc:
        msg = f"scout_node error: {type(exc).__name__}: {exc}"
        logger.error(msg, exc_info=True)
        state["errors"].append(msg)
        await report(f"❌ <b>Scout error:</b>\n<code>{_esc(_truncate(str(exc), 400))}</code>")
        return state

    if scout_output is None:
        msg = "scout_node error: structured_response not found in agent output"
        logger.error(msg)
        state["errors"].append(msg)
        await report(f"❌ <b>Scout error:</b> <code>{_esc(msg)}</code>")
        return state

    # ── Convert LeadOutput → Lead, dedup ──────────────────────────────────────
    existing_contacts: set[str] = {
        lead.telegram_handle.lower() for lead in state.get("leads", [])
    }
    new_leads: list[Lead] = []
    for lo in scout_output.leads:
        contact_key = lo.contact.lower()
        if contact_key in existing_contacts:
            continue
        existing_contacts.add(contact_key)
        desc = lo.description[:300] + "…" if len(lo.description) > 300 else lo.description
        new_leads.append(
            Lead(
                company_name=lo.company_name,
                telegram_handle=lo.contact,
                description=desc,
                source=lo.source,
            )
        )

    state["leads"] = list(state.get("leads", [])) + new_leads
    state["stage"] = "write"

    await report(
        f"✅ <b>Scout done</b>\n"
        f"New leads: <b>{len(new_leads)}</b> · Total: <b>{len(state['leads'])}</b>"
    )
    return state
