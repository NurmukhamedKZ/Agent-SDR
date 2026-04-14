"""
Async SQLAlchemy session factory.

Usage:
    # On app startup (once):
    from app.db.session import init_db, create_tables
    init_db(database_url)
    await create_tables()

    # In handlers / agents:
    from app.db.session import get_session_factory
    async with get_session_factory()() as session:
        ...
"""
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.db.models import Base

_engine: AsyncEngine | None = None
_session_factory: async_sessionmaker[AsyncSession] | None = None


def _to_asyncpg_url(url: str) -> str:
    """Convert a standard postgres:// DSN to the asyncpg dialect URL."""
    url = url.replace("postgres://", "postgresql+asyncpg://")
    url = url.replace("postgresql://", "postgresql+asyncpg://")
    return url


def init_db(database_url: str) -> None:
    """Initialize the engine and session factory. Call once at process startup."""
    global _engine, _session_factory
    _engine = create_async_engine(
        _to_asyncpg_url(database_url),
        echo=False,
        pool_size=5,
        max_overflow=10,
    )
    _session_factory = async_sessionmaker(
        _engine, class_=AsyncSession, expire_on_commit=False
    )


async def create_tables() -> None:
    """Create all tables that don't yet exist. Idempotent (CREATE IF NOT EXISTS)."""
    if _engine is None:
        raise RuntimeError("DB not initialized. Call init_db(database_url) first.")
    async with _engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


def get_session_factory() -> async_sessionmaker[AsyncSession]:
    """Return the session factory. Raises if init_db() was not called."""
    if _session_factory is None:
        raise RuntimeError("DB not initialized. Call init_db(database_url) first.")
    return _session_factory
