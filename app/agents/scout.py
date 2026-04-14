"""
Scout Agent — Telethon-based Telegram channel parser.

Reads public Telegram channels listed in CustomerConfig.target_channels,
extracts company info (name, handle, description), deduplicates in-memory
(v1), and returns updated SDRState with leads populated.

Telethon lifecycle per run:
    client = TelegramClient(StringSession(session_str), api_id, api_hash)
    await client.connect()
    try:
        ...parse channels...
    finally:
        await client.disconnect()

Rate limiting: asyncio.sleep(3) between channel fetches (Telegram TOS).
Error handling: per-channel try/except — never crashes the full pipeline.
"""
import asyncio
import logging
import os
import re

from telethon import TelegramClient
from telethon.errors import (
    AuthKeyError,
    ChannelPrivateError,
    FloodWaitError,
    PhoneNumberBannedError,
    SessionExpiredError,
    UserDeactivatedBanError,
    UsernameInvalidError,
)
from telethon.sessions import StringSession
from telethon.tl.types import Message as TLMessage

from app.config import CustomerConfig, get_config
from app.db.repository import get_customer_channels
from app.db.session import get_session_factory
from app.graph.pipeline import Lead, SDRState

logger = logging.getLogger(__name__)

# ── Constants ──────────────────────────────────────────────────────────────────
MESSAGES_PER_CHANNEL = 50
RATE_LIMIT_SECONDS = 3
DESCRIPTION_MAX_CHARS = 300


# ── LangGraph node ─────────────────────────────────────────────────────────────

async def scout_node(state: SDRState) -> SDRState:
    """
    LangGraph node. Populates state["leads"] from Telegram channels.

    Never raises — errors append to state["errors"] and pipeline continues
    with whatever leads were successfully collected.
    """
    config = get_config()
    customer_config = await _load_customer_config(state["customer_id"])

    # In-memory dedup: handles already present in state from previous runs
    existing_handles: set[str] = {
        lead.telegram_handle.lower()
        for lead in state.get("leads", [])
    }

    client = TelegramClient(
        StringSession(config.telegram_session),
        config.telegram_api_id,
        config.telegram_api_hash,
    )

    new_leads: list[Lead] = []

    try:
        await client.connect()

        if not await client.is_user_authorized():
            msg = "Telegram session not authorized — regenerate StringSession via scripts/generate_session.py"
            logger.error(msg)
            state["errors"].append(msg)
            return state

        new_leads = await _parse_channels(
            client=client,
            channels=customer_config.target_channels,
            existing_handles=existing_handles,
            state=state,
            founder_chat_id=config.founder_chat_id,
        )

    except (AuthKeyError, SessionExpiredError) as exc:
        msg = f"Telegram session expired or invalid: {exc}"
        logger.error(msg)
        state["errors"].append(msg)
        return state

    except (PhoneNumberBannedError, UserDeactivatedBanError) as exc:
        msg = f"Telegram account banned: {exc}"
        logger.error(msg)
        state["errors"].append(msg)
        return state

    except FloodWaitError as exc:
        msg = f"Telegram flood wait {exc.seconds}s on connect"
        logger.warning(msg)
        state["errors"].append(msg)
        return state

    finally:
        await client.disconnect()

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


# ── Channel parsing ────────────────────────────────────────────────────────────

