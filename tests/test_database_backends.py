"""
Database backend tests.

Covers:
  1. DATABASE_URL scheme normalization in Settings (SQLite default preserved,
     postgres/postgresql/psycopg2 spellings forced to postgresql+asyncpg).
  2. Engine dialect resolution for both backends without needing a live PG
     server (engine construction performs no I/O).
  3. Optional live-PostgreSQL integration — runs ONLY when TEST_DATABASE_URL
     is provided (e.g. a Neon connection string). Verifies create_all,
     relationships, Enums, JSON columns, tz-aware timestamps and queries on
     PostgreSQL; skipped otherwise so the default suite stays SQLite-only.
"""
from __future__ import annotations

import datetime
import os
import uuid

import pytest

from app.core.config import Settings


# ── 1. URL normalization ──────────────────────────────────────────────────────

def _settings(url) -> Settings:
    # kwargs take precedence over env/.env; _env_file=None keeps tests hermetic
    return Settings(_env_file=None, database_url=url)


def test_default_url_is_async_sqlite():
    assert _settings("").database_url == "sqlite+aiosqlite:///./dellivery.db"


def test_plain_sqlite_scheme_gets_async_driver():
    # This is the exact footgun .env.example used to contain.
    assert _settings("sqlite:///./dellivery.db").database_url == \
        "sqlite+aiosqlite:///./dellivery.db"


def test_postgres_scheme_variants_force_asyncpg():
    # Neon/Render hand out sslmode=require; the normalizer converts it to
    # ssl=require (asyncpg's native TLS kwarg) and rewrites the scheme.
    cred = "user:secret@ep-x.aws-neon.tech/dbname"
    ssl_param = "?sslmode=require"
    expected_cred = f"postgresql+asyncpg://{cred}?ssl=require"
    assert _settings(f"postgres://{cred}{ssl_param}").database_url == expected_cred
    assert _settings(f"postgresql://{cred}{ssl_param}").database_url == expected_cred
    assert _settings(f"postgresql+psycopg2://{cred}{ssl_param}").database_url == expected_cred
    assert _settings(f"postgresql+psycopg://{cred}{ssl_param}").database_url == expected_cred
    # Without a sslmode param the credential part still rewrites correctly.
    plain = f"postgresql+asyncpg://{cred}"
    assert _settings(f"postgres://{cred}").database_url == plain


def test_explicit_async_urls_pass_through_untouched():
    # Already-normalized asyncpg URLs without libpq params are left as-is.
    pg_no_params = "postgresql+asyncpg://u:p@h/db"
    lite = "sqlite+aiosqlite:///:memory:"
    assert _settings(pg_no_params).database_url == pg_no_params
    assert _settings(lite).database_url == lite
    # asyncpg's own ssl= parameter is not touched.
    pg_ssl = "postgresql+asyncpg://u:p@h/db?ssl=require"
    assert _settings(pg_ssl).database_url == pg_ssl


def test_neon_libpq_only_params_are_stripped_for_asyncpg():
    # Neon URLs commonly append channel_binding/gssencmode; asyncpg rejects them.
    # sslmode=require is translated to ssl=require (asyncpg's native kwarg).
    url = ("postgresql+asyncpg://u:p@h/db"
           "?sslmode=require&channel_binding=require&gssencmode=disable")
    assert _settings(url).database_url == \
        "postgresql+asyncpg://u:p@h/db?ssl=require"
    # The raw provider spellings get the same cleanup after scheme rewrite.
    raw = "postgres://u:p@h/db?channel_binding=require&sslmode=require"
    assert _settings(raw).database_url == \
        "postgresql+asyncpg://u:p@h/db?ssl=require"
    # sslmode=disable / prefer should be dropped entirely (not translated)
    no_ssl = "postgres://u:p@h/db?sslmode=disable"
    assert _settings(no_ssl).database_url == "postgresql+asyncpg://u:p@h/db"


# ── 2. Dialect resolution (no network I/O) ───────────────────────────────────

@pytest.mark.asyncio
async def test_engine_dialects_resolve_for_both_backends():
    from sqlalchemy.ext.asyncio import create_async_engine

    sqlite_engine = create_async_engine(
        _settings("sqlite+aiosqlite:///:memory:").database_url)
    assert sqlite_engine.dialect.name == "sqlite"
    await sqlite_engine.dispose()

    pg_engine = create_async_engine(
        _settings("postgresql://u:p@h/db?sslmode=require").database_url,
        pool_pre_ping=True)
    assert pg_engine.dialect.name == "postgresql"
    await pg_engine.dispose()


