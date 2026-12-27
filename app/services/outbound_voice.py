"""
outbound_voice.py — Simulated outbound AI voice call service.

IMPORTANT: This is a SIMULATION only. No real telephone calls are made.
Every call record is clearly marked with call_type="simulated".

12-HOUR WORKFLOW
================
1. When start_conversation() saves the first agent message, it records
   first_message_at = UTC now on the OutboundCallQueue row (if one is created).
2. eligible_after = first_message_at + 12 hours.
3. At 6 hours: send_reminder_if_due() sends a single reminder message and
   records reminder_sent_at.
4. At 12 hours: refresh_outbound_queue() marks the conversation as eligible
   (status stays PENDING — the operator or auto-trigger runs the simulation).
5. If the customer replies at any point: cancel_if_replied() removes the
   pending queue entry (sets status = SKIPPED).
6. STOP / opted-out conversations are excluded at every step.
"""

from __future__ import annotations

import asyncio
import datetime
import logging
import time
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.db_models import (
    Conversation,
    ConversationStatus,
    Message,
    OutboundCallQueue,
    OutboundCallStatus,
    VoiceCallRecord,
    VoiceCallStatus,
)
from app.services.agent import process_turn
from app.services.tms_client import TMSClient

logger = logging.getLogger(__name__)

UTC = datetime.timezone.utc

# Timer constants (easy to override in tests)
HOURS_TO_ELIGIBLE = 12
HOURS_TO_REMINDER = 6

# Maximum turns in a simulated call
MAX_TURNS = 6

_SUPPORTED_LANGS = {"en", "hi", "ta", "hinglish"}


# ------------------------------------------------------------------
# 12-hour eligibility helpers
# ------------------------------------------------------------------

def _utcnow() -> datetime.datetime:
    """Return current UTC time as a timezone-aware datetime."""
    return datetime.datetime.now(UTC)


def _eligible_after(first_message_at: datetime.datetime) -> datetime.datetime:
    """Return the UTC datetime when the call becomes eligible (first_message_at + 12h)."""
    if first_message_at.tzinfo is None:
        first_message_at = first_message_at.replace(tzinfo=UTC)
    return first_message_at + datetime.timedelta(hours=HOURS_TO_ELIGIBLE)


def _reminder_due_at(first_message_at: datetime.datetime) -> datetime.datetime:
    """Return the UTC datetime when a reminder should be sent (first_message_at + 6h)."""
    if first_message_at.tzinfo is None:
        first_message_at = first_message_at.replace(tzinfo=UTC)
    return first_message_at + datetime.timedelta(hours=HOURS_TO_REMINDER)


def seconds_until_eligible(queue_item: OutboundCallQueue) -> float | None:
    """
    Return seconds remaining until the call is eligible, or None if unknown.
    Returns 0 if already past the threshold.
    """
    if queue_item.eligible_after is None:
        return None
    ea = queue_item.eligible_after
    if ea.tzinfo is None:
        ea = ea.replace(tzinfo=UTC)
    remaining = (ea - _utcnow()).total_seconds()
    return max(0.0, remaining)


# ------------------------------------------------------------------
# Enqueue a new conversation (called from agent.start_conversation)
# ------------------------------------------------------------------

async def enqueue_on_start(
    db: AsyncSession,
    conversation_id: str,
    awb: str,
    language: str | None,
    first_message_time: datetime.datetime | None = None,
) -> OutboundCallQueue | None:
    """
    Create a pending outbound queue entry for a freshly-started conversation.
    Safe to call repeatedly — returns existing row if already queued.

    first_message_time: UTC datetime of the first agent message.
                        Defaults to now.
    """
    # Check for existing entry
    result = await db.execute(
        select(OutboundCallQueue)
        .where(OutboundCallQueue.conversation_id == conversation_id)
    )
    existing = result.scalar_one_or_none()
    if existing is not None:
        return existing

    fma = first_message_time or _utcnow()
    if fma.tzinfo is None:
        fma = fma.replace(tzinfo=UTC)

    item = OutboundCallQueue(
        conversation_id=conversation_id,
        awb=awb,
        language=language or "en",
        status=OutboundCallStatus.PENDING,
        first_message_at=fma,
        eligible_after=_eligible_after(fma),
    )
    db.add(item)
    await db.flush()
    return item


# ------------------------------------------------------------------
# Cancel outbound call when customer replies
# ------------------------------------------------------------------

