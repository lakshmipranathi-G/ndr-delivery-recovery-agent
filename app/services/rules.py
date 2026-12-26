"""
Deterministic business-rule validation.

All rules here are enforced by code, never delegated to the LLM.
The agent calls validate_turn() before executing any TMS action,
and sanitise_reply() after receiving the LLM's reply text.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from app.models.schemas import Intent, LLMTurn
from app.services.tms_client import validate_reattempt_date, validate_slot


@dataclass
class ValidationResult:
    ok: bool
    reason: str = ""


def validate_turn(turn: LLMTurn, ndr: dict) -> ValidationResult:
    """
    Check the LLM's proposed action against hard business rules.

    Returns ValidationResult(ok=True) if the action is permitted,
    or ValidationResult(ok=False, reason=...) if it must be blocked.
    """
    intent = turn.intent

    if intent == Intent.REATTEMPT:
        if not turn.reattempt_date:
            return ValidationResult(False, "reattempt_date is required")
        if not turn.reattempt_slot:
            return ValidationResult(False, "reattempt_slot is required")
        if not validate_reattempt_date(turn.reattempt_date):
            return ValidationResult(
                False,
                f"Date {turn.reattempt_date} is not in the allowed window "
                "(today to today+3, no Sundays)"
            )
        if not validate_slot(turn.reattempt_slot):
            return ValidationResult(
                False,
                f"Slot '{turn.reattempt_slot}' is not valid (morning/afternoon/evening)"
            )
        return ValidationResult(True)

    if intent == Intent.ADDRESS_UPDATE:
        missing = []
        if not turn.address_line1:
            missing.append("line1")
        if not turn.address_landmark:
            missing.append("landmark")
        if not turn.address_pincode:
            missing.append("pincode")
        if missing:
            return ValidationResult(False, f"Address fields missing: {missing}")
        # pincode serviceability is checked async by the agent (requires TMS call)
        return ValidationResult(True)

    if intent == Intent.PREPAID:
        if ndr.get("payment_mode", "").upper() not in {"COD", "CASH_ON_DELIVERY"}:
            return ValidationResult(
                False, "Prepaid switch only valid for verified COD shipments"
            )
        return ValidationResult(True)

    if intent in {Intent.RTO, Intent.OPT_OUT, Intent.ESCALATE,
                  Intent.CLARIFY, Intent.REDIRECT, Intent.CLOSE_POLITELY,
                  Intent.NO_REPLY, Intent.UNKNOWN}:
        return ValidationResult(True)

    return ValidationResult(False, f"Unknown intent: {intent}")


# ---------------------------------------------------------------------------
# Payment-topic keyword detection
# ---------------------------------------------------------------------------

# Words that indicate the customer is asking about payment.
# Used to decide whether payment content in an LLM reply is legitimate.
_PAYMENT_KEYWORDS_EN = re.compile(
    r"\b(pay|payment|cash|cod|prepaid|online\s+pay|upi|card|amount|price|money|"
    r"rupee|rs\.?|₹|cost|charge|fee|how\s+much)\b",
    re.IGNORECASE,
)

# Hindi / Devanagari payment-related terms
_PAYMENT_KEYWORDS_HI = re.compile(
    r"(पैसे|पैसा|भुगतान|कैश|नकद|राशि|रुपए|रुपये|शुल्क|कीमत|कितना)",
)

# Hinglish / Roman-script Hindi payment terms
_PAYMENT_KEYWORDS_HINGLISH = re.compile(
    r"\b(paise|paisa|cash|payment|cod|kitna|amount|rupaye|rupees)\b",
    re.IGNORECASE,
)


def _customer_asked_about_payment(customer_message: str) -> bool:
    """
    Return True if the customer's message is asking about payment.
    Checked against English, Hindi, and Hinglish patterns.
    """
    return bool(
        _PAYMENT_KEYWORDS_EN.search(customer_message)
        or _PAYMENT_KEYWORDS_HI.search(customer_message)
        or _PAYMENT_KEYWORDS_HINGLISH.search(customer_message)
    )


# ---------------------------------------------------------------------------
# Phrases the LLM injects when it surfaces COD instructions unprompted.
# These are stripped from the reply when the customer did NOT ask about payment.
# The list is intentionally short and precise — we do not strip whole sentences
# about payment mode; we only strip the specific instruction phrases.
# ---------------------------------------------------------------------------

_COD_INSTRUCTION_PATTERNS = [
    # English
    re.compile(r"[^.]*\b(keep|have|prepare|arrange|keep\s+ready)\b[^.]*\b(cash|exact\s+change|money)\b[^.]*[.!?]?", re.IGNORECASE),
    re.compile(r"[^.]*\bcash\s+on\s+delivery\b[^.]*[.!?]?", re.IGNORECASE),
    re.compile(r"[^.]*\bCOD\s+(amount|payment|collection)\b[^.]*[.!?]?", re.IGNORECASE),
    re.compile(r"[^.]*\bplease\s+(pay|have)\s+[^.]*\bcash\b[^.]*[.!?]?", re.IGNORECASE),
    # Hindi — keep cash ready phrases
    re.compile(r"[^।\n]*\b(नकद|कैश)\s*(तैयार|रखें|रखना)[^।\n]*[।!?]?"),
    re.compile(r"[^।\n]*\bभुगतान\s*(के\s+लिए|करें|तैयार)[^।\n]*[।!?]?"),
]


def sanitise_reply(reply: str, intent: Intent, customer_message: str) -> str:
    """
    Deterministic post-LLM guard.

    If the customer did NOT ask about payment AND the intent is NOT payment-
    related (prepaid), strip COD/cash instruction phrases from the reply.

    Does NOT strip payment content when:
    - The customer's message contains payment keywords (they asked about payment).
    - The intent is PREPAID (payment is the purpose of the action).

    Returns the reply unchanged in all legitimate payment scenarios.
    """
    # Payment is the explicit intent — never strip
    if intent == Intent.PREPAID:
        return reply

    # Customer asked about payment — never strip
    if _customer_asked_about_payment(customer_message):
        return reply

    # For all other intents, remove unsolicited COD/cash instruction phrases
    cleaned = reply
    for pattern in _COD_INSTRUCTION_PATTERNS:
        cleaned = pattern.sub("", cleaned)

    # Collapse multiple spaces / blank lines left by removals
    cleaned = re.sub(r"  +", " ", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    cleaned = cleaned.strip()

    # If stripping left an empty reply, return the original rather than
    # returning nothing (the LLM might have legitimately only said payment things
    # for a reason we didn't anticipate — keep the original as a safe fallback)
    if not cleaned:
        logger.warning(
            "sanitise_reply: entire reply was stripped for intent=%s; keeping original",
            intent,
        )
        return reply

    if cleaned != reply:
        logger.info(
            "sanitise_reply: removed unsolicited payment content for intent=%s", intent
        )

    return cleaned


import logging  # noqa: E402  (import at bottom to avoid circular issue with logger use above)
logger = logging.getLogger(__name__)


def contains_opt_out(text: str) -> bool:
    """True if the customer's raw message contains a STOP signal."""
    normalised = text.strip().upper()
    return normalised in {"STOP", "UNSUBSCRIBE", "OPT OUT", "OPT-OUT"}


def is_abusive(text: str) -> bool:
    """
    Lightweight heuristic — real deployments should use a content
    moderation API, but we keep this offline and dependency-free.
    """
    lower = text.lower()
    abuse_signals = [
        "idiot", "stupid", "useless", "moron", "fool", "shut up",
        "pagal", "bakwaas", "bewakoof",
    ]
    return any(sig in lower for sig in abuse_signals)