def test_app_engine_kwargs_are_dialect_aware():
    from app.core.database import _engine_kwargs
    assert _engine_kwargs("sqlite+aiosqlite:///./dellivery.db") == {}
    assert _engine_kwargs("postgresql+asyncpg://u:p@h/db") == {"pool_pre_ping": True}
    assert _engine_kwargs("postgres://u:p@h/db") == {"pool_pre_ping": True}


# ── 3. Optional live PostgreSQL round-trip ───────────────────────────────────

LIVE_PG = os.environ.get("TEST_DATABASE_URL")  # e.g. postgresql://…?sslmode=require


@pytest.mark.skipif(not LIVE_PG, reason="TEST_DATABASE_URL not set — live PG round-trip skipped")
@pytest.mark.asyncio
async def test_postgres_full_model_roundtrip():
    """
    Exercises the whole model layer against real PostgreSQL:
    create_all → insert every table → relationships, Enums, JSON columns,
    tz-aware server defaults → query back → drop_all cleanup.
    """
    from sqlalchemy import select
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

    from app.core.database import Base
    from app.models import db_models  # noqa: F401 — registers metadata
    from app.models.db_models import (
        ActionRecord,
        ActionStatus,
        BrandConfig,
        Conversation,
        ConversationStatus,
        Message,
        OutboundCallQueue,
        OutboundCallStatus,
    )

    url = Settings(_env_file=None, database_url=LIVE_PG).database_url
    engine = create_async_engine(url, pool_pre_ping=True)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    suffix = uuid.uuid4().hex[:8]
    cid = uuid.uuid4().hex
    awb = f"PGTEST-{suffix}"

    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)

        async with factory() as db:
            conv = Conversation(
                id=cid, awb=awb, brand="PgBrand",
                reason_code="CUSTOMER_NOT_REACHABLE", language="en",
                status=ConversationStatus.OPEN,
                ndr_snapshot={"awb": awb, "items": [{"name": "x", "qty": 1}],
                             "customer": {"name": "Pg Tester"}},
            )
            db.add(conv)
            db.add(Message(conversation_id=cid, role="agent", text="opening"))
            db.add(ActionRecord(
                conversation_id=cid, action_type="reattempt",
                status=ActionStatus.SUCCESS,
                payload={"date": "2026-12-30", "slot": "morning"},
                tms_response={"status": "scheduled"},
            ))
            db.add(BrandConfig(
                brand_name=f"pgbrand-{suffix}", agent_name="Pg Agent",
                tone="professional", allowed_languages="en,ta",
                allowed_actions=["reattempt", "prepaid"],
                restricted_actions=["rto"], active=True,
            ))
            now = datetime.datetime.now(datetime.timezone.utc)
            db.add(OutboundCallQueue(
                conversation_id=cid, awb=awb, language="en",
                status=OutboundCallStatus.PENDING,
                first_message_at=now, eligible_after=now + datetime.timedelta(hours=12),
            ))
            await db.commit()

        async with factory() as db:
            loaded = (await db.execute(
                select(Conversation)
                .where(Conversation.id == cid)
            )).scalar_one()

            assert loaded.awb == awb
            assert loaded.status == ConversationStatus.OPEN          # Enum round-trip
            assert loaded.ndr_snapshot["items"][0]["name"] == "x"    # JSON round-trip
            assert len(loaded.messages) == 1 and loaded.messages[0].role == "agent"
            assert loaded.messages[0].created_at.tzinfo is not None  # timestamptz aware
            assert loaded.actions[0].status == ActionStatus.SUCCESS
            assert loaded.actions[0].payload["slot"] == "morning"

            q = (await db.execute(
                select(OutboundCallQueue)
                .where(OutboundCallQueue.conversation_id == cid)
            )).scalar_one()
            assert q.status == OutboundCallStatus.PENDING
            assert q.first_message_at.tzinfo is not None
            assert q.eligible_after > q.first_message_at            # 12h timer intact

            brand = (await db.execute(
                select(BrandConfig)
                .where(BrandConfig.brand_name == f"pgbrand-{suffix}")
            )).scalar_one()
            assert brand.allowed_actions == ["reattempt", "prepaid"]
    finally:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.drop_all)
        await engine.dispose()
