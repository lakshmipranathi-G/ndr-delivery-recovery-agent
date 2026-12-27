"""
Tests for the simulated outbound voice call feature.

All Gemini and TMS calls are mocked — no live API calls, no real phone calls.

Covers:
  1. OutboundCallQueue DB model creation
  2. refresh_outbound_queue — adds no-reply conversations, skips opted-out
  3. Duplicate prevention (refresh is idempotent)
  4. GET /api/outbound/queue — list and filter
  5. POST /api/outbound/queue/refresh — HTTP endpoint
  6. POST /api/outbound/calls/{id}/simulate — full simulation pipeline
  7. Simulation is marked is_simulated=True and simulation_label contains SIMULATED
  8. Opted-out conversation is skipped, not simulated
  9. Already-resolved conversation is skipped
 10. Already-simulated item returns 409
 11. GET /api/outbound/calls — history list
 12. VoiceCallRecord saved with call_type="simulated"
 13. TMS write-back triggered on reattempt outcome
 14. Duplicate guard: same conversation not added twice
 15. Customer persona generates non-empty reply
"""

from __future__ import annotations

import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.db_models import (
    Conversation,
    ConversationStatus,
    Message,
    OutboundCallQueue,
    OutboundCallStatus,
    VoiceCallRecord,
)
from app.models.schemas import Intent, LLMTurn
from app.services.tms_client import valid_reattempt_dates


# ── Helpers ──────────────────────────────────────────────────────────────────

def _turn(intent, reply, **kw):
    return LLMTurn(intent=Intent(intent), reply=reply, **kw)


_AGENT_TMS  = "app.services.agent.TMSClient"
_OB_TMS     = "app.services.tms_client.TMSClient"   # used inside run_simulated_call via agent.process_turn
_OB_CLIENT  = "app.services.llm_service._get_client" # persona generation calls _get_client from llm_service


def _mock_tms_ctx(mock_tms):
    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=mock_tms)
    ctx.__aexit__  = AsyncMock(return_value=False)
    return ctx


def _patched_tms(mock_tms):
    """Patch both the agent-level and direct TMS client constructors."""
    return patch("app.services.tms_client.TMSClient", return_value=_mock_tms_ctx(mock_tms))


async def _make_no_reply_conv(db, awb="OB_AWB_NR", language="en"):
    """Create a conversation with only the opening agent message (no customer reply)."""
    conv_id = uuid.uuid4().hex
    conv = Conversation(
        id=conv_id, awb=awb,
        status=ConversationStatus.OPEN,
        language=language,
        ndr_snapshot={
            "awb": awb, "brand": "TestBrand",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "payment_mode": "COD",
            "customer": {"name": "Test Customer"},
            "address": {"city": "Mumbai", "line1": "123 St", "pincode": "400001"},
            "items": [{"name": "T-shirt", "qty": 1}],
            "attempt_no": 1,
        },
    )
    db.add(conv)
    db.add(Message(conversation_id=conv_id, role="agent",
                   text="Hello! Our courier couldn't reach you. When shall we retry?"))
    await db.commit()
    return conv


async def _make_replied_conv(db, awb="OB_AWB_REPLIED"):
    """Conversation that already has a customer reply — not eligible for outbound."""
    conv = await _make_no_reply_conv(db, awb)
    db.add(Message(conversation_id=conv.id, role="customer",
                   text="Please come tomorrow morning"))
    await db.commit()
    return conv


# ── 1. OutboundCallQueue model creation ──────────────────────────────────────

@pytest.mark.asyncio
async def test_create_queue_item_directly(db_session):
    conv = await _make_no_reply_conv(db_session, "OB_DIRECT")
    item = OutboundCallQueue(
        conversation_id=conv.id, awb="OB_DIRECT",
        language="en", status=OutboundCallStatus.PENDING,
    )
    db_session.add(item)
    await db_session.commit()
    await db_session.refresh(item)
    assert item.id > 0
    assert item.status == OutboundCallStatus.PENDING
    assert item.attempt_count == 0


# ── 2. refresh_outbound_queue adds no-reply conversations ────────────────────

@pytest.mark.asyncio
async def test_refresh_adds_no_reply_conversation(db_session):
    from app.services.outbound_voice import refresh_outbound_queue
    conv = await _make_no_reply_conv(db_session, "OB_REFRESH1")
    added = await refresh_outbound_queue(db_session)
    assert added >= 1
    # Check it's in the queue
    from sqlalchemy import select
    result = await db_session.execute(
        select(OutboundCallQueue).where(OutboundCallQueue.conversation_id == conv.id)
    )
    item = result.scalar_one_or_none()
    assert item is not None
    assert item.status == OutboundCallStatus.PENDING