async def _parse_channels(
    client: TelegramClient,
    channels: list[str],
    existing_handles: set[str],
    state: SDRState,
    founder_chat_id: int,
) -> list[Lead]:
    """
    Parse all target channels with rate limiting between each.
    Per-channel try/except: one bad channel never aborts the rest.
    """
    leads: list[Lead] = []
    seen_this_run: set[str] = set()

    for i, channel in enumerate(channels):
        if i > 0:
            await asyncio.sleep(RATE_LIMIT_SECONDS)

        try:
            channel_leads = await _parse_channel(
                client=client,
                channel=channel,
                existing_handles=existing_handles,
                seen_this_run=seen_this_run,
            )
            leads.extend(channel_leads)
            for lead in channel_leads:
                seen_this_run.add(lead.telegram_handle.lower())

            logger.info("channel=%s leads_found=%d", channel, len(channel_leads))

        except FloodWaitError as exc:
            msg = f"FloodWaitError on {channel}: wait {exc.seconds}s — stopping channel loop"
            logger.warning(msg)
            state["errors"].append(msg)
            await _alert_founder(client, founder_chat_id, msg)
            break  # honour the flood wait; don't try more channels

        except ChannelPrivateError:
            msg = f"Channel {channel} is private or access revoked"
            logger.warning(msg)
            state["errors"].append(msg)

        except UsernameInvalidError:
            msg = f"Channel username {channel} is invalid or does not exist"
            logger.warning(msg)
            state["errors"].append(msg)

        except Exception as exc:
            msg = f"Unexpected error on {channel}: {type(exc).__name__}: {exc}"
            logger.error(msg, exc_info=True)
            state["errors"].append(msg)

    return leads


async def _parse_channel(
    client: TelegramClient,
    channel: str,
    existing_handles: set[str],
    seen_this_run: set[str],
) -> list[Lead]:
    """Fetch recent messages from one channel and extract unique Lead objects."""
    leads: list[Lead] = []

    async for msg in client.iter_messages(channel, limit=MESSAGES_PER_CHANNEL):
        if not isinstance(msg, TLMessage) or not msg.text:
            continue

        lead = _extract_lead_from_message(msg, channel)
        if lead is None:
            continue

        handle_key = lead.telegram_handle.lower()
        if handle_key in existing_handles or handle_key in seen_this_run:
            continue

        leads.append(lead)

    return leads


# ── Lead extraction ────────────────────────────────────────────────────────────

# Telegram @handle: letter start, 5–32 chars
_HANDLE_RE = re.compile(r"@([A-Za-z][A-Za-z0-9_]{4,31})")

# Russian/Kazakh legal forms followed by a company name
_LEGAL_FORM_RE = re.compile(
    r"\b(ТОО|ООО|АО|ЗАО|ОАО|НАО|ПАО|ИП|ЖШС|АҚ)"
    r"\s+[«\"']?([А-ЯЁA-ZҚҰҮӘІҢҒҺ][а-яёА-ЯЁa-zA-ZҚҰҮӘІҢҒҺ0-9\s\-]{1,50})[»\"']?",
    re.UNICODE,
)

# Keywords that signal a B2B company post (Russian/Kazakh)
_COMPANY_KW_RE = re.compile(
    r"\b(стартап|компания|сервис|платформа|решение|продукт|агентство|студия|"
    r"разработка|автоматизация|интеграция|цифровизация|SaaS|B2B|ERP|CRM|"
    r"MVP|запуск|ищем|предлагаем|помогаем|команда|клиент|бизнес|корпоративн|"
    r"компани|стартап|технологи)\b",
    re.IGNORECASE | re.UNICODE,
)

# Noise handles to skip (generic Telegram links / bots)
_NOISE_HANDLES = frozenset({"joinchat", "c", "me", "telegram", "tgru", "durov", "pavel"})


