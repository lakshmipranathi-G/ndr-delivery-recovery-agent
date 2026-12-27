"""
Tests for the 12-hour no-reply outbound call workflow.

Covers:
  1.  enqueue_on_start creates a queue entry with correct timer fields
  2.  eligible_after = first_message_at + 12h
  3.  12h not elapsed → conversation is not eligible yet
  4.  12h elapsed → conversation is eligible (require_12h=False for immediate test)
  5.  Customer reply cancels the pending queue item
  6.  cancel_if_replied does not affect SIMULATED items
  7.  STOP / opted-out is excluded from the queue
  8.  Duplicate prevention: enqueue_on_start returns existing row
  9.  send_reminder_if_due sends at 6h, not before
 10.  send_reminder_if_due does not send second reminder
 11.  send_reminder_if_due skips replied conversations
 12.  send_reminder_if_due skips opted-out conversations
 13.  GET /api/outbound/queue/status/{conv_id} countdown response
 14.  refresh_outbound_queue respects require_12h=True
 15.  refresh_outbound_queue with require_12h=False bypasses timer
 16.  Agent turn cancels queue when customer replies mid-queue
 17.  POST /api/outbound/reminders/send endpoint
 18.  Reminder text is non-empty for all supported languages
 19.  seconds_until_eligible returns 0 when past threshold
 20.  Simulate skips when customer replied while in queue
"""

from __future__ import annotations

import datetime
import uuid
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from app.models.db_models import (
    Conversation,
    ConversationStatus,
    Message,
    OutboundCallQueue,
    OutboundCallStatus,
)
from app.services.tms_client import valid_reattempt_dates

UTC = datetime.timezone.utc


# ── Fixtures / helpers ───────────────────────────────────────────────────────

def _mock_tms_ctx(mock_tms):
    ctx = MagicMock()
    ctx.__aenter__ = AsyncMock(return_value=mock_tms)
    ctx.__aexit__  = AsyncMock(return_value=False)
    return ctx


async def _make_conv(db, awb, status=ConversationStatus.OPEN, opted_out=False, language="en"):
    conv_id = uuid.uuid4().hex
    conv = Conversation(
        id=conv_id, awb=awb, status=status,
        opted_out=opted_out, language=language,
        ndr_snapshot={"awb": awb, "brand": "B", "reason_code": "CUSTOMER_NOT_REACHABLE",
                      "payment_mode": "COD", "customer": {"name": "Test"},
                      "address": {"city": "Mumbai", "line1": "123 St", "pincode": "400001"},
                      "items": [{"name": "Shirt", "qty": 1}], "attempt_no": 1},
    )
    db.add(conv)
    await db.flush()
    return conv


async def _add_agent_msg(db, conv_id, text="Opening message", created_at=None):
    m = Message(conversation_id=conv_id, role="agent", text=text)
    if created_at:
        m.created_at = created_at
    db.add(m)
    await db.flush()
    return m


async def _add_customer_msg(db, conv_id, text="I want delivery tomorrow"):
    m = Message(conversation_id=conv_id, role="customer", text=text)
    db.add(m)
    await db.flush()
    return m


# ── 1. enqueue_on_start ───────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_enqueue_on_start_creates_entry(db_session):
    from app.services.outbound_voice import enqueue_on_start
    conv = await _make_conv(db_session, "T1_AWB")
    await db_session.commit()
    item = await enqueue_on_start(db_session, conv.id, "T1_AWB", "en")
    assert item is not None
    assert item.conversation_id == conv.id
    assert item.status == OutboundCallStatus.PENDING
    assert item.first_message_at is not None
    assert item.eligible_after is not None


# ── 2. eligible_after = first_message_at + 12h ───────────────────────────────

@pytest.mark.asyncio
async def test_eligible_after_is_12h_from_first_message(db_session):
    from app.services.outbound_voice import enqueue_on_start
    conv = await _make_conv(db_session, "T2_AWB")
    fma  = datetime.datetime(2026, 12, 27, 7, 0, 0, tzinfo=UTC)
    item = await enqueue_on_start(db_session, conv.id, "T2_AWB", "en", first_message_time=fma)
    await db_session.commit()
    expected = datetime.datetime(2026, 12, 27, 19, 0, 0, tzinfo=UTC)
    # Normalise timezone for comparison
    actual = item.eligible_after
    if actual.tzinfo is None:
        actual = actual.replace(tzinfo=UTC)
    assert actual == expected


# ── 3. 12h not elapsed → not eligible yet ────────────────────────────────────

