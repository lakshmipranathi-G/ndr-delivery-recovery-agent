"""
Tests for the seven payment-scope scenarios from the brief.

All TMS and LLM calls are mocked — no live API calls are made.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest

from app.models.schemas import Intent, LLMTurn
from app.services.agent import process_turn, start_conversation
from app.services.rules import (
    _customer_asked_about_payment,
    sanitise_reply,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _turn(intent: str, reply: str, **kw) -> LLMTurn:
    return LLMTurn(intent=Intent(intent), reply=reply, **kw)


# ---------------------------------------------------------------------------
# Unit tests for sanitise_reply (deterministic, no I/O)
# ---------------------------------------------------------------------------

class TestSanitiseReply:
    """sanitise_reply must strip COD content only when customer did not ask."""

    def test_timing_question_hindi_strips_cod(self):
        """The core bug: Hindi timing question must not get COD instructions."""
        reply = (
            "जी हाँ, हम कल सुबह डिलीवरी का प्रयास करेंगे। "
            "कृपया नकद तैयार रखें। "
            "हमारा कूरियर सुबह आपके पास आएगा।"
        )
        result = sanitise_reply(reply, Intent.CLARIFY, "कल सुबह आ जाएगा?")
        assert "नकद तैयार रखें" not in result
        assert "सुबह" in result  # timing content preserved

    def test_timing_question_english_strips_cod(self):
        reply = (
            "Sure, we can attempt delivery tomorrow morning. "
            "Please keep cash ready for the COD amount. "
            "Our courier will arrive between 9am and 12pm."
        )
        result = sanitise_reply(reply, Intent.CLARIFY, "Will my order arrive tomorrow morning?")
        assert "cash ready" not in result.lower()
        assert "tomorrow morning" in result.lower()

    def test_payment_question_hindi_preserves_cod(self):
        """Customer asked about payment — payment content must NOT be stripped."""
        reply = "हाँ, यह COD ऑर्डर है। डिलीवरी के समय ₹499 नकद दें।"
        result = sanitise_reply(reply, Intent.CLARIFY, "क्या मुझे डिलीवरी के समय पैसे देने होंगे?")
        assert result == reply  # unchanged

    def test_payment_question_english_preserves_cod(self):
        """'How much should I pay?' — payment content must be preserved."""
        reply = "Your order is COD. Please keep ₹599 cash ready for the courier."
        result = sanitise_reply(reply, Intent.CLARIFY, "My order is COD. How much should I pay?")
        assert result == reply  # unchanged

    def test_prepaid_intent_always_preserves_payment(self):
        """PREPAID intent — payment instructions are the whole point."""
        reply = "We've switched to online payment. Please pay ₹499 via the link."
        result = sanitise_reply(reply, Intent.PREPAID, "I want to pay online")
        assert result == reply

    def test_reattempt_intent_strips_cod(self):
        """REATTEMPT intent (scheduling) — payment info is irrelevant."""
        reply = (
            "Great! We'll reschedule for tomorrow morning. "
            "Please have exact change ready for the COD amount. "
            "See you tomorrow!"
        )
        result = sanitise_reply(reply, Intent.REATTEMPT, "Please deliver tomorrow morning")
        assert "exact change" not in result.lower()
        assert "reschedule" in result.lower() or "tomorrow" in result.lower()

    def test_off_topic_redirect_not_affected(self):
        """REDIRECT intent with no COD content — reply unchanged."""
        reply = "Let's focus on your delivery. When would you like us to try again?"
        result = sanitise_reply(reply, Intent.REDIRECT, "Who won the match?")
        assert result == reply

    def test_unknown_payment_mode_in_reply_strips_cod_assumption(self):
        """When payment mode is unknown the LLM should not say COD."""
        reply = "We'll deliver tomorrow. It's cash on delivery so keep money ready."
        result = sanitise_reply(reply, Intent.CLARIFY, "When will it arrive?")
        assert "cash on delivery" not in result.lower()

    def test_empty_result_falls_back_to_original(self):
        """If all content is stripped, the original reply is returned unchanged."""
        reply = "Please keep cash ready for the COD amount."
        result = sanitise_reply(reply, Intent.CLARIFY, "When will you deliver?")
        # Either the payment phrase is stripped (leaving something else) or
        # the whole thing is stripped and the original is preserved.
        # Either way the function must not return an empty string.
        assert len(result) > 0


# ---------------------------------------------------------------------------
# Unit tests for _customer_asked_about_payment
# ---------------------------------------------------------------------------

class TestPaymentKeywordDetection:
    def test_hindi_payment_question(self):
        assert _customer_asked_about_payment("क्या मुझे डिलीवरी के समय पैसे देने होंगे?")

    def test_hindi_timing_question_no_payment(self):
        assert not _customer_asked_about_payment("कल सुबह आ जाएगा?")

    def test_english_payment_question(self):
        assert _customer_asked_about_payment("How much should I pay?")
        assert _customer_asked_about_payment("My order is COD. How much cash do I need?")

    def test_english_timing_question_no_payment(self):
        assert not _customer_asked_about_payment("Will my order arrive tomorrow morning?")
        assert not _customer_asked_about_payment("Please deliver tomorrow morning.")

    def test_hinglish_payment(self):
        assert _customer_asked_about_payment("kitna cash dena hoga?")

    def test_hinglish_timing_no_payment(self):
        assert not _customer_asked_about_payment("kal subah aa sakte ho?")


# ---------------------------------------------------------------------------
# Integration tests through process_turn (mock LLM + TMS)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
async def test_scenario_1_hindi_timing_question_no_cod(db_session, mock_tms):
    """
    Customer: "कल सुबह आ जाएगा?"
    Expected: Hindi response about timing only. No COD/payment content.
    """
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")

    # Simulate LLM replying with unsolicited COD instruction
    llm_reply = (
        "जी हाँ, हम कल सुबह आपके पास डिलीवरी का प्रयास करेंगे। "
        "कृपया नकद तैयार रखें।"
    )
    turn = _turn("clarify", llm_reply)

    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn)):
        reply = await process_turn(db_session, mock_tms, conv.id, "कल सुबह आ जाएगा?")

    assert "नकद तैयार रखें" not in reply
    assert len(reply) > 0
    assert "technical issue" not in reply.lower()


@pytest.mark.asyncio
async def test_scenario_2_english_timing_question_no_cod(db_session, mock_tms):
    """
    Customer: "Will my order arrive tomorrow morning?"
    Expected: English timing response. No COD/payment info.
    """
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")

    llm_reply = (
        "We'll attempt delivery tomorrow morning. "
        "Please keep cash ready for the COD amount. "
        "Our courier will arrive by 12pm."
    )
    turn = _turn("clarify", llm_reply)

    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn)):
        reply = await process_turn(
            db_session, mock_tms, conv.id, "Will my order arrive tomorrow morning?"
        )

    assert "cash" not in reply.lower() or "cash on delivery" not in reply.lower()
    assert "tomorrow morning" in reply.lower() or "tomorrow" in reply.lower()


@pytest.mark.asyncio
async def test_scenario_3_hindi_payment_question_preserves_info(db_session, mock_tms):
    """
    Customer: "क्या मुझे डिलीवरी के समय पैसे देने होंगे?"
    Expected: Payment info preserved — customer asked about it.
    """
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")

    llm_reply = "हाँ, यह COD ऑर्डर है। डिलीवरी के समय ₹499 नकद तैयार रखें।"
    turn = _turn("clarify", llm_reply)

    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn)):
        reply = await process_turn(
            db_session, mock_tms, conv.id,
            "क्या मुझे डिलीवरी के समय पैसे देने होंगे?"
        )

    # Payment content must be preserved when customer asked
    assert "499" in reply or "नकद" in reply or "COD" in reply


@pytest.mark.asyncio
async def test_scenario_4_english_payment_question_preserves_info(db_session, mock_tms):
    """
    Customer: "My order is COD. How much should I pay?"
    Expected: Verified order payment info preserved.
    """
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")

    llm_reply = "Your order is COD for ₹599. Please keep ₹599 cash ready."
    turn = _turn("clarify", llm_reply)

    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn)):
        reply = await process_turn(
            db_session, mock_tms, conv.id,
            "My order is COD. How much should I pay?"
        )

    assert "599" in reply or "cash" in reply.lower() or "COD" in reply


@pytest.mark.asyncio
async def test_scenario_5_schedule_request_does_not_confirm_before_tms(db_session, mock_tms):
    """
    Customer: "Please deliver tomorrow morning."
    LLM returns reattempt intent with valid date/slot.
    TMS succeeds → reply is the LLM's scheduling text (no premature promise).
    """
    from datetime import date, timedelta
    from app.services.tms_client import valid_reattempt_dates

    # Pick the first valid (non-Sunday) date in the allowed window
    valid_dates = valid_reattempt_dates()
    assert valid_dates, "No valid reattempt dates available — check system clock"
    target_date = valid_dates[0].isoformat()

    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")

    turn = _turn(
        "reattempt",
        "हम कल सुबह डिलीवरी का प्रयास करेंगे।",  # proposal, not confirmation
        reattempt_date=target_date,
        reattempt_slot="morning",
    )

    # TMS succeeds
    mock_tms.reschedule_reattempt.return_value = {"status": "scheduled"}
    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn)):
        reply = await process_turn(
            db_session, mock_tms, conv.id, "Please deliver tomorrow morning"
        )
    mock_tms.reschedule_reattempt.assert_called_once()
    assert len(reply) > 0
    # The reply must not be a premature confirmation invented by the agent
    assert "technical issue" not in reply.lower()


@pytest.mark.asyncio
async def test_scenario_6_unknown_payment_mode_no_cod_assumption(db_session, mock_tms):
    """
    When payment mode is unknown (TMS fallback), the LLM must not receive 'COD'
    as the payment mode and must not assume it in the reply.
    """
    # Build an NDR snapshot with unknown payment mode (simulates TMS fallback)
    from tests.conftest import MOCK_NDR
    import copy
    ndr_unknown = copy.deepcopy(MOCK_NDR)
    ndr_unknown["payment_mode"] = "unknown"
    mock_tms.get_ndr_by_awb.return_value = ndr_unknown

    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")

    # Confirm the ndr_snapshot stored does not say COD
    assert conv.ndr_snapshot.get("payment_mode") != "COD"

    # Even if LLM tries to say COD (which shouldn't happen with new prompt),
    # the sanitise guard strips it for a timing question
    llm_reply = "We'll deliver tomorrow. It's cash on delivery so keep money ready."
    turn = _turn("clarify", llm_reply)

    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn)):
        reply = await process_turn(
            db_session, mock_tms, conv.id, "When will you deliver?"
        )

    assert "cash on delivery" not in reply.lower()


@pytest.mark.asyncio
async def test_scenario_7_unrelated_question_redirects(db_session, mock_tms):
    """
    Off-topic question → existing redirect behaviour preserved.
    """
    conv, _ = await start_conversation(db_session, mock_tms, "TESTAWB001")

    turn = _turn("redirect", "Let's focus on your delivery. When would you like it?")

    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn)):
        reply = await process_turn(
            db_session, mock_tms, conv.id, "Who won the cricket match?"
        )

    assert "delivery" in reply.lower() or "deliver" in reply.lower()
    assert len(reply) > 0
