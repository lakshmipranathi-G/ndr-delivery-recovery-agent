"""
Tests for the new POST /api/dashboard/conversations/{id}/messages endpoint.
Added to support the customer portal (no EVAL_MODE requirement).
"""
from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, patch

import pytest

from app.models.db_models import Conversation, ConversationStatus, Message


# ── Helper ────────────────────────────────────────────────────────────────────

async def _make_conv(db, awb="DASH_AWB"):
    conv = Conversation(
        id=uuid.uuid4().hex,
        awb=awb,
        status=ConversationStatus.OPEN,
        ndr_snapshot={"awb": awb, "reason_code": "CUSTOMER_NOT_REACHABLE",
                      "payment_mode": "COD", "customer": {"name": "X"},
                      "address": {"city": "Mumbai", "line1": "1 St", "pincode": "400001"},
                      "items": [], "attempt_no": 1},
    )
    db.add(conv)
    db.add(Message(conversation_id=conv.id, role="agent", text="Hi, your delivery failed."))
    await db.commit()
    return conv


# ── 1. 404 for unknown conversation ───────────────────────────────────────────

@pytest.mark.asyncio
async def test_messages_endpoint_404_unknown(client):
    resp = await client.post(
        "/api/dashboard/conversations/doesnotexist/messages",
        json={"text": "hello"},
    )
    assert resp.status_code == 404


# ── 2. 422 for missing text body ─────────────────────────────────────────────

@pytest.mark.asyncio
async def test_messages_endpoint_422_empty_text(client, db_session):
    conv = await _make_conv(db_session)
    resp = await client.post(
        f"/api/dashboard/conversations/{conv.id}/messages",
        json={"text": "   "},
    )
    assert resp.status_code == 422


# ── 3. Returns AI reply ───────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_messages_endpoint_returns_reply(client, db_session):
    conv = await _make_conv(db_session)

    with patch("app.services.agent.process_turn",
               AsyncMock(return_value="We'll reattempt delivery tomorrow.")), \
         patch("app.services.tms_client.TMSClient") as mock_tms_cls:
        # Make TMSClient work as async context manager
        mock_tms_cls.return_value.__aenter__ = AsyncMock(return_value=AsyncMock())
        mock_tms_cls.return_value.__aexit__ = AsyncMock(return_value=False)

        resp = await client.post(
            f"/api/dashboard/conversations/{conv.id}/messages",
            json={"text": "When will it be delivered?"},
        )

    assert resp.status_code == 200
    data = resp.json()
    assert data["messages"][0]["text"] == "We'll reattempt delivery tomorrow."


# ── 4. Returns empty messages list when conversation ended (opted-out) ────────

@pytest.mark.asyncio
async def test_messages_endpoint_empty_on_opted_out(client, db_session):
    conv = await _make_conv(db_session)

    with patch("app.services.agent.process_turn",
               AsyncMock(return_value="")), \
         patch("app.services.tms_client.TMSClient") as mock_tms_cls:
        mock_tms_cls.return_value.__aenter__ = AsyncMock(return_value=AsyncMock())
        mock_tms_cls.return_value.__aexit__ = AsyncMock(return_value=False)

        resp = await client.post(
            f"/api/dashboard/conversations/{conv.id}/messages",
            json={"text": "STOP"},
        )

    assert resp.status_code == 200
    assert resp.json() == {"messages": []}
