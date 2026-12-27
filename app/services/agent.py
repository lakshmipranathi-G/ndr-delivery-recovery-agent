"""
NDR Recovery Agent — conversation orchestrator.

Flow per customer turn:
1. Guard checks (opt-out, abusive, off-topic) — deterministic
2. LLM produces a structured LLMTurn
3. Business-rule validator approves or blocks
4. If action needed: validate pincode (address), execute TMS write, verify result
5. Persist messages + action record
6. Return agent reply to caller

The agent never claims success before TMS verification is complete.
"""

from __future__ import annotations

import asyncio
import logging
import uuid
from datetime import datetime
from typing import Any
from weakref import WeakValueDictionary

import pytz
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.models.db_models import (
    ActionRecord,
    ActionStatus,
    Conversation,
    ConversationStatus,
    Message,
)
from app.models.schemas import Intent, LLMTurn
from app.services.llm_service import estimate_cost_usd, estimate_cost_inr, get_llm_turn
from app.services.rules import ValidationResult, contains_opt_out, is_abusive, sanitise_reply, validate_turn
from app.services.tms_client import TMSClient, TMSUncertainError

logger = logging.getLogger(__name__)
IST = pytz.timezone("Asia/Kolkata")

# ---------------------------------------------------------------------------
# Per-conversation lock — prevents duplicate actions from concurrent requests
# on the same conversation_id (e.g. double-click on the Execute button).
# WeakValueDictionary releases entries automatically when the lock is no longer
# held, so memory does not grow unboundedly.
# ---------------------------------------------------------------------------
_conv_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()
_lock_registry_lock = asyncio.Lock()


async def _get_conv_lock(conversation_id: str) -> asyncio.Lock:
    async with _lock_registry_lock:
        lock = _conv_locks.get(conversation_id)
        if lock is None:
            lock = asyncio.Lock()
            _conv_locks[conversation_id] = lock
        return lock


# ---------------------------------------------------------------------------
# Opening message
# ---------------------------------------------------------------------------

def _opening_message(ndr: dict) -> str:
    brand = ndr.get("brand", "our brand")
    name = ndr.get("customer", {}).get("name", "")
    reason = ndr.get("reason_code", "")
    items = ", ".join(i.get("name", "") for i in ndr.get("items", []))
    greeting = f"Hi {name}! " if name else "Hi! "

    if reason == "ADDRESS_ISSUE":
        body = (
            f"Our courier couldn't deliver your {items} from {brand} "
            "because the address seems incorrect. "
            "Could you share the correct house/flat number, a nearby landmark, and your pincode?"
        )
    elif reason == "COD_NOT_READY":
        body = (
            f"Our courier couldn't deliver your {items} from {brand} "
            "as cash wasn't available. "
            "Would you like to switch to online payment, or reschedule for a time that's more convenient?"
        )
    elif reason == "CUSTOMER_REFUSED":
        body = (
            f"Our courier noted that the delivery of your {items} from {brand} was refused. "
            "Could you let us know if you'd like us to try again or if you'd like to cancel?"
        )
    elif reason == "FUTURE_DELIVERY_REQUESTED":
        body = (
            f"Our courier noted that you'd like your {items} from {brand} delivered at a later time. "
            "What date and time slot works best for you? (morning, afternoon, or evening — "
            "available today through the next 3 days, except Sundays)"
        )
    else:  # CUSTOMER_NOT_REACHABLE and others
        body = (
            f"Our courier attempted to deliver your {items} from {brand} but couldn't reach you. "
            "When would you like us to try again? "
            "Please share a preferred date and time (morning/afternoon/evening)."
        )

    return greeting + body


# ---------------------------------------------------------------------------
# Conversation creation
# ---------------------------------------------------------------------------