@pytest.mark.asyncio
async def test_refresh_does_not_add_replied_conversation(db_session):
    from app.services.outbound_voice import refresh_outbound_queue
    from sqlalchemy import select
    conv = await _make_replied_conv(db_session, "OB_REFRESH_REPLIED")
    await refresh_outbound_queue(db_session)
    result = await db_session.execute(
        select(OutboundCallQueue).where(OutboundCallQueue.conversation_id == conv.id)
    )
    assert result.scalar_one_or_none() is None, "Replied conversation must NOT be queued"


@pytest.mark.asyncio
async def test_refresh_does_not_add_opted_out(db_session):
    from app.services.outbound_voice import refresh_outbound_queue
    from sqlalchemy import select
    conv_id = uuid.uuid4().hex
    conv = Conversation(
        id=conv_id, awb="OB_OPTOUT", status=ConversationStatus.OPT_OUT,
        opted_out=True, ndr_snapshot={},
    )
    db_session.add(conv)
    await db_session.commit()
    await refresh_outbound_queue(db_session)
    result = await db_session.execute(
        select(OutboundCallQueue).where(OutboundCallQueue.conversation_id == conv_id)
    )
    assert result.scalar_one_or_none() is None, "Opted-out must NOT be queued"


# ── 3. Duplicate prevention ───────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_refresh_is_idempotent(db_session):
    from app.services.outbound_voice import refresh_outbound_queue
    from sqlalchemy import select, func
    await _make_no_reply_conv(db_session, "OB_IDEM")
    await refresh_outbound_queue(db_session)
    added_second = await refresh_outbound_queue(db_session)
    # Second call must add 0 (the conversation is already in the queue)
    assert added_second == 0


# ── 4–5. HTTP endpoints ───────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_list_outbound_queue_endpoint(client, db_session):
    conv = await _make_no_reply_conv(db_session, "OB_LIST")
    item = OutboundCallQueue(
        conversation_id=conv.id, awb="OB_LIST",
        status=OutboundCallStatus.PENDING,
    )
    db_session.add(item)
    await db_session.commit()
    resp = await client.get("/api/outbound/queue")
    assert resp.status_code == 200
    data = resp.json()
    assert any(d["awb"] == "OB_LIST" for d in data)


@pytest.mark.asyncio
async def test_refresh_queue_endpoint(client, db_session):
    await _make_no_reply_conv(db_session, "OB_EP_REFRESH")
    resp = await client.post("/api/outbound/queue/refresh")
    assert resp.status_code == 200
    assert "added" in resp.json()


@pytest.mark.asyncio
async def test_list_outbound_queue_filter_pending(client, db_session):
    conv = await _make_no_reply_conv(db_session, "OB_FILTER")
    db_session.add(OutboundCallQueue(
        conversation_id=conv.id, awb="OB_FILTER",
        status=OutboundCallStatus.PENDING,
    ))
    await db_session.commit()
    resp = await client.get("/api/outbound/queue?status=pending")
    assert resp.status_code == 200
    for item in resp.json():
        assert item["status"] == "pending"


# ── 6. Full simulation pipeline ───────────────────────────────────────────────

@pytest.mark.asyncio
async def test_simulate_call_reattempt_outcome(client, db_session, mock_tms):
    """
    Simulate a call where the customer agrees to reattempt.
    TMS reschedule_reattempt must be called; transcript must be populated.
    """
    conv = await _make_no_reply_conv(db_session, "OB_SIM_REATTEMPT")
    item = OutboundCallQueue(
        conversation_id=conv.id, awb="OB_SIM_REATTEMPT",
        language="en", status=OutboundCallStatus.PENDING,
    )
    db_session.add(item)
    await db_session.commit()
    await db_session.refresh(item)

    valid = valid_reattempt_dates()
    assert valid
    target_date = valid[0].isoformat()

    llm_turn = _turn(
        "reattempt",
        "Great, I've scheduled your delivery for tomorrow morning.",
        reattempt_date=target_date,
        reattempt_slot="morning",
    )

    with (
        patch("app.services.outbound_voice._generate_customer_reply",
              AsyncMock(return_value="I was not home. Tomorrow morning is fine.")),
        patch("app.services.agent.get_llm_turn",
              AsyncMock(return_value=llm_turn)),
        patch("app.services.tms_client.TMSClient",
              return_value=_mock_tms_ctx(mock_tms)),
    ):
        resp = await client.post(f"/api/outbound/calls/{item.id}/simulate")

    assert resp.status_code == 200
    data = resp.json()
    assert data["is_simulated"] is True
    assert "SIMULATED" in data["simulation_label"].upper()
    assert len(data["transcript"]) >= 2
    mock_tms.reschedule_reattempt.assert_called_once()


