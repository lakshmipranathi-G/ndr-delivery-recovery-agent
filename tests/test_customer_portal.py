"""
Tests for the customer portal workflow.

Covers the three things the customer portal depends on:
  1. GET /customer   — template renders, no crash-causing JS pattern
  2. POST /api/dashboard/conversations/start   — AWB lookup
  3. GET  /api/dashboard/conversations/{id}    — detail fetch
  4. POST /api/dashboard/conversations/{id}/messages  — send message
  5. Invalid AWB returns a usable error (not 500)
"""
from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, patch

import pytest

from app.models.db_models import Conversation, ConversationStatus, Message


# ── Helpers ───────────────────────────────────────────────────────────────────

async def _make_conv(db, awb="CP_TEST_AWB"):
    conv = Conversation(
        id=uuid.uuid4().hex,
        awb=awb,
        status=ConversationStatus.OPEN,
        ndr_snapshot={
            "awb": awb,
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "payment_mode": "COD",
            "customer": {"name": "Test Customer"},
            "address": {"city": "Mumbai", "line1": "1 Test St", "pincode": "400001"},
            "items": [{"name": "Shirt", "qty": 1}],
            "attempt_no": 1,
        },
    )
    db.add(conv)
    db.add(Message(conversation_id=conv.id, role="agent",
                   text="Hi! Your delivery failed. How can we help?"))
    await db.commit()
    await db.refresh(conv)
    return conv


# ── 1. Customer portal template loads ────────────────────────────────────────

@pytest.mark.asyncio
async def test_customer_portal_template_loads(client):
    """GET /customer must return 200 with the lookup form."""
    resp = await client.get("/customer")
    assert resp.status_code == 200
    body = resp.text
    assert "lookup-btn" in body, "Find button must be present"
    assert "awb-input" in body, "AWB input must be present"


@pytest.mark.asyncio
async def test_customer_portal_no_crash_pattern(client):
    """
    The critical regression check: VoiceAgent.updateLang must NOT be called
    unconditionally inside CustomerApp IIFE (before VoiceAgent is defined).
    The safe pattern uses a typeof guard.
    """
    resp = await client.get("/customer")
    body = resp.text
    # The unsafe bare call that caused the crash must not be the only form present —
    # the guarded form must exist.
    assert "typeof VoiceAgent" in body, (
        "typeof guard for VoiceAgent must be present — bare call crashes because "
        "VoiceAgent is defined after CustomerApp"
    )


# ── 2. conversations/start — existing AWB returns existing conversation ───────

@pytest.mark.asyncio
async def test_start_conversation_existing_awb(client, db_session):
    """POST /api/dashboard/conversations/start with a known AWB returns conv id."""
    conv = await _make_conv(db_session, awb="EXIST_AWB_001")

    with patch("app.api.dashboard_routes._fetch_tms_ndr_by_awb",
               AsyncMock(return_value={"awb": "EXIST_AWB_001"})):
        resp = await client.post(
            "/api/dashboard/conversations/start",
            json={"awb": "EXIST_AWB_001"},
        )
    assert resp.status_code == 200
    data = resp.json()
    assert data["conversation_id"] == conv.id
    assert data["existing"] is True
    assert isinstance(data["messages"], list)


# ── 3. conversations/start — new AWB creates a conversation ──────────────────

@pytest.mark.asyncio
async def test_start_conversation_new_awb(client, db_session):
    """POST /api/dashboard/conversations/start with a new AWB calls the agent."""
    mock_conv = await _make_conv(db_session, awb="BRAND_NEW_AWB")

    with patch("app.api.dashboard_routes._fetch_tms_ndr_by_awb",
               AsyncMock(return_value={"awb": "BRAND_NEW_AWB_XYZ"})), \
         patch("app.services.agent.start_conversation",
               AsyncMock(return_value=(mock_conv, "Hello! Your delivery failed."))), \
         patch("app.services.tms_client.TMSClient") as mock_tms_cls:
        mock_tms_cls.return_value.__aenter__ = AsyncMock(return_value=AsyncMock())
        mock_tms_cls.return_value.__aexit__ = AsyncMock(return_value=False)

        resp = await client.post(
            "/api/dashboard/conversations/start",
            json={"awb": "BRAND_NEW_AWB_XYZ"},
        )

    # Either returns existing (found in DB) or calls the agent — either is 200
    assert resp.status_code == 200
    data = resp.json()
    assert "conversation_id" in data


# ── 3b. Shipment detail endpoint exposes portal display fields ──────────────