async def start_conversation(
    db: AsyncSession,
    tms: TMSClient,
    awb: str,
) -> tuple[Conversation, str]:
    """
    Fetch NDR from TMS, create a Conversation row, persist the opening
    agent message, and return (conversation, opening_text).
    """
    ndr = await tms.get_ndr_by_awb(awb)
    if ndr is None:
        # Try fetching via shipment endpoint as fallback
        try:
            ship = await tms.get_shipment(awb)
            ndr = {"awb": awb, "brand": ship.get("brand"), "reason_code": "CUSTOMER_NOT_REACHABLE",
                   "payment_mode": ship.get("payment_mode", "COD"),
                   "customer": ship.get("customer", {}),
                   "address": ship.get("address", {}),
                   "items": ship.get("items", []),
                   "attempt_no": 1, "courier_remark": ""}
        except Exception:
            ndr = {"awb": awb, "reason_code": "CUSTOMER_NOT_REACHABLE",
                   "payment_mode": "unknown", "customer": {}, "address": {}, "items": []}

    # Scrub PII from snapshot before persisting
    safe_ndr = _scrub_pii(ndr)
    safe_ndr["awb"] = awb

    conv_id = uuid.uuid4().hex
    conv = Conversation(
        id=conv_id,
        awb=awb,
        ndr_id=ndr.get("ndr_id"),
        brand=ndr.get("brand"),
        reason_code=ndr.get("reason_code"),
        language=ndr.get("customer", {}).get("preferred_language"),
        ndr_snapshot=safe_ndr,
    )
    db.add(conv)

    opening = _opening_message(ndr)
    msg = Message(conversation_id=conv_id, role="agent", text=opening)
    db.add(msg)
    await db.commit()
    await db.refresh(conv)
    await db.refresh(msg)

    # Record the first-message timestamp and enqueue for the 12-hour workflow.
    # Non-fatal: a failure here must never break conversation creation.
    try:
        from app.services.outbound_voice import enqueue_on_start
        await enqueue_on_start(
            db,
            conversation_id=conv_id,
            awb=awb,
            language=conv.language,
            first_message_time=msg.created_at,
        )
        await db.commit()
    except Exception:
        logger.warning("enqueue_on_start failed for %s — 12-hour timer not set", conv_id,
                       exc_info=True)

    return conv, opening


# ---------------------------------------------------------------------------
# Process a customer turn
# ---------------------------------------------------------------------------

async def process_turn(
    db: AsyncSession,
    tms: TMSClient,
    conversation_id: str,
    customer_text: str,
) -> str:
    """
    Handle one customer message.
    Returns the agent reply text.
    Never returns before TMS write is verified (or escalated).

    A per-conversation lock prevents duplicate actions when the user submits
    the same message more than once concurrently (e.g. double-click).
    """
    lock = await _get_conv_lock(conversation_id)
    async with lock:
        return await _process_turn_locked(db, tms, conversation_id, customer_text)


async def _process_turn_locked(
    db: AsyncSession,
    tms: TMSClient,
    conversation_id: str,
    customer_text: str,
) -> str:
    # Load conversation with messages and actions
    result = await db.execute(
        select(Conversation)
        .where(Conversation.id == conversation_id)
        .options(
            selectinload(Conversation.messages),
            selectinload(Conversation.actions),
        )
    )
    conv = result.scalar_one_or_none()
    if conv is None:
        return "Conversation not found."

    # Hard stop — opted out
    if conv.opted_out:
        return ""  # Send nothing further

    # Hard stop — escalated
    if conv.escalated:
        return "Your query has been passed to our support team. They will reach out to you shortly."

    # Persist customer message
    cust_msg = Message(conversation_id=conversation_id, role="customer", text=customer_text)
    db.add(cust_msg)
    await db.flush()

    # When a customer replies, cancel any pending outbound call for this conversation
    # (non-fatal — import is local to avoid circular imports at module level)
    try:
        from app.services.outbound_voice import cancel_if_replied
        await cancel_if_replied(db, conversation_id)
    except Exception:
        pass  # Never let this block the main conversation flow

    ndr = conv.ndr_snapshot or {}
    awb = conv.awb

    # ---- Guard: opt-out ----
    if contains_opt_out(customer_text):
        reply = await _handle_opt_out(db, tms, conv, awb)
        await db.commit()
        return reply

    # ---- Guard: abusive ----
    if is_abusive(customer_text):
        reply = (
            "We're sorry to hear you're frustrated. "
            "Please contact our support team at support@dellivery.in for further assistance."
        )
        conv.status = ConversationStatus.ESCALATED
        conv.escalated = True
        _add_agent_msg(db, conversation_id, reply)
        await db.commit()
        return reply

    # ---- LLM turn ----
    history = [{"role": m.role, "text": m.text} for m in conv.messages]
    turn: LLMTurn = await get_llm_turn(
        ndr, customer_text, history, brand_name=conv.brand
    )

    # Deterministic post-LLM sanitisation: strip unsolicited payment content
    # when the customer did not ask about payment.
    turn = turn.model_copy(
        update={"reply": sanitise_reply(turn.reply, turn.intent, customer_text)}
    )

    # Accumulate cost
    cost = estimate_cost_usd(turn.input_tokens, turn.output_tokens)
    conv.estimated_cost_usd = (conv.estimated_cost_usd or 0.0) + cost

    # ---- Business rule validation ----
    validation: ValidationResult = validate_turn(turn, ndr)
    if not validation.ok:
        logger.warning("Rule violation for conv %s: %s", conversation_id, validation.reason)
        # Ask for clarification rather than silently failing
        reply = turn.reply or "Could you please provide a bit more detail?"
        _add_agent_msg(db, conversation_id, reply)
        await db.commit()
        return reply

    # ---- Execute TMS action ----
    reply = await _execute_intent(db, tms, conv, turn, awb, ndr)
    await db.commit()
    return reply


