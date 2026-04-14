"""
Data-access functions for Agent-Accountant.

All functions accept an AsyncSession and return domain objects.
Never import pipeline.py Lead here — repository works with raw dicts/models
to avoid circular imports.
"""
import logging
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import Account, Customer, Lead

logger = logging.getLogger(__name__)


# ── Customer ──────────────────────────────────────────────────────────────────

async def get_customer(session: AsyncSession, customer_id: str) -> Customer | None:
    result = await session.execute(
        select(Customer).where(Customer.customer_id == customer_id)
    )
    return result.scalar_one_or_none()


async def get_or_create_customer(session: AsyncSession, customer_id: str) -> Customer:
    """Return existing customer or create a blank one with the given ID."""
    customer = await get_customer(session, customer_id)
    if customer is None:
        customer = Customer(customer_id=customer_id)
        session.add(customer)
        await session.flush()
        logger.info("Created new customer customer_id=%s", customer_id)
    return customer


async def get_active_customers(session: AsyncSession) -> list[Customer]:
    """Return all active customers. Used by the scheduler on startup."""
    result = await session.execute(
        select(Customer).where(Customer.active.is_(True))
    )
    return list(result.scalars().all())


# ── Channels ──────────────────────────────────────────────────────────────────

async def get_customer_channels(session: AsyncSession, customer_id: str) -> list[str]:
    """Return the target_channels list for a customer. Empty list if not found."""
    customer = await get_customer(session, customer_id)
    if customer is None:
        return []
    return customer.target_channels or []


async def set_customer_channels(
    session: AsyncSession, customer_id: str, channels: list[str]
) -> None:
    """
    Overwrite the target_channels for a customer.
    Creates the customer record if it doesn't exist yet.
    Channels are normalised to @username format before saving.
    """
    normalised = [ch if ch.startswith("@") else f"@{ch}" for ch in channels if ch.strip()]

    # Upsert: insert if not exists, update target_channels if exists
    stmt = (
        pg_insert(Customer)
        .values(customer_id=customer_id, target_channels=normalised)
        .on_conflict_do_update(
            index_elements=["customer_id"],
            set_={"target_channels": normalised},
        )
    )
    await session.execute(stmt)
    await session.commit()
    logger.info(
        "set_customer_channels customer_id=%s count=%d", customer_id, len(normalised)
    )


# ── Accounts (Telethon sessions) ──────────────────────────────────────────────

async def get_session_string(session: AsyncSession, phone: str) -> str | None:
    """Return the Telethon StringSession for a phone number."""
    result = await session.execute(
        select(Account.session).where(Account.phone == phone)
    )
    return result.scalar_one_or_none()


async def upsert_session_string(
    session: AsyncSession, phone: str, session_str: str, customer_id: str | None = None
) -> None:
    """Save or update a Telethon StringSession for a phone number."""
    stmt = (
        pg_insert(Account)
        .values(phone=phone, session=session_str, customer_id=customer_id)
        .on_conflict_do_update(
            index_elements=["phone"],
            set_={"session": session_str},
        )
    )
    await session.execute(stmt)
    await session.commit()
    logger.info("upsert_session_string phone=%s", phone)


# ── Leads (deduplication) ─────────────────────────────────────────────────────

async def get_existing_handles(
    session: AsyncSession, customer_id: str, handles: list[str]
) -> set[str]:
    """
    Batch dedup query — returns the subset of *handles* already in the DB.
    Handles are lowercased for comparison.

    Example:
        existing = await get_existing_handles(session, cid, ["@alpha", "@beta"])
        new_leads = [l for l in candidates if l.telegram_handle.lower() not in existing]
    """
    if not handles:
        return set()
    lowered = [h.lower() for h in handles]
    result = await session.execute(
        select(Lead.telegram_handle).where(
            Lead.customer_id == customer_id,
            Lead.telegram_handle.in_(lowered),
        )
    )
    return {row[0].lower() for row in result.all()}


async def insert_leads(
    session: AsyncSession, customer_id: str, leads: list[dict[str, Any]]
) -> int:
    """
    Bulk-insert leads, ignoring duplicates (ON CONFLICT DO NOTHING).
    Each lead dict: {company_name, telegram_handle, description, source}.
    Returns the number of actually inserted rows.
    """
    if not leads:
        return 0

    rows = [
        {
            "customer_id": customer_id,
            "company_name": lead["company_name"],
            "telegram_handle": lead["telegram_handle"].lower(),
            "description": lead.get("description"),
            "source": lead.get("source", "telegram_channel"),
        }
        for lead in leads
    ]

    stmt = pg_insert(Lead).values(rows).on_conflict_do_nothing(
        constraint="uq_customer_lead"
    )
    result = await session.execute(stmt)
    await session.commit()
    inserted = result.rowcount
    logger.info(
        "insert_leads customer_id=%s attempted=%d inserted=%d",
        customer_id,
        len(leads),
        inserted,
    )
    return inserted