async def cancel_if_replied(db: AsyncSession, conversation_id: str) -> bool:
    """
    When a customer replies to a conversation, remove it from the pending
    outbound queue. Only cancels PENDING items — does not affect SIMULATED rows.

    Returns True if an item was cancelled.
    """
    result = await db.execute(
        select(OutboundCallQueue)
        .where(
            OutboundCallQueue.conversation_id == conversation_id,
            OutboundCallQueue.status == OutboundCallStatus.PENDING,
        )
    )
    item = result.scalar_one_or_none()
    if item is None:
        return False
    item.status = OutboundCallStatus.SKIPPED
    item.notes  = "Customer replied — outbound call cancelled"
    # No commit here; caller (agent.py) commits after the full turn
    return True


# ------------------------------------------------------------------
# Send 6-hour reminder
# ------------------------------------------------------------------

async def send_reminder_if_due(db: AsyncSession, max_items: int = 50) -> int:
    """
    For every PENDING queue item where:
    - reminder_sent_at is NULL (no reminder sent yet)
    - first_message_at + 6h has passed
    - Customer has NOT replied (conversation still has no customer messages)
    - Customer has NOT opted out

    Send a reminder message in the conversation.
    Returns count of reminders sent.
    """
    now = _utcnow()
    result = await db.execute(
        select(OutboundCallQueue)
        .where(
            OutboundCallQueue.status == OutboundCallStatus.PENDING,
            OutboundCallQueue.reminder_sent_at == None,  # noqa: E711
            OutboundCallQueue.first_message_at != None,  # noqa: E711
        )
        .limit(max_items)
    )
    items = result.scalars().all()

    sent = 0
    for item in items:
        fma = item.first_message_at
        if fma is None:
            continue
        if fma.tzinfo is None:
            fma = fma.replace(tzinfo=UTC)
        if now < _reminder_due_at(fma):
            continue  # 6 hours not elapsed yet

        # Reload conversation to check for customer reply and opt-out
        conv_result = await db.execute(
            select(Conversation)
            .where(Conversation.id == item.conversation_id)
            .options(selectinload(Conversation.messages))
        )
        conv = conv_result.scalar_one_or_none()
        if conv is None or conv.opted_out or conv.status not in {ConversationStatus.OPEN}:
            item.status = OutboundCallStatus.SKIPPED
            item.notes  = "Cancelled before reminder (opted-out or already resolved)"
            continue

        # Check for customer reply
        customer_msgs = [m for m in conv.messages if m.role == "customer"]
        if customer_msgs:
            item.status = OutboundCallStatus.SKIPPED
            item.notes  = "Customer replied — reminder not needed"
            continue

        # Send the reminder
        reminder_texts = {
            "en":       "Hi! Just a reminder — your delivery is waiting. Would you like to reschedule? Reply with a date and time (morning / afternoon / evening).",
            "hi":       "नमस्ते! याद दिलाना चाहते हैं — आपकी डिलीवरी प्रतीक्षा में है। क्या आप दोबारा समय तय करना चाहेंगे?",
            "ta":       "வணக்கம்! உங்கள் டெலிவரி காத்திருக்கிறது. மீண்டும் முயற்சி செய்யலாமா?",
            "hinglish": "Hi! Reminder — aapki delivery wait kar rahi hai. Kya aap dobara time fix karna chahenge?",
        }
        lang    = item.language or "en"
        reminder = reminder_texts.get(lang, reminder_texts["en"])

        db.add(Message(conversation_id=conv.id, role="agent", text=reminder))
        item.reminder_sent_at = now
        sent += 1

    if sent:
        await db.commit()

    return sent


# ------------------------------------------------------------------
# Refresh queue — enforce 12-hour rule
# ------------------------------------------------------------------