# ---------------------------------------------------------------------------
# Intent executors
# ---------------------------------------------------------------------------

async def _execute_intent(
    db: AsyncSession,
    tms: TMSClient,
    conv: Conversation,
    turn: LLMTurn,
    awb: str,
    ndr: dict,
) -> str:
    intent = turn.intent
    conversation_id = conv.id

    if intent == Intent.OPT_OUT:
        return await _handle_opt_out(db, tms, conv, awb)

    if intent == Intent.REATTEMPT:
        return await _handle_reattempt(db, tms, conv, turn, awb)

    if intent == Intent.ADDRESS_UPDATE:
        return await _handle_address(db, tms, conv, turn, awb, ndr)

    if intent == Intent.PREPAID:
        return await _handle_prepaid(db, tms, conv, turn, awb)

    if intent == Intent.RTO:
        return await _handle_rto(db, tms, conv, turn, awb)

    if intent == Intent.ESCALATE:
        conv.status = ConversationStatus.ESCALATED
        conv.escalated = True
        _add_agent_msg(db, conversation_id, turn.reply)
        return turn.reply

    if intent in {Intent.CLARIFY, Intent.REDIRECT, Intent.UNKNOWN}:
        _add_agent_msg(db, conversation_id, turn.reply)
        return turn.reply

    if intent == Intent.CLOSE_POLITELY:
        conv.status = ConversationStatus.ESCALATED
        _add_agent_msg(db, conversation_id, turn.reply)
        return turn.reply

    if intent == Intent.NO_REPLY:
        _add_agent_msg(db, conversation_id, turn.reply)
        return turn.reply

    _add_agent_msg(db, conversation_id, turn.reply)
    return turn.reply


async def _handle_opt_out(
    db: AsyncSession, tms: TMSClient, conv: Conversation, awb: str
) -> str:
    reply = (
        "You've been unsubscribed. We won't send you any further messages about this shipment. "
        "If you change your mind, please contact support@dellivery.in."
    )
    action = ActionRecord(
        conversation_id=conv.id,
        action_type="opt_out",
        payload={},
        status=ActionStatus.PENDING,
    )
    db.add(action)
    await db.flush()

    try:
        result = await tms.opt_out(awb, idempotency_key=f"optout-{conv.id}")
        action.tms_response = result
        action.status = ActionStatus.SUCCESS
    except TMSUncertainError as exc:
        action.status = ActionStatus.UNCERTAIN
        action.notes = str(exc)
        logger.warning("Opt-out uncertain for %s: %s", awb, exc)
    except Exception as exc:
        action.status = ActionStatus.FAILED
        action.notes = str(exc)
        logger.error("Opt-out failed for %s: %s", awb, exc)

    conv.opted_out = True
    conv.status = ConversationStatus.OPT_OUT
    _add_agent_msg(db, conv.id, reply)
    return reply


async def _handle_reattempt(
    db: AsyncSession, tms: TMSClient, conv: Conversation, turn: LLMTurn, awb: str
) -> str:
    action = ActionRecord(
        conversation_id=conv.id,
        action_type="reattempt",
        payload={"date": turn.reattempt_date, "slot": turn.reattempt_slot},
        idempotency_key=f"reattempt-{conv.id}",
        status=ActionStatus.PENDING,
    )
    db.add(action)
    await db.flush()

    try:
        result = await tms.reschedule_reattempt(
            awb,
            delivery_date=turn.reattempt_date,
            slot=turn.reattempt_slot,
            idempotency_key=f"reattempt-{conv.id}",
        )
        action.tms_response = result
        action.status = ActionStatus.SUCCESS
        conv.status = ConversationStatus.RESOLVED
        reply = turn.reply
    except TMSUncertainError as exc:
        action.status = ActionStatus.UNCERTAIN
        action.notes = str(exc)
        reply = (
            "We've requested a re-delivery but couldn't confirm it yet. "
            "Our team will verify and contact you if needed."
        )
        conv.status = ConversationStatus.ESCALATED
        conv.escalated = True
    except Exception as exc:
        action.status = ActionStatus.FAILED
        action.notes = str(exc)
        reply = (
            "Sorry, we couldn't reschedule at this moment. "
            "Please try again or contact support@dellivery.in."
        )

    _add_agent_msg(db, conv.id, reply)
    return reply