# ── 7. Simulation label is always present ────────────────────────────────────

@pytest.mark.asyncio
async def test_simulate_call_always_labelled_simulated(client, db_session, mock_tms):
    conv = await _make_no_reply_conv(db_session, "OB_LABEL")
    item = OutboundCallQueue(
        conversation_id=conv.id, awb="OB_LABEL",
        language="en", status=OutboundCallStatus.PENDING,
    )
    db_session.add(item)
    await db_session.commit()
    await db_session.refresh(item)

    llm_turn = _turn("clarify", "What time works for you?")

    with (
        patch("app.services.outbound_voice._generate_customer_reply",
              AsyncMock(return_value="Tomorrow evening please.")),
        patch("app.services.agent.get_llm_turn",
              AsyncMock(return_value=llm_turn)),
        patch("app.services.tms_client.TMSClient",
              return_value=_mock_tms_ctx(mock_tms)),
    ):
        resp = await client.post(f"/api/outbound/calls/{item.id}/simulate")

    assert resp.status_code == 200
    data = resp.json()
    assert data["is_simulated"] is True
    assert "SIMULATED" in data["simulation_label"].upper()
    assert "not a real" in data["simulation_label"].lower()


# ── 8. Opted-out conversation is skipped ─────────────────────────────────────

@pytest.mark.asyncio
async def test_simulate_skips_opted_out(client, db_session, mock_tms):
    conv_id = uuid.uuid4().hex
    conv = Conversation(
        id=conv_id, awb="OB_SKIP_OPT",
        status=ConversationStatus.OPT_OUT,
        opted_out=True, ndr_snapshot={},
    )
    db_session.add(conv)
    item = OutboundCallQueue(
        conversation_id=conv_id, awb="OB_SKIP_OPT",
        status=OutboundCallStatus.PENDING,
    )
    db_session.add(item)
    await db_session.commit()
    await db_session.refresh(item)

    with patch("app.services.tms_client.TMSClient",
               return_value=_mock_tms_ctx(mock_tms)):
        resp = await client.post(f"/api/outbound/calls/{item.id}/simulate")

    # Returns 200 with skipped outcome rather than making any TMS write
    assert resp.status_code == 200
    data = resp.json()
    assert "skipped" in data["outcome"].lower() or "opt" in data["outcome"].lower()
    mock_tms.reschedule_reattempt.assert_not_called()


# ── 9. Already-resolved conversation is skipped ──────────────────────────────

@pytest.mark.asyncio
async def test_simulate_skips_resolved_conversation(client, db_session, mock_tms):
    conv_id = uuid.uuid4().hex
    conv = Conversation(
        id=conv_id, awb="OB_SKIP_RES",
        status=ConversationStatus.RESOLVED,
        ndr_snapshot={},
    )
    db_session.add(conv)
    item = OutboundCallQueue(
        conversation_id=conv_id, awb="OB_SKIP_RES",
        status=OutboundCallStatus.PENDING,
    )
    db_session.add(item)
    await db_session.commit()
    await db_session.refresh(item)

    with patch("app.services.tms_client.TMSClient",
               return_value=_mock_tms_ctx(mock_tms)):
        resp = await client.post(f"/api/outbound/calls/{item.id}/simulate")

    assert resp.status_code == 200
    data = resp.json()
    assert "skipped" in data["outcome"].lower()


# ── 10. Already-simulated item returns 409 ───────────────────────────────────

@pytest.mark.asyncio
async def test_simulate_already_done_returns_409(client, db_session, mock_tms):
    conv = await _make_no_reply_conv(db_session, "OB_409")
    item = OutboundCallQueue(
        conversation_id=conv.id, awb="OB_409",
        status=OutboundCallStatus.SIMULATED,  # already done
    )
    db_session.add(item)
    await db_session.commit()
    await db_session.refresh(item)

    resp = await client.post(f"/api/outbound/calls/{item.id}/simulate")
    assert resp.status_code == 409


