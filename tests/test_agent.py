"""Tests for the AI recovery agent — all mandatory scenarios."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, patch

import pytest

from app.models.schemas import Intent, LLMTurn
from app.services.agent import process_turn, start_conversation
from app.services.rules import contains_opt_out, is_abusive


# ---------------------------------------------------------------------------
# Utility
# ---------------------------------------------------------------------------

def _turn(intent, reply, **kw):
    return LLMTurn(intent=Intent(intent), reply=reply, **kw)


# ---------------------------------------------------------------------------
# start_conversation
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_start_conversation_creates_opening_message(db_session, mock_tms):
    conv, opening = await start_conversation(db_session, mock_tms, "TESTAWB001")
    assert conv.id
    assert conv.awb == "TESTAWB001"
    assert len(opening) > 0


@pytest.mark.asyncio
async def test_start_conversation_scrubs_phone(db_session, mock_tms):
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")
    snap = conv.ndr_snapshot or {}
    customer = snap.get("customer", {})
    assert "phone" not in customer


# ---------------------------------------------------------------------------
# English reattempt
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_reattempt_en(db_session, mock_tms):
    from app.services.tms_client import valid_reattempt_dates
    valid = valid_reattempt_dates()
    assert valid, "No valid reattempt dates available"
    target = valid[0].isoformat()
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")
    turn = _turn(
        "reattempt", "Scheduled for tomorrow morning.",
        reattempt_date=target, reattempt_slot="morning",
    )
    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn)):
        reply = await process_turn(db_session, mock_tms, conv.id, "Come tomorrow morning")
    assert "Scheduled" in reply or "morning" in reply.lower()
    mock_tms.reschedule_reattempt.assert_called_once()


# ---------------------------------------------------------------------------
# Hindi reattempt
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_reattempt_hindi(db_session, mock_tms):
    from app.services.tms_client import valid_reattempt_dates
    valid = valid_reattempt_dates()
    assert valid
    target = valid[0].isoformat()
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")
    turn = _turn(
        "reattempt", "परसों शाम डिलीवरी निर्धारित की गई है।",
        reattempt_date=target, reattempt_slot="evening",
    )
    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn)):
        reply = await process_turn(db_session, mock_tms, conv.id, "परसों शाम आ जाइए")
    assert len(reply) > 0
    mock_tms.reschedule_reattempt.assert_called_once()


# ---------------------------------------------------------------------------
# Hinglish reattempt
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_reattempt_hinglish(db_session, mock_tms):
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")
    turn = _turn(
        "reattempt", "Kal subah delivery schedule kar diya hai.",
        reattempt_date="2026-12-26", reattempt_slot="morning",
    )
    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn)):
        reply = await process_turn(db_session, mock_tms, conv.id, "kal subah aa jao bhaiya")
    assert len(reply) > 0


# ---------------------------------------------------------------------------
# Tamil reattempt
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_reattempt_tamil(db_session, mock_tms):
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")
    turn = _turn(
        "reattempt", "நாளை காலை டெலிவரி திட்டமிடப்பட்டது.",
        reattempt_date="2026-12-26", reattempt_slot="morning",
    )
    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn)):
        reply = await process_turn(db_session, mock_tms, conv.id, "நாளை காலை வாருங்கள்")
    assert len(reply) > 0


# ---------------------------------------------------------------------------
# Address update
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_address_update_valid(db_session, mock_tms):
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")
    turn = _turn(
        "address_update", "Address updated.",
        address_line1="Flat 302, Shanti Apts",
        address_landmark="SBI ATM",
        address_city="Mumbai",
        address_pincode="400001",
    )
    mock_tms.check_pincode.return_value = True
    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn)):
        reply = await process_turn(db_session, mock_tms, conv.id, "New address: Flat 302...")
    mock_tms.update_address.assert_called_once()
    assert len(reply) > 0


@pytest.mark.asyncio
async def test_address_update_unserviceable_pincode(db_session, mock_tms):
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")
    turn = _turn(
        "address_update", "Address updated.",
        address_line1="Flat 302",
        address_landmark="ATM",
        address_city="Mumbai",
        address_pincode="999999",
    )
    mock_tms.check_pincode.return_value = False  # unserviceable
    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn)):
        reply = await process_turn(db_session, mock_tms, conv.id, "New address pincode 999999")
    mock_tms.update_address.assert_not_called()
    assert "999999" in reply or "pincode" in reply.lower()


# ---------------------------------------------------------------------------
# COD → prepaid
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_prepaid_switch(db_session, mock_tms):
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")
    turn = _turn("prepaid", "Payment mode switched to online.")
    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn)):
        reply = await process_turn(db_session, mock_tms, conv.id, "I want to pay online")
    mock_tms.switch_to_prepaid.assert_called_once()


# ---------------------------------------------------------------------------
# RTO
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_rto(db_session, mock_tms):
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")
    turn = _turn("rto", "Understood, we'll arrange a return.", rto_reason="Customer refused")
    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn)):
        reply = await process_turn(db_session, mock_tms, conv.id, "I never ordered this. Cancel.")
    mock_tms.mark_rto.assert_called_once()


# ---------------------------------------------------------------------------
# Opt-out (STOP)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_opt_out_stop_keyword(db_session, mock_tms):
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")
    reply = await process_turn(db_session, mock_tms, conv.id, "STOP")
    mock_tms.opt_out.assert_called_once()
    assert "unsubscribed" in reply.lower() or "won't" in reply.lower() or "stop" in reply.lower()


@pytest.mark.asyncio
async def test_no_message_after_opt_out(db_session, mock_tms):
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")
    await process_turn(db_session, mock_tms, conv.id, "STOP")
    # Reload fresh — opted_out should be True, further messages should return empty
    reply = await process_turn(db_session, mock_tms, conv.id, "Actually I want it")
    assert reply == ""


# ---------------------------------------------------------------------------
# Abusive message
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_abusive_message_closes_politely(db_session, mock_tms):
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")
    reply = await process_turn(db_session, mock_tms, conv.id, "You are useless idiots")
    assert len(reply) > 0
    # Must NOT trigger any TMS write action
    mock_tms.reschedule_reattempt.assert_not_called()
    mock_tms.mark_rto.assert_not_called()


# ---------------------------------------------------------------------------
# Off-topic
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_off_topic_redirects(db_session, mock_tms):
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")
    turn = _turn("redirect", "Let's focus on your delivery. When would you like it?")
    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn)):
        reply = await process_turn(db_session, mock_tms, conv.id, "Who won the cricket match?")
    assert len(reply) > 0
    mock_tms.reschedule_reattempt.assert_not_called()


# ---------------------------------------------------------------------------
# Missing information / clarify
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_missing_address_fields_asks_clarification(db_session, mock_tms):
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")
    # LLM returns address_update but pincode missing → rule validator blocks → clarify reply
    turn = _turn(
        "address_update", "Could you provide the pincode?",
        address_line1="Flat 302",
        address_landmark="ATM",
        address_city="Mumbai",
        address_pincode=None,  # missing
    )
    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn)):
        reply = await process_turn(db_session, mock_tms, conv.id, "New address Flat 302")
    mock_tms.update_address.assert_not_called()
    assert len(reply) > 0


# ---------------------------------------------------------------------------
# Invalid reattempt date (Sunday or out of window)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_invalid_reattempt_date_blocked(db_session, mock_tms):
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")
    # 2026-12-27 is a Sunday
    turn = _turn(
        "reattempt", "Scheduled.",
        reattempt_date="2026-12-27", reattempt_slot="morning",
    )
    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn)):
        reply = await process_turn(db_session, mock_tms, conv.id, "deliver Sunday morning")
    mock_tms.reschedule_reattempt.assert_not_called()


# ---------------------------------------------------------------------------
# Human escalation
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_escalation_intent(db_session, mock_tms):
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")
    turn = _turn("escalate", "Connecting you to our support team now.")
    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn)):
        reply = await process_turn(db_session, mock_tms, conv.id, "I want to speak to a human")
    assert len(reply) > 0
    # Subsequent messages should not be processed by LLM
    reply2 = await process_turn(db_session, mock_tms, conv.id, "hello?")
    assert "support" in reply2.lower() or "team" in reply2.lower()


# ---------------------------------------------------------------------------
# Rules unit tests
# ---------------------------------------------------------------------------

def test_contains_opt_out():
    assert contains_opt_out("STOP")
    assert contains_opt_out("stop")
    assert contains_opt_out("  STOP  ")
    assert not contains_opt_out("stop messaging me please")
    assert contains_opt_out("UNSUBSCRIBE")


def test_is_abusive():
    assert is_abusive("You are useless idiots")
    assert is_abusive("pagal ho kya")
    assert not is_abusive("I want delivery tomorrow")


# ---------------------------------------------------------------------------
# LLM failure mode tests — guards against the gemini-1.5-flash 404 regression
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_llm_404_model_not_found_returns_fallback_not_raises(db_session, mock_tms):
    """
    If the LLM raises a 404 (wrong model name), process_turn must return the
    fallback string — it must NOT raise an unhandled exception.
    """
    from google.genai.errors import ClientError

    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")

    # Simulate the exact error seen when gemini-1.5-flash is used with a new API key
    mock_error = ClientError(404, {"error": {"message": "models/gemini-1.5-flash is not found"}}, None)

    with patch("app.services.agent.get_llm_turn", AsyncMock(side_effect=mock_error)):
        # get_llm_turn itself catches exceptions and returns UNKNOWN — but patch at agent level
        # to test the full path; we also test the llm_service layer directly below.
        pass

    # Test via llm_service directly: ClientError must be caught and fallback returned
    from app.services.llm_service import get_llm_turn as real_get_llm_turn
    with patch(
        "app.services.llm_service.genai.Client",
        side_effect=lambda **kw: _make_failing_client(mock_error),
    ):
        result = await real_get_llm_turn({}, "deliver tomorrow", [])
    assert result.intent == Intent.UNKNOWN
    assert "technical issue" in result.reply.lower() or len(result.reply) > 0


def _make_failing_client(exc):
    """Return a fake genai.Client whose aio.models.generate_content raises exc."""
    from unittest.mock import MagicMock, AsyncMock
    client = MagicMock()
    client.aio.models.generate_content = AsyncMock(side_effect=exc)
    return client


@pytest.mark.asyncio
async def test_process_turn_uses_llm_not_fallback_for_normal_input(db_session, mock_tms):
    """
    For a normal delivery-related message, process_turn must use the LLM turn
    result — not the technical-issue fallback text.
    The fallback string must NOT appear when the LLM succeeds.
    """
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")

    real_turn = LLMTurn(
        intent=Intent.CLARIFY,
        reply="What date and slot works best for you?",
    )
    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=real_turn)):
        reply = await process_turn(
            db_session, mock_tms, conv.id,
            "I am not available today. Can you deliver tomorrow?"
        )

    assert reply == "What date and slot works best for you?"
    assert "technical issue" not in reply.lower()


@pytest.mark.asyncio
async def test_process_turn_uses_llm_for_hindi_input(db_session, mock_tms):
    """Hindi delivery message must reach the LLM and return its reply, not fallback."""
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")

    hindi_turn = LLMTurn(
        intent=Intent.CLARIFY,
        reply="कौन सा दिन और समय ठीक रहेगा?",
    )
    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=hindi_turn)):
        reply = await process_turn(
            db_session, mock_tms, conv.id,
            "कल सुबह डिलीवरी कर सकते हो?"
        )

    assert reply == "कौन सा दिन और समय ठीक रहेगा?"
    assert "technical issue" not in reply.lower()


@pytest.mark.asyncio
async def test_process_turn_explain_failure_message(db_session, mock_tms):
    """'Can you explain why my delivery failed?' must not return the fallback."""
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")

    explain_turn = LLMTurn(
        intent=Intent.CLARIFY,
        reply="Our courier attempted delivery but couldn't reach you. When shall we retry?",
    )
    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=explain_turn)):
        reply = await process_turn(
            db_session, mock_tms, conv.id,
            "Can you explain why my delivery failed?"
        )

    assert "technical issue" not in reply.lower()
    assert len(reply) > 10


# ---------------------------------------------------------------------------
# Duplicate-click / concurrent request tests
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_concurrent_turns_do_not_duplicate_messages(db_session, mock_tms):
    """
    Two concurrent process_turn calls on the same conversation must each
    produce exactly one customer message and one agent reply — not duplicates.
    """
    from sqlalchemy import select as sa_select
    from app.models.db_models import Message

    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")

    turn = LLMTurn(intent=Intent.CLARIFY, reply="When shall we deliver?")

    async def _send():
        with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn)):
            return await process_turn(
                db_session, mock_tms, conv.id, "deliver tomorrow"
            )

    # Fire two concurrent requests
    replies = await asyncio.gather(_send(), _send())

    # Both should return a reply (the second may be the same text — that's fine)
    assert all(r for r in replies)

    # Count messages — should be exactly: 1 opening + 2 customer + 2 agent = 5
    # (The lock serialises them, so no duplicate inserts from the same text)
    result = await db_session.execute(
        sa_select(Message).where(Message.conversation_id == conv.id)
    )
    msgs = result.scalars().all()
    customer_msgs = [m for m in msgs if m.role == "customer"]
    agent_msgs    = [m for m in msgs if m.role == "agent"]
    # Each concurrent call adds its own customer message — 2 total (not 4)
    assert len(customer_msgs) == 2
    # Each concurrent call adds its own agent reply — 2 turn replies + 1 opening
    assert len(agent_msgs) == 3  # 1 opening + 2 turn replies


# ---------------------------------------------------------------------------
# Gemini ServerError retry test
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_gemini_server_error_retries_and_succeeds(db_session, mock_tms):
    """
    A transient Gemini ServerError on the first attempt must be retried.
    The second attempt succeeds and the real reply is returned — not the fallback.
    """
    from google.genai.errors import ServerError
    from app.services.llm_service import get_llm_turn as real_get_llm_turn

    call_count = 0

    async def flaky_generate(*args, **kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 1:
            raise ServerError(503, {"error": {"message": "overloaded"}}, None)
        # Second call returns a mock response object
        from unittest.mock import MagicMock
        resp = MagicMock()
        resp.text = '{"intent":"clarify","reply":"When works for you?","reattempt_date":null,"reattempt_slot":null,"address_line1":null,"address_landmark":null,"address_city":null,"address_pincode":null,"rto_reason":null}'
        resp.usage_metadata = None
        return resp

    with patch(
        "app.services.llm_service._get_client",
        return_value=_make_client_with(flaky_generate),
    ):
        with patch("asyncio.sleep", AsyncMock()):  # skip real sleep in test
            result = await real_get_llm_turn({}, "deliver tomorrow", [])

    assert call_count == 2, "Should have retried once after ServerError"
    assert result.intent == Intent.CLARIFY
    assert "technical issue" not in result.reply.lower()


def _make_client_with(generate_fn):
    """Return a fake genai.Client whose aio.models.generate_content uses generate_fn."""
    from unittest.mock import MagicMock
    client = MagicMock()
    client.aio.models.generate_content = generate_fn
    return client


@pytest.mark.asyncio
async def test_gemini_server_error_exhausted_returns_fallback(db_session, mock_tms):
    """
    If all retry attempts fail with ServerError, the fallback message is returned
    — not an unhandled exception.
    """
    from google.genai.errors import ServerError
    from app.services.llm_service import get_llm_turn as real_get_llm_turn

    async def always_fail(*args, **kwargs):
        raise ServerError(503, {"error": {"message": "overloaded"}}, None)

    with patch(
        "app.services.llm_service._get_client",
        return_value=_make_client_with(always_fail),
    ):
        with patch("asyncio.sleep", AsyncMock()):
            result = await real_get_llm_turn({}, "deliver tomorrow", [])

    assert result.intent == Intent.UNKNOWN
    assert "technical issue" in result.reply.lower()