def _extract_lead_from_message(msg: TLMessage, channel: str) -> Lead | None:
    """
    Extract a Lead from a single Telegram message using heuristics.

    Relevance filter: skip if no @handle, no legal form, and no company keyword.
    This removes news reposts, polls, and other non-company content.

    telegram_handle priority:
      1. Forwarded sender username (company's own channel — most reliable)
      2. First @handle in text (≥5 chars, not a noise token)
      3. Source channel itself (last resort)

    company_name priority:
      1. Legal form + name (ТОО Альфа, ООО Бета...)
      2. @handle humanized (alphatech_kz → Alphatech Kz)
      3. First line of message ≤60 chars
    """
    text: str = (msg.text or "").strip()
    if len(text) < 30:
        return None

    handles_in_text = _HANDLE_RE.findall(text)
    legal_match = _LEGAL_FORM_RE.search(text)
    has_company_kw = bool(_COMPANY_KW_RE.search(text))

    # Relevance filter
    if not handles_in_text and not legal_match and not has_company_kw:
        return None

    # ── telegram_handle ───────────────────────────────────────────────────────
    fwd_username: str | None = None
    if msg.forward and msg.forward.sender:
        fwd_username = getattr(msg.forward.sender, "username", None)

    if fwd_username:
        telegram_handle = f"@{fwd_username}"
    elif handles_in_text:
        telegram_handle = _pick_handle(handles_in_text, channel)
    else:
        telegram_handle = channel

    # ── company_name ──────────────────────────────────────────────────────────
    if legal_match:
        company_name = f"{legal_match.group(1)} {legal_match.group(2).strip()}"
    elif telegram_handle != channel:
        company_name = telegram_handle.lstrip("@").replace("_", " ").title()
    else:
        first_line = text.split("\n")[0][:60].strip()
        company_name = first_line if first_line else telegram_handle.lstrip("@")

    # ── description ───────────────────────────────────────────────────────────
    description = _clean_text(text)
    if len(description) > DESCRIPTION_MAX_CHARS:
        description = description[:DESCRIPTION_MAX_CHARS] + "..."

    return Lead(
        company_name=company_name,
        telegram_handle=telegram_handle,
        description=description,
        source="telegram_channel",
    )


def _pick_handle(handles: list[str], channel: str) -> str:
    """Return the most likely company handle from a list, filtering noise tokens."""
    candidates = [h for h in handles if h.lower() not in _NOISE_HANDLES and len(h) >= 5]
    chosen = candidates[0] if candidates else (handles[0] if handles else channel.lstrip("@"))
    return f"@{chosen}" if not chosen.startswith("@") else chosen


def _clean_text(text: str) -> str:
    """Collapse excess whitespace and blank lines."""
    text = re.sub(r"\n{3,}", "\n\n", text)
    text = re.sub(r"[ \t]+", " ", text)
    return text.strip()


# ── Founder escalation ─────────────────────────────────────────────────────────

async def _alert_founder(
    client: TelegramClient,
    founder_chat_id: int,
    message: str,
) -> None:
    """Send Telegram notification to founder. Best-effort — never raises."""
    if not founder_chat_id:
        return
    try:
        await client.send_message(founder_chat_id, f"[SDR ALERT] {message}")
    except Exception as exc:
        logger.error("Failed to send founder alert: %s", exc)


# ── Customer config loader ────────────────────────────────────────────────────

async def _load_customer_config(customer_id: str) -> CustomerConfig:
    """
    Load CustomerConfig from PostgreSQL (target_channels) with env fallback
    for fields not yet in the DB (icp_description, language, etc.).

    target_channels come from DB so the operator can update them via the bot
    without redeploying. Other fields stay in env for now (v1 single-tenant).
    """
    db_channels: list[str] = []
    try:
        async with get_session_factory()() as session:
            db_channels = await get_customer_channels(session, customer_id)
    except Exception as exc:
        logger.warning("Could not load channels from DB, falling back to env: %s", exc)

    if not db_channels:
        # Fallback: read from env (useful for local dev without DB)
        db_channels = [
            ch.strip()
            for ch in os.environ.get("CUSTOMER_TARGET_CHANNELS", "@it_almaty,@saas_kz").split(",")
            if ch.strip()
        ]

    return CustomerConfig(
        customer_id=customer_id,
        icp_description=os.environ.get(
            "CUSTOMER_ICP_DESCRIPTION",
            "SaaS и IT компании в Алматы и Астане, 10-50 сотрудников, B2B",
        ),
        target_channels=db_channels,
        language=os.environ.get("CUSTOMER_LANGUAGE", "ru"),
        sender_account=os.environ.get("CUSTOMER_SENDER_ACCOUNT", ""),
        calendly_url=os.environ.get("CUSTOMER_CALENDLY_URL", ""),
    )