@pytest.mark.asyncio
async def test_not_eligible_before_12h(db_session):
    from app.services.outbound_voice import enqueue_on_start, seconds_until_eligible
    conv = await _make_conv(db_session, "T3_AWB")
    # first message was sent 1 hour ago
    fma = datetime.datetime.now(UTC) - datetime.timedelta(hours=1)
    item = await enqueue_on_start(db_session, conv.id, "T3_AWB", "en", first_message_time=fma)
    await db_session.commit()
    secs = seconds_until_eligible(item)
    assert secs is not None
    assert secs > 0, f"Expected positive countdown, got {secs}"
    # Should be roughly 11 hours remaining
    assert secs > 11 * 3600 - 60   # allow 60s tolerance


# ── 4. 12h elapsed → eligible now ────────────────────────────────────────────

@pytest.mark.asyncio
async def test_eligible_after_12h(db_session):
    from app.services.outbound_voice import enqueue_on_start, seconds_until_eligible
    conv = await _make_conv(db_session, "T4_AWB")
    # first message was sent 13 hours ago
    fma = datetime.datetime.now(UTC) - datetime.timedelta(hours=13)
    item = await enqueue_on_start(db_session, conv.id, "T4_AWB", "en", first_message_time=fma)
    await db_session.commit()
    secs = seconds_until_eligible(item)
    assert secs == 0.0


# ── 5. Customer reply cancels pending queue item ──────────────────────────────

@pytest.mark.asyncio
async def test_cancel_if_replied(db_session):
    from app.services.outbound_voice import enqueue_on_start, cancel_if_replied
    from sqlalchemy import select as sa_select
    conv = await _make_conv(db_session, "T5_AWB")
    item = await enqueue_on_start(db_session, conv.id, "T5_AWB", "en")
    await db_session.commit()

    cancelled = await cancel_if_replied(db_session, conv.id)
    await db_session.commit()

    assert cancelled is True
    result = await db_session.execute(
        sa_select(OutboundCallQueue).where(OutboundCallQueue.id == item.id)
    )
    updated = result.scalar_one()
    assert updated.status == OutboundCallStatus.SKIPPED
    assert "replied" in (updated.notes or "").lower()


# ── 6. cancel_if_replied ignores SIMULATED items ─────────────────────────────

@pytest.mark.asyncio
async def test_cancel_does_not_affect_simulated_item(db_session):
    from app.services.outbound_voice import cancel_if_replied
    from sqlalchemy import select as sa_select
    conv = await _make_conv(db_session, "T6_AWB")
    item = OutboundCallQueue(
        conversation_id=conv.id, awb="T6_AWB",
        status=OutboundCallStatus.SIMULATED,
    )
    db_session.add(item)
    await db_session.commit()

    cancelled = await cancel_if_replied(db_session, conv.id)
    assert cancelled is False   # SIMULATED rows must not be touched

    result = await db_session.execute(
        sa_select(OutboundCallQueue).where(OutboundCallQueue.id == item.id)
    )
    assert result.scalar_one().status == OutboundCallStatus.SIMULATED


# ── 7. Opted-out not added to queue ──────────────────────────────────────────

@pytest.mark.asyncio
async def test_opted_out_not_queued(db_session):
    from app.services.outbound_voice import refresh_outbound_queue
    from sqlalchemy import select as sa_select
    conv = await _make_conv(db_session, "T7_AWB", opted_out=True,
                            status=ConversationStatus.OPT_OUT)
    await _add_agent_msg(db_session, conv.id)
    await db_session.commit()
    await refresh_outbound_queue(db_session, require_12h=False)
    result = await db_session.execute(
        sa_select(OutboundCallQueue).where(OutboundCallQueue.conversation_id == conv.id)
    )
    assert result.scalar_one_or_none() is None


# ── 8. enqueue_on_start is idempotent ────────────────────────────────────────

@pytest.mark.asyncio
async def test_enqueue_idempotent(db_session):
    from app.services.outbound_voice import enqueue_on_start
    conv = await _make_conv(db_session, "T8_AWB")
    item1 = await enqueue_on_start(db_session, conv.id, "T8_AWB", "en")
    await db_session.commit()
    item2 = await enqueue_on_start(db_session, conv.id, "T8_AWB", "en")
    assert item1.id == item2.id  # same row returned


# ── 9. send_reminder_if_due sends at 6h ──────────────────────────────────────

@pytest.mark.asyncio
async def test_reminder_sent_after_6h(db_session):
    from app.services.outbound_voice import enqueue_on_start, send_reminder_if_due
    conv = await _make_conv(db_session, "T9_AWB")
    # Agent message sent 7 hours ago
    fma = datetime.datetime.now(UTC) - datetime.timedelta(hours=7)
    await _add_agent_msg(db_session, conv.id, created_at=fma)
    item = await enqueue_on_start(db_session, conv.id, "T9_AWB", "en", first_message_time=fma)
    await db_session.commit()

    sent = await send_reminder_if_due(db_session)
    assert sent >= 1
    await db_session.refresh(item)
    assert item.reminder_sent_at is not None