async def refresh_outbound_queue(
    db: AsyncSession,
    *,
    require_12h: bool = True,
) -> int:
    """
    Scan OPEN conversations for no-reply customers and add/update queue entries.

    With require_12h=True (production default):
    - Only adds conversations where first_message_at + 12h has elapsed.
    - If the conversation was just started, creates the queue entry with status=PENDING
      but it will only be shown as 'eligible' once the timer expires.
    - If 12h have NOT elapsed, the entry is created with a note about the timer.

    With require_12h=False (useful for immediate testing):
    - All no-reply OPEN conversations are made eligible immediately.

    In both cases: replied, opted-out, resolved conversations are excluded.
    Returns count of newly added rows.
    """
    now = _utcnow()

    # Existing queue conversation IDs
    existing = await db.execute(select(OutboundCallQueue.conversation_id))
    existing_ids = {r[0] for r in existing.all()}

    stmt = (
        select(Conversation)
        .options(selectinload(Conversation.messages))
        .where(
            Conversation.status == ConversationStatus.OPEN,
            Conversation.opted_out == False,  # noqa: E712
        )
    )
    result = await db.execute(stmt)
    convs = result.scalars().all()

    added = 0
    for conv in convs:
        if conv.id in existing_ids:
            # Already in queue — check if customer replied while pending
            q_result = await db.execute(
                select(OutboundCallQueue)
                .where(
                    OutboundCallQueue.conversation_id == conv.id,
                    OutboundCallQueue.status == OutboundCallStatus.PENDING,
                )
            )
            pending_item = q_result.scalar_one_or_none()
            if pending_item:
                customer_msgs = [m for m in conv.messages if m.role == "customer"]
                if customer_msgs:
                    pending_item.status = OutboundCallStatus.SKIPPED
                    pending_item.notes  = "Customer replied — removed from queue"
            continue

        # Only eligible = no customer reply yet
        customer_msgs = [m for m in conv.messages if m.role == "customer"]
        if customer_msgs:
            continue

        # Determine first_message_at from the earliest agent message
        agent_msgs = sorted(
            [m for m in conv.messages if m.role == "agent"],
            key=lambda m: m.created_at or datetime.datetime.min,
        )
        fma = None
        if agent_msgs and agent_msgs[0].created_at:
            fma = agent_msgs[0].created_at
            if fma.tzinfo is None:
                fma = fma.replace(tzinfo=UTC)

        if fma is None:
            fma = now

        ea = _eligible_after(fma)
        is_eligible_now = (not require_12h) or (now >= ea)

        lang = conv.language or "en"
        notes = None if is_eligible_now else f"Eligible after {ea.strftime('%Y-%m-%dT%H:%M:%SZ')}"

        queue_item = OutboundCallQueue(
            conversation_id=conv.id,
            awb=conv.awb,
            language=lang,
            status=OutboundCallStatus.PENDING,
            first_message_at=fma,
            eligible_after=ea,
            notes=notes,
        )
        db.add(queue_item)
        existing_ids.add(conv.id)
        added += 1

    if added:
        await db.commit()

    return added


# ------------------------------------------------------------------
# Customer persona system prompt
# ------------------------------------------------------------------

_PERSONA_SYSTEM = """\
You are playing the role of an Indian mobile customer who has received a call from a delivery agent.
Your shipment failed delivery. The agent will speak to you first; you respond naturally.

LANGUAGE: Respond ONLY in the language specified. Use natural, conversational phrasing.
- en: Respond in English.
- hi: Respond in Hindi using Devanagari script only. Example: "हाँ, कल सुबह ठीक रहेगा।"
- ta: Respond in Tamil using Tamil script only. Example: "ஆமாம், நாளை காலை சரி."
- hinglish: Respond in Hinglish (Roman-script Hindi mixed with English). Example: "Haan bhai, kal subah theek hai."

PERSONALITY: Be cooperative but realistic. Choose ONE scenario from:
1. Reattempt: "I was not home. Tomorrow morning is fine."
2. Address correction: Provide a corrected address with flat/house, landmark, and pincode.
3. Refuse (RTO): "I never ordered this. Please return it."
4. No cash (COD): "I can pay online."

Keep your response to 1–2 sentences. Do not break character. Do not add explanations or commentary.
Reply ONLY with the customer's spoken words — no stage directions, no quotes.
"""


