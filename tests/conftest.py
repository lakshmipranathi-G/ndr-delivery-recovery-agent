"""Shared fixtures for all tests."""

from __future__ import annotations

import asyncio
import os
from typing import AsyncGenerator
from unittest.mock import AsyncMock, MagicMock

import pytest
import pytest_asyncio
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

# Point to in-memory SQLite for tests
os.environ.setdefault("DATABASE_URL", "sqlite+aiosqlite:///:memory:")
os.environ.setdefault("TMS_API_KEY", "test-key-00000000")
os.environ.setdefault("GEMINI_API_KEY", "test-gemini-key")
os.environ.setdefault("EVAL_MODE", "true")

from app.core.database import Base, get_db
from app.main import create_app
from app.models.db_models import Conversation, ConversationStatus, Message


# ---------------------------------------------------------------------------
# In-memory database per test
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture
async def db_engine():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:", echo=False)
    async with engine.begin() as conn:
        from app.models import db_models  # noqa
        await conn.run_sync(Base.metadata.create_all)
    yield engine
    await engine.dispose()


@pytest_asyncio.fixture
async def db_session(db_engine) -> AsyncGenerator[AsyncSession, None]:
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as session:
        yield session


# ---------------------------------------------------------------------------
# FastAPI test client with overridden DB
# ---------------------------------------------------------------------------

@pytest_asyncio.fixture
async def test_app(db_engine):
    app = create_app()
    factory = async_sessionmaker(db_engine, expire_on_commit=False)

    async def override_db():
        async with factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_db
    return app


@pytest_asyncio.fixture
async def client(test_app) -> AsyncGenerator[AsyncClient, None]:
    from httpx import ASGITransport
    async with AsyncClient(
        transport=ASGITransport(app=test_app), base_url="http://test"
    ) as ac:
        yield ac


# ---------------------------------------------------------------------------
# Shared mock NDR and shipment payloads
# ---------------------------------------------------------------------------

MOCK_NDR = {
    "ndr_id": "NDR001",
    "awb": "TESTAWB001",
    "brand": "TestBrand",
    "reason_code": "CUSTOMER_NOT_REACHABLE",
    "courier_remark": "No answer",
    "attempt_no": 1,
    "payment_mode": "COD",
    "cod_amount": 499,
    "customer": {"name": "Test User", "phone": "9999999999", "preferred_language": "en"},
    "address": {"line1": "123 Test St", "city": "Mumbai", "pincode": "400001"},
    "items": [{"sku": "SKU001", "name": "T-shirt", "qty": 1}],
}

MOCK_SHIPMENT = {
    "awb": "TESTAWB001",
    "status": "ndr",
    "payment_mode": "COD",
    "brand": "TestBrand",
    "customer": {"name": "Test User"},
    "address": {"line1": "123 Test St", "city": "Mumbai", "pincode": "400001"},
    "items": [{"sku": "SKU001", "name": "T-shirt", "qty": 1}],
    "timeline": [],
}


# ---------------------------------------------------------------------------
# Mock TMS client
# ---------------------------------------------------------------------------

@pytest.fixture
def mock_tms():
    tms = AsyncMock()
    tms.__aenter__ = AsyncMock(return_value=tms)
    tms.__aexit__ = AsyncMock(return_value=False)
    tms.get_ndr_by_awb = AsyncMock(return_value=MOCK_NDR)
    tms.get_shipment = AsyncMock(return_value=MOCK_SHIPMENT)
    tms.check_pincode = AsyncMock(return_value=True)
    tms.reschedule_reattempt = AsyncMock(return_value={"status": "scheduled"})
    tms.update_address = AsyncMock(return_value={"status": "updated"})
    tms.switch_to_prepaid = AsyncMock(return_value={"status": "updated"})
    tms.mark_rto = AsyncMock(return_value={"status": "rto"})
    tms.opt_out = AsyncMock(return_value={"status": "opted_out"})
    return tms


# ---------------------------------------------------------------------------
# Mock LLM responses
# ---------------------------------------------------------------------------

def make_llm_turn(intent: str, reply: str, **kwargs):
    from app.models.schemas import LLMTurn, Intent
    return LLMTurn(intent=Intent(intent), reply=reply, **kwargs)