# ── 10. Reminder not sent before 6h ──────────────────────────────────────────

@pytest.mark.asyncio
async def test_no_reminder_before_6h(db_session):
    from app.services.outbound_voice import enqueue_on_start, send_reminder_if_due
    conv = await _make_conv(db_session, "T10_AWB")
    # Only 2 hours ago
    fma = datetime.datetime.now(UTC) - datetime.timedelta(hours=2)
    await _add_agent_msg(db_session, conv.id, created_at=fma)
    item = await enqueue_on_start(db_session, conv.id, "T10_AWB", "en", first_message_time=fma)
    await db_session.commit()
    sent = await send_reminder_if_due(db_session)
    assert sent == 0
    await db_session.refresh(item)
    assert item.reminder_sent_at is None


# ── 11. No duplicate reminder ─────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_no_duplicate_reminder(db_session):
    from app.services.outbound_voice import enqueue_on_start, send_reminder_if_due
    conv = await _make_conv(db_session, "T11_AWB")
    fma  = datetime.datetime.now(UTC) - datetime.timedelta(hours=7)
    await _add_agent_msg(db_session, conv.id, created_at=fma)
    item = await enqueue_on_start(db_session, conv.id, "T11_AWB", "en", first_message_time=fma)
    await db_session.commit()
    # First call sends reminder
    await send_reminder_if_due(db_session)
    # Second call must send 0
    sent_again = await send_reminder_if_due(db_session)
    assert sent_again == 0


# ── 12. Reminder skipped for replied conversation ─────────────────────────────

@pytest.mark.asyncio
async def test_reminder_skips_replied_conversation(db_session):
    from app.services.outbound_voice import enqueue_on_start, send_reminder_if_due
    conv = await _make_conv(db_session, "T12_AWB")
    fma  = datetime.datetime.now(UTC) - datetime.timedelta(hours=7)
    await _add_agent_msg(db_session, conv.id, created_at=fma)
    # Customer already replied
    await _add_customer_msg(db_session, conv.id, "Coming tomorrow")
    item = await enqueue_on_start(db_session, conv.id, "T12_AWB", "en", first_message_time=fma)
    await db_session.commit()
    sent = await send_reminder_if_due(db_session)
    assert sent == 0


# ── 13. GET /api/outbound/queue/status/{conv_id} ─────────────────────────────