async def _generate_customer_reply(
    agent_message: str,
    language: str,
    scenario_hint: str,
    history: list[dict[str, str]],
) -> str:
    from app.services.llm_service import _get_client
    from app.core.config import settings
    from google.genai import types as genai_types

    lang = language if language in _SUPPORTED_LANGS else "en"

    history_text = ""
    if history:
        history_text = "Conversation so far:\n"
        for h in history[-4:]:
            role = "Agent" if h["role"] == "agent" else "You"
            history_text += f"{role}: {h['text']}\n"
        history_text += "\n"

    user_content = (
        f"Language: {lang}\n"
        f"Scenario hint: {scenario_hint}\n"
        f"{history_text}"
        f"Agent just said: {agent_message}\n"
        f"Your response as the customer:"
    )

    fallbacks = {
        "en":       "I was not home, please come tomorrow morning.",
        "hi":       "मैं घर पर नहीं था, कल सुबह आ जाइए।",
        "ta":       "நான் வீட்டில் இல்லை, நாளை காலை வாருங்கள்.",
        "hinglish": "Main ghar pe nahi tha, kal subah aa jao.",
    }

    try:
        client = _get_client()
        resp = await client.aio.models.generate_content(
            model=settings.gemini_model,
            contents=user_content,
            config=genai_types.GenerateContentConfig(
                system_instruction=_PERSONA_SYSTEM,
                temperature=0.7,
            ),
        )
        text = (resp.text or "").strip()
        return text if text else fallbacks.get(lang, fallbacks["en"])
    except Exception as exc:
        logger.warning("Customer persona generation failed: %s — using fallback", exc)
        return fallbacks.get(lang, fallbacks["en"])


def _pick_scenario(ndr: dict[str, Any]) -> str:
    reason = (ndr.get("reason_code") or "").upper()
    hints = {
        "ADDRESS_ISSUE":             "address correction",
        "COD_NOT_READY":             "switch to prepaid payment",
        "CUSTOMER_REFUSED":          "refuse the order (RTO)",
        "FUTURE_DELIVERY_REQUESTED": "request reattempt for tomorrow morning",
        "CUSTOMER_NOT_REACHABLE":    "request reattempt for tomorrow morning",
    }
    return hints.get(reason, "request reattempt for tomorrow morning")


# ------------------------------------------------------------------
# Main simulation entry point
# ------------------------------------------------------------------