# ── 11. History list ──────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_list_simulated_calls_history(client, db_session):
    conv = await _make_no_reply_conv(db_session, "OB_HIST_AWB")
    vcr = VoiceCallRecord(
        conversation_id=conv.id,
        awb="OB_HIST_AWB",
        call_type="simulated",
        status="completed",
        outcome="reattempt_or_recovery",
        transcript=[{"role": "agent", "text": "Hello!", "ts": "2026-12-27T07:02:00Z"}],
    )
    db_session.add(vcr)
    await db_session.commit()

    resp = await client.get("/api/outbound/calls")
    assert resp.status_code == 200
    data = resp.json()
    hist = [d for d in data if d["awb"] == "OB_HIST_AWB"]
    assert len(hist) >= 1
    assert hist[0]["call_type"] == "simulated"
    assert hist[0]["is_simulated"] is True
    assert "SIMULATED" in hist[0]["simulation_label"].upper()


# ── 12. VoiceCallRecord has call_type="simulated" ────────────────────────────

@pytest.mark.asyncio
async def test_simulated_call_creates_voice_record(client, db_session, mock_tms):
    from sqlalchemy import select
    conv = await _make_no_reply_conv(db_session, "OB_VCR")
    item = OutboundCallQueue(
        conversation_id=conv.id, awb="OB_VCR",
        language="en", status=OutboundCallStatus.PENDING,
    )
    db_session.add(item)
    await db_session.commit()
    await db_session.refresh(item)

    llm_turn = _turn("clarify", "What time works for you?")

    with (
        patch("app.services.outbound_voice._generate_customer_reply",
              AsyncMock(return_value="Tomorrow morning please.")),
        patch("app.services.agent.get_llm_turn",
              AsyncMock(return_value=llm_turn)),
        patch("app.services.tms_client.TMSClient",
              return_value=_mock_tms_ctx(mock_tms)),
    ):
        resp = await client.post(f"/api/outbound/calls/{item.id}/simulate")

    assert resp.status_code == 200
    vcr_id = resp.json()["voice_call_id"]
    result = await db_session.execute(
        select(VoiceCallRecord).where(VoiceCallRecord.id == vcr_id)
    )
    vcr = result.scalar_one_or_none()
    assert vcr is not None
    assert vcr.call_type == "simulated"
    assert vcr.transcript is not None
    assert len(vcr.transcript) >= 1


# ── 13. Queue item not found returns 404 ─────────────────────────────────────

@pytest.mark.asyncio
async def test_simulate_missing_item_returns_404(client, mock_tms):
    with patch("app.services.tms_client.TMSClient",
               return_value=_mock_tms_ctx(mock_tms)):
        resp = await client.post("/api/outbound/calls/999999/simulate")
    assert resp.status_code == 404


# ── 14. Persona generates non-empty text ─────────────────────────────────────

@pytest.mark.asyncio
async def test_customer_persona_returns_text_on_llm_failure():
    """
    If the persona LLM call fails, a canned fallback must be returned —
    not an empty string or exception.
    """
    from app.services.outbound_voice import _generate_customer_reply
    from google.genai.errors import ServerError

    # Patch the client so generate_content raises
    mock_client = MagicMock()
    mock_client.aio.models.generate_content = AsyncMock(
        side_effect=ServerError(503, {"error": {"message": "overloaded"}}, None)
    )

    with patch("app.services.llm_service._get_client", return_value=mock_client):
        reply = await _generate_customer_reply(
            "Hello, when would you like delivery?",
            "en", "reattempt", []
        )
    assert isinstance(reply, str)
    assert len(reply) > 0


@pytest.mark.asyncio
async def test_customer_persona_hindi_fallback():
    """Hindi persona must return a non-empty fallback when LLM fails."""
    from app.services.outbound_voice import _generate_customer_reply
    from google.genai.errors import ServerError

    mock_client = MagicMock()
    mock_client.aio.models.generate_content = AsyncMock(
        side_effect=ServerError(503, {"error": {"message": "overloaded"}}, None)
    )

    with patch("app.services.llm_service._get_client", return_value=mock_client):
        reply = await _generate_customer_reply(
            "नमस्ते, कब डिलीवरी चाहते हैं?",
            "hi", "reattempt", []
        )
    assert len(reply) > 0


# ── 15. Language is preserved in queue item ──────────────────────────────────

@pytest.mark.asyncio
async def test_queue_item_preserves_language(db_session):
    from app.services.outbound_voice import refresh_outbound_queue
    from sqlalchemy import select
    conv = await _make_no_reply_conv(db_session, "OB_LANG_TA", language="ta")
    await refresh_outbound_queue(db_session)
    result = await db_session.execute(
        select(OutboundCallQueue).where(OutboundCallQueue.conversation_id == conv.id)
    )
    item = result.scalar_one_or_none()
    assert item is not None
    assert item.language == "ta"