@pytest.mark.asyncio
async def test_outbound_status_endpoint(client, db_session):
    from app.services.outbound_voice import enqueue_on_start
    conv = await _make_conv(db_session, "T13_AWB")
    fma  = datetime.datetime.now(UTC) - datetime.timedelta(hours=2)
    item = await enqueue_on_start(db_session, conv.id, "T13_AWB", "en", first_message_time=fma)
    await db_session.commit()

    resp = await client.get(f"/api/outbound/queue/status/{conv.id}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["in_queue"] is True
    assert data["status"] == "pending"
    assert data["first_message_at"] is not None
    assert data["eligible_after"] is not None
    assert data["seconds_remaining"] is not None
    assert data["seconds_remaining"] > 0   # 2h elapsed → 10h remaining


# ── 14. refresh respects require_12h=True ────────────────────────────────────

@pytest.mark.asyncio
async def test_refresh_requires_12h(db_session):
    from app.services.outbound_voice import refresh_outbound_queue
    from sqlalchemy import select as sa_select
    conv = await _make_conv(db_session, "T14_AWB")
    # Agent message just 1 hour ago
    fma  = datetime.datetime.now(UTC) - datetime.timedelta(hours=1)
    await _add_agent_msg(db_session, conv.id, created_at=fma)
    await db_session.commit()
    # With require_12h=True the entry is created but notes say "not yet eligible"
    added = await refresh_outbound_queue(db_session, require_12h=True)
    assert added >= 1
    result = await db_session.execute(
        sa_select(OutboundCallQueue).where(OutboundCallQueue.conversation_id == conv.id)
    )
    item = result.scalar_one()
    # Should have a note about not being eligible yet
    assert item.notes is not None
    assert "Eligible after" in item.notes


# ── 15. refresh bypasses timer with require_12h=False ────────────────────────

@pytest.mark.asyncio
async def test_refresh_bypasses_12h(db_session):
    from app.services.outbound_voice import refresh_outbound_queue
    from sqlalchemy import select as sa_select
    conv = await _make_conv(db_session, "T15_AWB")
    await _add_agent_msg(db_session, conv.id)
    await db_session.commit()
    added = await refresh_outbound_queue(db_session, require_12h=False)
    assert added >= 1
    result = await db_session.execute(
        sa_select(OutboundCallQueue).where(OutboundCallQueue.conversation_id == conv.id)
    )
    item = result.scalar_one()
    assert item.notes is None  # no "not yet eligible" note


# ── 16. Agent turn cancels queue on customer reply ───────────────────────────

@pytest.mark.asyncio
async def test_agent_turn_cancels_queue_on_reply(db_session, mock_tms):
    from app.services.outbound_voice import enqueue_on_start
    from app.services.agent import process_turn
    from app.models.schemas import Intent, LLMTurn
    from sqlalchemy import select as sa_select

    conv = await _make_conv(db_session, "T16_AWB")
    await _add_agent_msg(db_session, conv.id)
    item = await enqueue_on_start(db_session, conv.id, "T16_AWB", "en")
    await db_session.commit()
    assert item.status == OutboundCallStatus.PENDING

    # Customer sends a message via process_turn
    llm_turn = LLMTurn(intent=Intent("clarify"), reply="What slot works for you?")
    with patch("app.services.agent.get_llm_turn", AsyncMock(return_value=llm_turn)):
        await process_turn(db_session, mock_tms, conv.id, "I want delivery tomorrow")

    result = await db_session.execute(
        sa_select(OutboundCallQueue).where(OutboundCallQueue.id == item.id)
    )
    updated = result.scalar_one()
    assert updated.status == OutboundCallStatus.SKIPPED, \
        "Queue item must be SKIPPED when customer replies"


# ── 17. POST /api/outbound/reminders/send endpoint ───────────────────────────

@pytest.mark.asyncio
async def test_send_reminders_endpoint(client, db_session):
    resp = await client.post("/api/outbound/reminders/send")
    assert resp.status_code == 200
    data = resp.json()
    assert "sent" in data
    assert isinstance(data["sent"], int)


# ── 18. Reminder text non-empty for all languages ────────────────────────────

@pytest.mark.asyncio
async def test_reminder_text_all_languages(db_session):
    from app.services.outbound_voice import send_reminder_if_due
    from sqlalchemy import select as sa_select

    for lang in ["en", "hi", "ta", "hinglish"]:
        conv = await _make_conv(db_session, f"T18_{lang}", language=lang)
        fma  = datetime.datetime.now(UTC) - datetime.timedelta(hours=7)
        await _add_agent_msg(db_session, conv.id, created_at=fma)
        queue_item = OutboundCallQueue(
            conversation_id=conv.id, awb=f"T18_{lang}",
            language=lang, status=OutboundCallStatus.PENDING,
            first_message_at=fma,
            eligible_after=fma + datetime.timedelta(hours=12),
        )
        db_session.add(queue_item)
    await db_session.commit()

    sent = await send_reminder_if_due(db_session)
    assert sent >= 4  # one per language

    # Verify messages were added to the conversations
    for lang in ["en", "hi", "ta", "hinglish"]:
        result = await db_session.execute(
            sa_select(Message).where(
                Message.conversation_id.in_(
                    sa_select(OutboundCallQueue.conversation_id)
                    .where(OutboundCallQueue.awb == f"T18_{lang}")
                ),
                Message.role == "agent",
            )
        )
        msgs = result.scalars().all()
        # Must have at least one message, and at least one must be non-empty
        assert any(len(m.text) > 0 for m in msgs)


# ── 19. seconds_until_eligible returns 0 when past ───────────────────────────

def test_seconds_until_eligible_zero_when_past():
    import types
    from app.services.outbound_voice import seconds_until_eligible
    # Use a plain namespace — seconds_until_eligible only reads .eligible_after
    item = types.SimpleNamespace(
        eligible_after=datetime.datetime.now(UTC) - datetime.timedelta(hours=1)
    )
    assert seconds_until_eligible(item) == 0.0


def test_seconds_until_eligible_none_when_no_timer():
    import types
    from app.services.outbound_voice import seconds_until_eligible
    item = types.SimpleNamespace(eligible_after=None)
    assert seconds_until_eligible(item) is None


# ── 20. Simulate skips when customer replied while in queue ───────────────────

@pytest.mark.asyncio
async def test_simulate_skips_if_customer_replied_in_queue(client, db_session, mock_tms):
    conv = await _make_conv(db_session, "T20_AWB")
    await _add_agent_msg(db_session, conv.id)
    # Customer replied BEFORE the simulation runs
    await _add_customer_msg(db_session, conv.id)
    item = OutboundCallQueue(
        conversation_id=conv.id, awb="T20_AWB",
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
    mock_tms.reschedule_reattempt.assert_not_called()