async def run_simulated_call(
    db: AsyncSession,
    queue_item: OutboundCallQueue,
    tms: TMSClient,
) -> dict[str, Any]:
    """
    Run a full simulated outbound call for the given queue item.
    Never makes a real telephone call.
    """
    start_ts = time.monotonic()

    result = await db.execute(
        select(Conversation)
        .where(Conversation.id == queue_item.conversation_id)
        .options(selectinload(Conversation.messages))
    )
    conv = result.scalar_one_or_none()
    if conv is None:
        queue_item.status = OutboundCallStatus.FAILED
        queue_item.notes  = "Conversation not found"
        await db.commit()
        raise ValueError(f"Conversation {queue_item.conversation_id} not found")

    if conv.opted_out:
        queue_item.status = OutboundCallStatus.SKIPPED
        queue_item.notes  = "Customer has opted out"
        await db.commit()
        return _empty_outcome(queue_item, "skipped — opted out", 0)

    if conv.status in {ConversationStatus.RESOLVED, ConversationStatus.RTO}:
        queue_item.status = OutboundCallStatus.SKIPPED
        queue_item.notes  = f"Already {conv.status.value}"
        await db.commit()
        return _empty_outcome(queue_item, f"skipped — {conv.status.value}", 0)

    # Safety: if customer has since replied, skip the call
    customer_msgs = [m for m in conv.messages if m.role == "customer"]
    if customer_msgs:
        queue_item.status = OutboundCallStatus.SKIPPED
        queue_item.notes  = "Customer replied before call ran"
        await db.commit()
        return _empty_outcome(queue_item, "skipped — customer already replied", 0)

    vcr = VoiceCallRecord(
        conversation_id=conv.id,
        awb=queue_item.awb,
        call_type="simulated",
        status=VoiceCallStatus.IN_PROGRESS,
        language=queue_item.language or conv.language or "en",
        transcript=[],
    )
    db.add(vcr)
    await db.flush()

    transcript: list[dict[str, str]] = []
    ndr      = conv.ndr_snapshot or {}
    lang     = queue_item.language or conv.language or "en"
    scenario = _pick_scenario(ndr)
    final_outcome     = "no_outcome"
    tms_action_status = "skipped"

    items = ", ".join(i.get("name", "") for i in ndr.get("items", []))
    brand = ndr.get("brand", "our brand")
    name  = ndr.get("customer", {}).get("name", "")

    opening_lines = {
        "en":       f"Hello{' ' + name if name else ''}! This is a call from {brand} delivery service. Our courier was unable to deliver your {items or 'package'}. How can we help you reschedule?",
        "hi":       f"नमस्ते{' ' + name if name else ''}! मैं {brand} डिलीवरी सेवा से बोल रहा हूँ। हमारे कूरियर आपका {items or 'पार्सल'} डिलीवर नहीं कर पाए। क्या हम दोबारा समय तय कर सकते हैं?",
        "ta":       f"வணக்கம்{' ' + name if name else ''}! நான் {brand} டெலிவரி சேவையிலிருந்து பேசுகிறேன். உங்கள் {items or 'பொருள்'} டெலிவர் செய்ய முடியவில்லை. மீண்டும் முயற்சிக்கலாமா?",
        "hinglish": f"Hello{' ' + name if name else ''}! Main {brand} delivery service se bol raha hoon. Hamara courier aapka {items or 'parcel'} deliver nahi kar paya. Kya hum dobara time fix kar sakte hain?",
    }
    agent_opening = opening_lines.get(lang, opening_lines["en"])

    _add_transcript(transcript, "agent", agent_opening)
    db.add(Message(conversation_id=conv.id, role="agent",
                   text=f"[SIMULATED CALL] {agent_opening}"))
    await db.flush()

    call_history: list[dict[str, str]] = [{"role": "agent", "text": agent_opening}]
    current_agent_msg = agent_opening

    for _turn_num in range(MAX_TURNS):
        customer_text = await _generate_customer_reply(
            current_agent_msg, lang, scenario, call_history
        )
        _add_transcript(transcript, "customer", customer_text)
        call_history.append({"role": "customer", "text": customer_text})

        agent_reply = await process_turn(db, tms, conv.id, customer_text)

        if not agent_reply:
            _add_transcript(transcript, "agent", "(call ended — customer opted out)")
            final_outcome     = "opt_out"
            tms_action_status = "success"
            break

        _add_transcript(transcript, "agent", agent_reply)
        call_history.append({"role": "agent", "text": agent_reply})
        current_agent_msg = agent_reply

        await db.refresh(conv)
        terminal = {
            ConversationStatus.RESOLVED:  ("reattempt_or_recovery", "success"),
            ConversationStatus.RTO:       ("rto",                   "success"),
            ConversationStatus.OPT_OUT:   ("opt_out",               "success"),
            ConversationStatus.ESCALATED: ("escalated",             "uncertain"),
        }
        if conv.status in terminal:
            final_outcome, tms_action_status = terminal[conv.status]
            final_outcome = _infer_outcome(conv)
            break

    duration = int(time.monotonic() - start_ts)

    vcr.status           = VoiceCallStatus.COMPLETED
    vcr.duration_seconds = duration
    vcr.transcript       = transcript
    vcr.outcome          = final_outcome
    vcr.ended_at         = _utcnow()

    queue_item.status        = OutboundCallStatus.SIMULATED
    queue_item.voice_call_id = vcr.id
    queue_item.outcome       = final_outcome
    queue_item.attempt_count = (queue_item.attempt_count or 0) + 1

    await db.commit()

    return {
        "queue_item_id":    queue_item.id,
        "voice_call_id":    vcr.id,
        "conversation_id":  conv.id,
        "awb":              queue_item.awb,
        "language":         lang,
        "transcript":       transcript,
        "outcome":          final_outcome,
        "tms_action_status":tms_action_status,
        "duration_seconds": duration,
        "is_simulated":     True,
        "simulation_label": "⚠️ SIMULATED CALL — not a real telephone call",
    }


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _add_transcript(transcript: list[dict[str, str]], role: str, text: str) -> None:
    transcript.append({
        "role": role, "text": text,
        "ts": _utcnow().strftime("%Y-%m-%dT%H:%M:%SZ"),
    })


def _infer_outcome(conv: Conversation) -> str:
    return {
        ConversationStatus.RESOLVED:  "reattempt_or_recovery",
        ConversationStatus.RTO:       "rto",
        ConversationStatus.OPT_OUT:   "opt_out",
        ConversationStatus.ESCALATED: "escalated",
    }.get(conv.status, "no_outcome")


def _empty_outcome(queue_item: OutboundCallQueue, reason: str, duration: int) -> dict[str, Any]:
    return {
        "queue_item_id":    queue_item.id,
        "voice_call_id":    None,
        "conversation_id":  queue_item.conversation_id,
        "awb":              queue_item.awb,
        "language":         queue_item.language or "en",
        "transcript":       [],
        "outcome":          reason,
        "tms_action_status":"skipped",
        "duration_seconds": duration,
        "is_simulated":     True,
        "simulation_label": "⚠️ SIMULATED CALL — not a real telephone call",
    }