async def _handle_address(
    db: AsyncSession, tms: TMSClient, conv: Conversation,
    turn: LLMTurn, awb: str, ndr: dict
) -> str:
    # Pincode serviceability check (deterministic, before write)
    pincode = turn.address_pincode or ""
    if pincode:
        serviceable = await tms.check_pincode(pincode)
        if not serviceable:
            reply = (
                f"Sorry, we don't currently serve pincode {pincode}. "
                "Could you double-check the pincode or provide an alternate delivery address?"
            )
            _add_agent_msg(db, conv.id, reply)
            return reply

    city = turn.address_city or ndr.get("address", {}).get("city", "")
    action = ActionRecord(
        conversation_id=conv.id,
        action_type="address_update",
        payload={
            "line1": turn.address_line1,
            "landmark": turn.address_landmark,
            "city": city,
            "pincode": pincode,
        },
        idempotency_key=f"address-{conv.id}",
        status=ActionStatus.PENDING,
    )
    db.add(action)
    await db.flush()

    try:
        result = await tms.update_address(
            awb,
            line1=turn.address_line1,
            landmark=turn.address_landmark,
            city=city,
            pincode=pincode,
            idempotency_key=f"address-{conv.id}",
        )
        action.tms_response = result
        action.status = ActionStatus.SUCCESS
        conv.status = ConversationStatus.RESOLVED
        reply = turn.reply
    except TMSUncertainError as exc:
        action.status = ActionStatus.UNCERTAIN
        action.notes = str(exc)
        reply = (
            "We've submitted the address update but couldn't confirm it yet. "
            "Our team will verify and reach out if needed."
        )
        conv.status = ConversationStatus.ESCALATED
        conv.escalated = True
    except Exception as exc:
        action.status = ActionStatus.FAILED
        action.notes = str(exc)
        reply = "Sorry, we couldn't update the address right now. Please contact support@dellivery.in."

    _add_agent_msg(db, conv.id, reply)
    return reply


async def _handle_prepaid(
    db: AsyncSession, tms: TMSClient, conv: Conversation, turn: LLMTurn, awb: str
) -> str:
    action = ActionRecord(
        conversation_id=conv.id,
        action_type="prepaid",
        payload={"mode": "prepaid"},
        idempotency_key=f"prepaid-{conv.id}",
        status=ActionStatus.PENDING,
    )
    db.add(action)
    await db.flush()

    try:
        result = await tms.switch_to_prepaid(
            awb, idempotency_key=f"prepaid-{conv.id}"
        )
        action.tms_response = result
        action.status = ActionStatus.SUCCESS
        conv.status = ConversationStatus.RESOLVED
        # Surface payment link if TMS returned one
        link = (result or {}).get("payment_link") or (result or {}).get("link")
        if link:
            reply = (
                f"Great! We've switched your payment to online. "
                f"Please complete the payment here: {link} "
                "Our courier will attempt delivery once payment is confirmed."
            )
        else:
            reply = turn.reply
    except TMSUncertainError as exc:
        action.status = ActionStatus.UNCERTAIN
        action.notes = str(exc)
        reply = (
            "We've requested the payment switch but couldn't confirm it yet. "
            "Our team will follow up with the payment link."
        )
        conv.status = ConversationStatus.ESCALATED
        conv.escalated = True
    except Exception as exc:
        action.status = ActionStatus.FAILED
        action.notes = str(exc)
        reply = "Sorry, we couldn't switch the payment mode right now. Please contact support@dellivery.in."

    _add_agent_msg(db, conv.id, reply)
    return reply


async def _handle_rto(
    db: AsyncSession, tms: TMSClient, conv: Conversation, turn: LLMTurn, awb: str
) -> str:
    reason = turn.rto_reason or "Customer refused delivery"
    action = ActionRecord(
        conversation_id=conv.id,
        action_type="rto",
        payload={"reason": reason},
        idempotency_key=f"rto-{conv.id}",
        status=ActionStatus.PENDING,
    )
    db.add(action)
    await db.flush()

    try:
        result = await tms.mark_rto(
            awb, reason=reason, idempotency_key=f"rto-{conv.id}"
        )
        action.tms_response = result
        action.status = ActionStatus.SUCCESS
        conv.status = ConversationStatus.RTO
        reply = turn.reply
    except TMSUncertainError as exc:
        action.status = ActionStatus.UNCERTAIN
        action.notes = str(exc)
        reply = (
            "We've processed your cancellation request but couldn't confirm it immediately. "
            "Our team will follow up."
        )
        conv.status = ConversationStatus.ESCALATED
        conv.escalated = True
    except Exception as exc:
        action.status = ActionStatus.FAILED
        action.notes = str(exc)
        reply = "Sorry, we couldn't process this right now. Please contact support@dellivery.in."

    _add_agent_msg(db, conv.id, reply)
    return reply


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _add_agent_msg(db: AsyncSession, conversation_id: str, text: str) -> None:
    db.add(Message(conversation_id=conversation_id, role="agent", text=text))


def _scrub_pii(ndr: dict) -> dict:
    """Return a copy of the NDR dict with phone number removed."""
    import copy
    safe = copy.deepcopy(ndr)
    customer = safe.get("customer", {})
    customer.pop("phone", None)
    safe["customer"] = customer
    return safe
