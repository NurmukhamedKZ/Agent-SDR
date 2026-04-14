"""
SQLAlchemy async models for Agent-Accountant.

Tables:
    customers  — per-customer config, including target_channels list
    accounts   — Telethon StringSession per phone number
    leads      — discovered leads (used for deduplication across runs)
"""
import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    ARRAY,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    pass


class Customer(Base):
    """Per-customer SDR configuration."""

    __tablename__ = "customers"

    customer_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
    )
    icp_description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # Stored as PostgreSQL text array: {"@it_almaty", "@saas_kz"}
    target_channels: Mapped[list[str]] = mapped_column(
        ARRAY(String), nullable=False, default=list
    )
    language: Mapped[str] = mapped_column(String(10), nullable=False, default="ru")
    sender_account: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    calendly_url: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Account(Base):
    """Telethon StringSession per phone number. Survives Railway restarts via PostgreSQL."""

    __tablename__ = "accounts"

    phone: Mapped[str] = mapped_column(String(30), primary_key=True)
    session: Mapped[str] = mapped_column(Text, nullable=False)
    customer_id: Mapped[Optional[str]] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("customers.customer_id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class Lead(Base):
    """Discovered lead. Unique per (customer_id, telegram_handle) — used for dedup."""

    __tablename__ = "leads"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    customer_id: Mapped[str] = mapped_column(
        UUID(as_uuid=False),
        ForeignKey("customers.customer_id", ondelete="CASCADE"),
        nullable=False,
    )
    company_name: Mapped[str] = mapped_column(Text, nullable=False)
    telegram_handle: Mapped[str] = mapped_column(String(100), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    source: Mapped[str] = mapped_column(
        String(50), nullable=False, default="telegram_channel"
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )

    __table_args__ = (
        UniqueConstraint("customer_id", "telegram_handle", name="uq_customer_lead"),
    )
