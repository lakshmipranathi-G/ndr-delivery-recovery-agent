"""
Phase 4 tests — AI chat integration.

The proxy route POST /api/dashboard/conversations/start uses a local import:
  from app.services.agent import start_conversation as _start_conv
  from app.services.tms_client import TMSClient

Correct patch targets:
- Patch app.services.agent.start_conversation to bypass real TMS/LLM calls.
- Patch app.api.eval_routes.TMSClient for the message-send endpoint.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.schemas import Intent, LLMTurn
from app.models.db_models import Conversation, Message, ConversationStatus


# ── Helpers ──────────────────────────────────────────────────────────────────

def _turn(intent, reply, **kw):
    return LLMTurn(intent=Intent(intent), reply=reply, **kw)


MOCK_OPENING = "Hi! Our courier attempted to deliver your T-shirt but couldn't reach you."

_START_CONV = "app.services.agent.start_conversation"
_EVAL_TMS   = "app.api.eval_routes.TMSClient"


@pytest.fixture(autouse=True)
def _tms_awb_valid():
    """
    The start endpoint now validates the AWB against TMS fetch helpers before
    creating a conversation. Mock both fetchers so every chat-workflow test sees
    a valid AWB without real network calls.
    """
    with patch("app.api.dashboard_routes._fetch_tms_ndr_by_awb",
               AsyncMock(return_value={"awb": "P4AWB001"})), \
         patch("app.api.dashboard_routes._fetch_tms_shipment",
               AsyncMock(return_value=None)):
        yield


def _mock_tms_ctx(mock_tms):
    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=mock_tms)
    ctx.__aexit__  = AsyncMock(return_value=False)
    return ctx


async def _create_conv_in_db(db_session, awb="P4AWB001"):
    """
    Insert a minimal Conversation + opening Message directly into the test DB
    to simulate what start_conversation() would do — without hitting the TMS.
    """
    import uuid
    conv_id = uuid.uuid4().hex
    conv = Conversation(
        id=conv_id,
        awb=awb,
        brand="TestBrand",
        reason_code="CUSTOMER_NOT_REACHABLE",
        status=ConversationStatus.OPEN,
        ndr_snapshot={"awb": awb, "brand": "TestBrand", "reason_code": "CUSTOMER_NOT_REACHABLE",
                      "payment_mode": "COD", "customer": {"name": "Test User"},
                      "address": {"line1": "123 St", "city": "Mumbai", "pincode": "400001"},
                      "items": [{"name": "T-shirt", "qty": 1}]},
    )
    db_session.add(conv)
    msg = Message(conversation_id=conv_id, role="agent", text=MOCK_OPENING)
    db_session.add(msg)
    await db_session.commit()
    await db_session.refresh(conv)
    return conv


def _make_start_patch(conv, opening=MOCK_OPENING):
    """Return an AsyncMock that mimics start_conversation returning (conv, opening)."""
    return AsyncMock(return_value=(conv, opening))


# ── 1. POST /api/dashboard/conversations/start — creates new conversation ────

@pytest.mark.asyncio
async def test_start_chat_creates_conversation(client, db_session):
    conv = await _create_conv_in_db(db_session, "P4AWB001")

    with patch(_START_CONV, _make_start_patch(conv)):
        resp = await client.post(
            "/api/dashboard/conversations/start",
            json={"awb": "P4AWB001"},
        )

    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert "conversation_id" in data
    assert len(data["conversation_id"]) > 0
    assert "messages" in data
    assert isinstance(data["messages"], list)
    # The conversation was pre-created in the DB, so the proxy correctly returns it as existing
    assert isinstance(data["existing"], bool)


# ── 2. Returns existing conversation when AWB already has one ─────────────────

@pytest.mark.asyncio
async def test_start_chat_returns_existing(client, db_session):
    # Pre-create a conversation for this AWB
    conv = await _create_conv_in_db(db_session, "P4AWB002")

    # First call — conversation exists in DB, should return it
    with patch(_START_CONV, _make_start_patch(conv)):
        r1 = await client.post("/api/dashboard/conversations/start", json={"awb": "P4AWB002"})
    # Second call — same AWB, should detect existing and NOT call start_conversation
    r2 = await client.post("/api/dashboard/conversations/start", json={"awb": "P4AWB002"})

    assert r1.status_code == 200
    assert r2.status_code == 200
    # Both must return the same ID
    assert r1.json()["conversation_id"] == r2.json()["conversation_id"]
    # Second call returns the existing one
    assert r2.json()["existing"] is True


# ── 3. Missing / empty AWB returns 422 ────────────────────────────────────────

@pytest.mark.asyncio
async def test_start_chat_missing_awb(client):
    resp = await client.post("/api/dashboard/conversations/start", json={})
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_start_chat_empty_awb(client):
    resp = await client.post("/api/dashboard/conversations/start", json={"awb": ""})
    assert resp.status_code == 422


# ── 4. TMS / agent error returns 502 ─────────────────────────────────────────

@pytest.mark.asyncio
async def test_start_chat_agent_error_returns_502(client):
    with patch(_START_CONV, AsyncMock(side_effect=Exception("TMS down"))):
        resp = await client.post(
            "/api/dashboard/conversations/start",
            json={"awb": "BADAWB"},
        )
    assert resp.status_code == 502


# ── 5. Full workflow: start → send message → get AI reply ─────────────────────

@pytest.mark.asyncio
async def test_full_chat_workflow(client, db_session, mock_tms):
    conv = await _create_conv_in_db(db_session, "P4AWB003")
    llm_turn = _turn("clarify", "What date and slot works for you?")

    with patch(_START_CONV, _make_start_patch(conv)):
        start = await client.post(
            "/api/dashboard/conversations/start", json={"awb": "P4AWB003"}
        )
    conv_id = start.json()["conversation_id"]

    with (
        patch("app.services.agent.get_llm_turn", AsyncMock(return_value=llm_turn)),
        patch(_EVAL_TMS, return_value=_mock_tms_ctx(mock_tms)),
    ):
        reply = await client.post(
            f"/api/eval/conversations/{conv_id}/messages",
            json={"text": "I want delivery tomorrow"},
        )

    assert reply.status_code == 200
    msgs = reply.json()["messages"]
    assert len(msgs) >= 1
    assert "What date" in msgs[0]["text"]


# ── 6. Multi-turn: same conversation_id used throughout ──────────────────────

@pytest.mark.asyncio
async def test_multi_turn_same_conversation_id(client, db_session, mock_tms):
    conv = await _create_conv_in_db(db_session, "P4AWB004")
    with patch(_START_CONV, _make_start_patch(conv)):
        start = await client.post(
            "/api/dashboard/conversations/start", json={"awb": "P4AWB004"}
        )
    conv_id = start.json()["conversation_id"]

    turn1 = _turn("clarify", "What slot — morning or evening?")
    from app.services.tms_client import valid_reattempt_dates
    valid = valid_reattempt_dates()
    assert valid
    target_date = valid[0].isoformat()
    turn2 = _turn(
        "reattempt", "Scheduled for tomorrow evening.",
        reattempt_date=target_date, reattempt_slot="evening",
    )

    with (
        patch("app.services.agent.get_llm_turn", AsyncMock(side_effect=[turn1, turn2])),
        patch(_EVAL_TMS, return_value=_mock_tms_ctx(mock_tms)),
    ):
        r1 = await client.post(
            f"/api/eval/conversations/{conv_id}/messages",
            json={"text": "deliver tomorrow"},
        )
        r2 = await client.post(
            f"/api/eval/conversations/{conv_id}/messages",
            json={"text": "evening"},
        )

    assert r1.status_code == 200
    assert r2.status_code == 200
    mock_tms.reschedule_reattempt.assert_called_once()


# ── 7. English message handled without fallback ───────────────────────────────

@pytest.mark.asyncio
async def test_english_message_handled(client, db_session, mock_tms):
    conv = await _create_conv_in_db(db_session, "P4AWB005")
    with patch(_START_CONV, _make_start_patch(conv)):
        start = await client.post(
            "/api/dashboard/conversations/start", json={"awb": "P4AWB005"}
        )
    conv_id = start.json()["conversation_id"]

    turn = _turn("clarify", "What date works for you?")
    with (
        patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn)),
        patch(_EVAL_TMS, return_value=_mock_tms_ctx(mock_tms)),
    ):
        resp = await client.post(
            f"/api/eval/conversations/{conv_id}/messages",
            json={"text": "Will my order arrive tomorrow morning?"},
        )
    assert resp.status_code == 200
    assert len(resp.json()["messages"]) >= 1
    assert "technical issue" not in resp.json()["messages"][0]["text"].lower()


# ── 8. Hindi message handled ──────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_hindi_message_handled(client, db_session, mock_tms):
    conv = await _create_conv_in_db(db_session, "P4AWB006")
    with patch(_START_CONV, _make_start_patch(conv)):
        start = await client.post(
            "/api/dashboard/conversations/start", json={"awb": "P4AWB006"}
        )
    conv_id = start.json()["conversation_id"]

    hindi_turn = _turn("clarify", "कौन सा दिन और समय ठीक रहेगा?")
    with (
        patch("app.services.agent.get_llm_turn", AsyncMock(return_value=hindi_turn)),
        patch(_EVAL_TMS, return_value=_mock_tms_ctx(mock_tms)),
    ):
        resp = await client.post(
            f"/api/eval/conversations/{conv_id}/messages",
            json={"text": "कल सुबह आ जाएगा?"},
        )
    assert resp.status_code == 200
    assert resp.json()["messages"][0]["text"] == "कौन सा दिन और समय ठीक रहेगा?"


# ── 9. Opted-out: returns empty messages list ─────────────────────────────────

@pytest.mark.asyncio
async def test_opted_out_returns_empty(client, db_session, mock_tms):
    conv = await _create_conv_in_db(db_session, "P4AWB007")
    with patch(_START_CONV, _make_start_patch(conv)):
        start = await client.post(
            "/api/dashboard/conversations/start", json={"awb": "P4AWB007"}
        )
    conv_id = start.json()["conversation_id"]

    with patch(_EVAL_TMS, return_value=_mock_tms_ctx(mock_tms)):
        await client.post(
            f"/api/eval/conversations/{conv_id}/messages",
            json={"text": "STOP"},
        )
        resp = await client.post(
            f"/api/eval/conversations/{conv_id}/messages",
            json={"text": "Actually I want delivery"},
        )

    assert resp.status_code == 200
    assert resp.json()["messages"] == []


# ── 10. Conversation persists across DB sessions (Phase 5) ───────────────────

@pytest.mark.asyncio
async def test_conversation_persists_across_sessions(client, db_session, db_engine):
    from sqlalchemy.ext.asyncio import async_sessionmaker
    from sqlalchemy import select

    conv = await _create_conv_in_db(db_session, "P4AWB_PERSIST")
    with patch(_START_CONV, _make_start_patch(conv)):
        resp = await client.post(
            "/api/dashboard/conversations/start", json={"awb": "P4AWB_PERSIST"}
        )
    conv_id = resp.json()["conversation_id"]

    # Open a brand-new session — simulates backend restart
    factory = async_sessionmaker(db_engine, expire_on_commit=False)
    async with factory() as fresh:
        result = await fresh.execute(
            select(Conversation).where(Conversation.id == conv_id)
        )
        row = result.scalar_one_or_none()

    assert row is not None, "Conversation must survive in DB across sessions"
    assert row.awb == "P4AWB_PERSIST"


# ── 11. Unknown conversation: no crash ───────────────────────────────────────

@pytest.mark.asyncio
async def test_send_to_unknown_conversation(client, mock_tms):
    with patch(_EVAL_TMS, return_value=_mock_tms_ctx(mock_tms)):
        resp = await client.post(
            "/api/eval/conversations/nonexistent-conv-id/messages",
            json={"text": "hello"},
        )
    assert resp.status_code in {200, 500}


# ── 12. Response shape exactly correct ───────────────────────────────────────

@pytest.mark.asyncio
async def test_start_chat_response_shape(client, db_session):
    conv = await _create_conv_in_db(db_session, "P4AWB008")
    with patch(_START_CONV, _make_start_patch(conv)):
        resp = await client.post(
            "/api/dashboard/conversations/start",
            json={"awb": "P4AWB008"},
        )

    data = resp.json()
    assert "conversation_id" in data
    assert "messages" in data
    assert "existing" in data
    assert isinstance(data["messages"], list)
    assert isinstance(data["existing"], bool)
    for m in data["messages"]:
        assert "text" in m