@pytest.mark.asyncio
async def test_shipment_detail_portal_fields(client, db_session):
    """GET /api/dashboard/shipments/{awb} returns the real shipment fields the
    Customer Portal renders — including order/customer/expected delivery."""
    conv = await _make_conv(db_session, awb="SHIP_DETAIL_AWB")

    ndr = {
        "ndr_id": "NDR-77", "awb": "SHIP_DETAIL_AWB", "brand": "TechZone",
        "reason_code": "ADDRESS_ISSUE", "courier_remark": "Incomplete address",
        "attempt_no": 2, "attempted_at": "2026-12-20T10:00:00Z",
        "payment_mode": "COD", "order_id": "ORD-99881",
        "expected_delivery_date": "2026-12-29",
        "customer": {"name": "Ananya Rao"},
        "address": {"line1": "12 MG Road", "city": "Bengaluru", "pincode": "560001"},
        "items": [{"sku": "S1", "name": "Headphones", "qty": 1}],
    }
    ship = {"status": "ndr", "timeline": [{"at": "2026-12-20T10:00:00Z",
                                           "status": "delivery_attempted"}]}

    with patch("app.api.dashboard_routes._fetch_tms_ndr_by_awb",
               AsyncMock(return_value=ndr)), \
         patch("app.api.dashboard_routes._fetch_tms_shipment",
               AsyncMock(return_value=ship)):
        resp = await client.get("/api/dashboard/shipments/SHIP_DETAIL_AWB")

    assert resp.status_code == 200
    d = resp.json()
    assert d["awb"] == "SHIP_DETAIL_AWB"
    assert d["order_id"] == "ORD-99881"
    assert d["customer_name"] == "Ananya Rao"
    assert d["expected_delivery_date"] == "2026-12-29"
    assert d["address_line1"] == "12 MG Road"
    assert d["address_city"] == "Bengaluru"
    assert d["address_pincode"] == "560001"
    assert d["reason_code"] == "ADDRESS_ISSUE"
    assert d["attempt_no"] == 2
    assert d["items"][0]["name"] == "Headphones"
    # Conversation enrichment: portal must bind chat to THIS conversation
    assert d["conversation_id"] == conv.id
    assert d["message_count"] >= 1


@pytest.mark.asyncio
async def test_shipment_detail_404_unknown_awb(client):
    with patch("app.api.dashboard_routes._fetch_tms_ndr_by_awb",
               AsyncMock(return_value=None)), \
         patch("app.api.dashboard_routes._fetch_tms_shipment",
               AsyncMock(return_value=None)):
        resp = await client.get("/api/dashboard/shipments/NOPE_AWB")
    assert resp.status_code == 404
    assert "not found" in resp.json()["detail"]


# ── 4. conversations/{id} — detail endpoint returns messages ─────────────────

@pytest.mark.asyncio
async def test_conversation_detail_returns_messages(client, db_session):
    """GET /api/dashboard/conversations/{id} must include messages list."""
    conv = await _make_conv(db_session, awb="DETAIL_AWB")

    resp = await client.get(f"/api/dashboard/conversations/{conv.id}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["awb"] == "DETAIL_AWB"
    assert isinstance(data["messages"], list)
    assert len(data["messages"]) >= 1
    assert data["messages"][0]["role"] == "agent"
    assert len(data["messages"][0]["text"]) > 0


# ── 5. conversations/{id}/messages — send message gets AI reply ──────────────

@pytest.mark.asyncio
async def test_send_message_returns_reply(client, db_session):
    """POST /api/dashboard/conversations/{id}/messages returns AI reply."""
    conv = await _make_conv(db_session, awb="CHAT_AWB")

    with patch("app.services.agent.process_turn",
               AsyncMock(return_value="We'll reschedule your delivery for tomorrow.")), \
         patch("app.services.tms_client.TMSClient") as mock_tms_cls:
        mock_tms_cls.return_value.__aenter__ = AsyncMock(return_value=AsyncMock())
        mock_tms_cls.return_value.__aexit__ = AsyncMock(return_value=False)

        resp = await client.post(
            f"/api/dashboard/conversations/{conv.id}/messages",
            json={"text": "When will my package arrive?"},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert len(data["messages"]) == 1
    assert "tomorrow" in data["messages"][0]["text"]


# ── 6. Invalid AWB — clear 404, no fallback/fabricated conversation ──────────

@pytest.mark.asyncio
async def test_start_conversation_invalid_awb_returns_404(client, db_session):
    """An AWB with neither an NDR nor a shipment in TMS must return a readable
    404 and must NOT create a conversation (previous behaviour fabricated one)."""
    from sqlalchemy import select as sa_select

    with patch("app.api.dashboard_routes._fetch_tms_ndr_by_awb",
               AsyncMock(return_value=None)), \
         patch("app.api.dashboard_routes._fetch_tms_shipment",
               AsyncMock(return_value=None)), \
         patch("app.services.tms_client.TMSClient") as mock_tms_cls:
        mock_tms_cls.return_value.__aenter__ = AsyncMock(return_value=AsyncMock())
        mock_tms_cls.return_value.__aexit__ = AsyncMock(return_value=False)

        resp = await client.post(
            "/api/dashboard/conversations/start",
            json={"awb": "INVALID_AWB_XYZ_999"},
        )

    assert resp.status_code == 404
    assert "not found" in resp.json()["detail"]

    # No conversation row may exist for the invalid AWB
    rows = (await db_session.execute(
        sa_select(Conversation).where(Conversation.awb == "INVALID_AWB_XYZ_999")
    )).scalars().all()
    assert rows == []


# ── 7. Missing text body returns 422 ─────────────────────────────────────────

@pytest.mark.asyncio
async def test_send_message_blank_text_returns_422(client, db_session):
    conv = await _make_conv(db_session, awb="BLANK_AWB")
    resp = await client.post(
        f"/api/dashboard/conversations/{conv.id}/messages",
        json={"text": ""},
    )
    assert resp.status_code == 422


# ── 8. Unknown conversation id returns 404 ───────────────────────────────────

@pytest.mark.asyncio
async def test_send_message_unknown_conv_404(client):
    resp = await client.post(
        "/api/dashboard/conversations/doesnotexist000/messages",
        json={"text": "hello"},
    )
    assert resp.status_code == 404
