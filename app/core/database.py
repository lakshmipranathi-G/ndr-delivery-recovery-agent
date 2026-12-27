"""Async database setup (SQLAlchemy 2.0).

Supports two backends from the single `DATABASE_URL` setting:

  * SQLite (local development, default): sqlite+aiosqlite:///./dellivery.db
  * PostgreSQL (Render free tier + Neon): postgresql+asyncpg://…?sslmode=require

The URL scheme is normalized in app.core.config so plain `sqlite://`,
`postgres://` and `postgresql://` spellings are also accepted.
Models, relationships and every query in the app are dialect-portable:
DateTime(timezone=True), typed JSON columns, native-safe Enums and explicit
String lengths behave identically on both backends.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase

from app.core.config import settings


def _engine_kwargs(url: str) -> dict:
    """Dialect-aware engine options. SQLite stays byte-identical to the
    previous behaviour; PostgreSQL adds connection-liveness checks that
    matter on pooled serverless databases (Neon)."""
    if url.startswith(("postgresql+asyncpg://", "postgres://", "postgresql://")):
        return {"pool_pre_ping": True}
    return {}


engine = create_async_engine(settings.database_url, echo=False, **_engine_kwargs(settings.database_url))
AsyncSessionLocal = async_sessionmaker(engine, expire_on_commit=False)

# Exposed for scripts (seed_demo) and diagnostics: "sqlite" | "postgresql"
DB_DIALECT = engine.dialect.name


class Base(DeclarativeBase):
    pass


async def get_db() -> AsyncSession:  # FastAPI dependency
    async with AsyncSessionLocal() as session:
        yield session


async def init_db() -> None:
    """Create all tables on startup (portable across SQLite and PostgreSQL)."""
    async with engine.begin() as conn:
        from app.models import db_models  # noqa: F401 — registers metadata
        await conn.run_sync(Base.metadata.create_all)
