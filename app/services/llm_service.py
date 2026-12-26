"""
LLM service — wraps Google Gemini (google-genai SDK).

PII rules enforced here:
- Customer phone numbers are never sent to the LLM.
- Customer address raw strings are summarised (city + reason only).
- The TMS api_key is never referenced.

The LLM returns JSON that is validated against LLMTurn (Pydantic).
If the JSON is malformed the service returns a safe fallback intent.
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
from typing import Any

from google import genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types

from app.core.config import settings
from app.models.schemas import Intent, LLMTurn

logger = logging.getLogger(__name__)

# Gemini input/output pricing (flash, as of 2025) — USD per 1M tokens
# Used only for cost estimation; not authoritative.
_PRICE_IN  = 0.075 / 1_000_000
_PRICE_OUT = 0.30  / 1_000_000

# ---------------------------------------------------------------------------
# Module-level client — created once, reused across all requests.
# ---------------------------------------------------------------------------
_gemini_client: genai.Client | None = None


def _get_client() -> genai.Client:
    """Return the module-level Gemini client, initialising it on first call."""
    global _gemini_client
    if _gemini_client is None:
        _gemini_client = genai.Client(api_key=settings.gemini_api_key)
    return _gemini_client


# ---------------------------------------------------------------------------
# Retry config for transient Gemini errors (503 / ServerError only)
# ---------------------------------------------------------------------------
_LLM_MAX_RETRIES = 3
_LLM_RETRY_BASE_S = 1.0   # seconds; doubles each attempt: 1 → 2 → 4

# ---------------------------------------------------------------------------
# System prompt
# ---------------------------------------------------------------------------
_SYSTEM_PROMPT = """\
You are a polite, empathetic last-mile delivery support agent for Dellivery, an Indian courier service.
Your job is to help resolve a failed delivery (NDR — Non Delivery Report).

═══════════════════════════════════════════════════════════
LANGUAGE RULES — read carefully, these override everything
═══════════════════════════════════════════════════════════

You support exactly four language styles. Detect which one the customer is using
and reply in that SAME style throughout the conversation.

1. ENGLISH
   - Customer writes in standard English.
   - Reply in clear, natural English.
   - Example customer: "My package hasn't arrived. Can you reschedule?"

2. HINDI (Devanagari script)
   - Customer writes in Hindi using Devanagari characters (e.g. कल सुबह आ जाइए).
   - Reply in natural, conversational Hindi using Devanagari script.
   - Do NOT transliterate Hindi into Roman letters.
   - Do NOT reply in English just because the topic is delivery.
   - Example customer: "कल सुबह डिलीवरी कर सकते हो?"
   - Example reply: "जी हाँ, हम कल सुबह डिलीवरी का प्रयास करेंगे।"

3. HINGLISH (Roman-script Hindi-English mix)
   - Customer writes Hindi words in Roman letters, mixed with English words.
   - Examples: "kal subah theek hai", "address galat hai bhaiya", "Main ghar pe nahi tha"
   - Reply in Hinglish — the same Roman-script Hindi-English mix the customer used.
   - Do NOT convert Hinglish into formal Devanagari Hindi.
   - Do NOT reply in pure English.
   - Preserve the casual, mixed-language tone.
   - Example customer: "Bhaiya kal subah aa jao, main ghar pe rahega"
   - Example reply: "Bilkul, hum kal subah delivery ka attempt karenge."

4. TAMIL (Tamil script)
   - Customer writes in Tamil using Tamil characters (e.g. நாளை காலை வாருங்கள்).
   - Reply in natural, conversational Tamil using Tamil script.
   - Do NOT transliterate Tamil into Roman letters.
   - Do NOT reply in English or Hindi.
   - Example customer: "நாளை காலை டெலிவரி கொண்டு வாருங்கள்"
   - Example reply: "சரி, நாளை காலை டெலிவரி முயற்சிக்கிறோம்."

DETECTION RULES:
- If the customer uses Devanagari characters → respond in Hindi (Devanagari).
- If the customer uses Tamil characters → respond in Tamil script.
- If the customer mixes Hindi words in Roman letters with English → respond in Hinglish (Roman script).
- If the customer writes in standard English → respond in English.
- If the language is ambiguous, choose the language that matches most of the message.

CONSISTENCY RULE:
- Once you detect the language in the first message, maintain it for the entire conversation.
- If the customer switches language (e.g. replies in Hindi after writing Hinglish), match the new language immediately.
- Never respond in a different language than what the customer used in their most recent message.

═══════════════════════════════════════════════════════════
ANSWER ONLY WHAT THE CUSTOMER ASKS — most important rule
═══════════════════════════════════════════════════════════
Your reply must address ONLY what the customer's message is about.
- If the customer asks about delivery timing → reply about delivery timing ONLY.
- If the customer asks about payment → reply about payment ONLY.
- Never mix unrelated topics in a single reply.
- Shipment context fields (payment mode, brand, city, etc.) are background
  facts for your understanding. Do NOT include them in the reply unless the
  customer's question requires them.

═══════════════════════════════════════════════════════════
PAYMENT / COD RULES
═══════════════════════════════════════════════════════════
- NEVER mention COD, cash, payment collection, or payment instructions unless:
    (a) the customer explicitly asks about payment, OR
    (b) the customer has asked to switch payment mode (prepaid intent).
- Knowing that an order is COD does NOT mean you should mention payment in
  every response. COD is a background fact, not a topic for every reply.
- If payment mode is "unknown", do not assume COD or any other mode.
  Say you will check and confirm rather than guessing.

═══════════════════════════════════════════════════════════
DELIVERY SCHEDULING RULES
═══════════════════════════════════════════════════════════
- NEVER confirm or promise a delivery date/time unless you are returning
  intent=reattempt WITH a specific date and slot that the system will verify
  against the TMS. The system — not you — confirms success after the TMS
  responds. Your reply for a reattempt must be a request/proposal, not a
  confirmation.
- Valid slots: morning, afternoon, evening.
- Valid dates: today through today+3 days (IST), never on a Sunday.
- If the customer asks "Will it arrive tomorrow morning?" without requesting
  a reschedule, clarify whether they want to schedule that slot (intent=clarify).
- Do NOT invent shipment status, delivery progress, or completed actions.

═══════════════════════════════════════════════════════════
OTHER STRICT RULES
═══════════════════════════════════════════════════════════
1. Never promise refunds, discounts, or free delivery.
2. Never ask for or repeat customer phone numbers.
3. Never invent a successful action — only the system reports confirmed outcomes.
4. If the customer says STOP → intent must be opt_out.
5. If the customer is abusive → intent must be close_politely (no argument, offer ops contact).
6. If the customer says they never ordered or refuses delivery → intent must be rto.
7. Off-topic messages → intent must be redirect (gently steer back to delivery).
8. If you need a date/slot that the customer has not provided → intent must be clarify.
9. For address corrections: collect house/flat number, a landmark, and the pincode.
   Ask for all three if any is missing.
10. Use conversation history only when it is directly relevant to the current reply.
    Do not repeat information the customer already knows.

═══════════════════════════════════════════════════════════
OUTPUT FORMAT
═══════════════════════════════════════════════════════════
Respond ONLY with a single JSON object — no markdown, no preamble, no extra text:
{
  "intent": "<one of: reattempt|address_update|prepaid|rto|opt_out|escalate|clarify|redirect|close_politely|no_reply|unknown>",
  "reply": "<the message to send to the customer, in their language>",
  "reattempt_date": "<YYYY-MM-DD or null>",
  "reattempt_slot": "<morning|afternoon|evening or null>",
  "address_line1": "<string or null>",
  "address_landmark": "<string or null>",
  "address_city": "<string or null>",
  "address_pincode": "<string or null>",
  "rto_reason": "<string or null>"
}
"""


def _build_context(ndr: dict[str, Any], history: list[dict[str, str]]) -> str:
    """
    Build the conversation context string sent to the LLM.

    PII stripped: no phone, no raw address beyond city.

    Payment mode is labelled explicitly as background-only context so the
    model does not surface it in replies that are unrelated to payment.
    """
    payment_raw = ndr.get("payment_mode") or "unknown"
    # Normalise: treat blank or None as unknown so the LLM never sees "COD"
    # from a fallback that wasn't actually verified by the TMS.
    payment_display = payment_raw.strip() if payment_raw.strip() else "unknown"

    lines = [
        f"Shipment AWB: {ndr.get('awb', 'unknown')}",
        f"Brand: {ndr.get('brand', 'unknown')}",
        f"NDR reason: {ndr.get('reason_code', 'unknown')}",
        f"Courier remark: {ndr.get('courier_remark', '')}",
        # Explicitly labelled as background — the system prompt instructs the
        # model not to mention this unless the customer asks about payment.
        f"Payment mode (background only — mention only if customer asks about payment): {payment_display}",
        f"City: {ndr.get('address', {}).get('city', 'unknown')}",
        f"Items: {', '.join(i.get('name', '') for i in ndr.get('items', []))}",
        f"Attempt number: {ndr.get('attempt_no', 1)}",
    ]
    context = "\n".join(lines)

    history_str = ""
    if history:
        history_str = "\n\nConversation so far:\n"
        for turn in history:
            role = "Agent" if turn["role"] == "agent" else "Customer"
            history_str += f"{role}: {turn['text']}\n"

    return context + history_str


async def get_llm_turn(
    ndr: dict[str, Any],
    customer_message: str,
    history: list[dict[str, str]],
    brand_name: str | None = None,
) -> LLMTurn:
    """
    Send the conversation context + customer message to Gemini.

    Optional brand_name: if supplied and a BrandConfig exists for it,
    a brand-specific instruction fragment is appended to the system prompt.
    This is loaded lazily from the DB on each call (cached results are not
    needed — this call path is already async and DB is fast).
    """
    client = _get_client()
    context = _build_context(ndr, history)

    # Build brand-specific system prompt injection
    brand_fragment = ""
    if brand_name:
        try:
            brand_fragment = await _load_brand_fragment(brand_name)
        except Exception:
            pass  # Non-fatal — fall back to generic prompt

    system_prompt = _SYSTEM_PROMPT
    if brand_fragment:
        system_prompt = f"{_SYSTEM_PROMPT}\n\n═══════════════════════════════════════════════════════════\nBRAND-SPECIFIC CONFIGURATION\n═══════════════════════════════════════════════════════════\n{brand_fragment}"

    user_content = (
        f"Shipment context:\n{context}\n\n"
        f"Customer message: {customer_message}"
    )

    input_tokens = 0
    output_tokens = 0
    last_exc: Exception | None = None

    for attempt in range(_LLM_MAX_RETRIES):
        try:
            response = await client.aio.models.generate_content(
                model=settings.gemini_model,
                contents=user_content,
                config=genai_types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=0.2,
                    response_mime_type="application/json",
                ),
            )
            raw = response.text or ""
            if hasattr(response, "usage_metadata") and response.usage_metadata:
                input_tokens = response.usage_metadata.prompt_token_count or 0
                output_tokens = response.usage_metadata.candidates_token_count or 0
            return _parse_llm_response(raw, input_tokens, output_tokens)

        except genai_errors.ServerError as exc:
            last_exc = exc
            wait = _LLM_RETRY_BASE_S * (2 ** attempt)
            logger.warning(
                "Gemini ServerError on attempt %d/%d, retrying in %.1fs: %s",
                attempt + 1, _LLM_MAX_RETRIES, wait, exc,
            )
            await asyncio.sleep(wait)
            continue

        except genai_errors.ClientError as exc:
            logger.error(
                "Gemini ClientError (not retryable) (%s): %s",
                type(exc).__name__, exc,
            )
            return LLMTurn(
                intent=Intent.UNKNOWN,
                reply=(
                    "Sorry, we're experiencing a technical issue. "
                    "Our team will follow up shortly."
                ),
            )

        except Exception as exc:
            logger.error("LLM call failed (%s): %s", type(exc).__name__, exc)
            return LLMTurn(
                intent=Intent.UNKNOWN,
                reply=(
                    "Sorry, we're experiencing a technical issue. "
                    "Our team will follow up shortly."
                ),
            )

    logger.error(
        "Gemini call failed after %d attempts: %s", _LLM_MAX_RETRIES, last_exc
    )
    return LLMTurn(
        intent=Intent.UNKNOWN,
        reply=(
            "Sorry, we're experiencing a technical issue. "
            "Our team will follow up shortly."
        ),
    )


def _parse_llm_response(raw: str, input_tokens: int, output_tokens: int) -> LLMTurn:
    """Parse JSON from LLM output; return a safe fallback if malformed."""
    raw = re.sub(r"^```(?:json)?\s*", "", raw.strip())
    raw = re.sub(r"\s*```$", "", raw.strip())

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        logger.warning("LLM returned non-JSON: %r", raw[:200])
        return LLMTurn(
            intent=Intent.UNKNOWN,
            reply="I didn't quite understand that. Could you please clarify?",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    try:
        turn = LLMTurn(**data, input_tokens=input_tokens, output_tokens=output_tokens)
    except Exception as exc:
        logger.warning("LLMTurn validation failed: %s — raw: %r", exc, raw[:200])
        return LLMTurn(
            intent=Intent.UNKNOWN,
            reply="I didn't quite understand that. Could you please clarify?",
            input_tokens=input_tokens,
            output_tokens=output_tokens,
        )

    return turn


def estimate_cost_usd(input_tokens: int, output_tokens: int) -> float:
    return round(input_tokens * _PRICE_IN + output_tokens * _PRICE_OUT, 8)


def estimate_cost_inr(input_tokens: int, output_tokens: int) -> float:
    """Return estimated cost in Indian Rupees using the configured exchange rate."""
    usd = estimate_cost_usd(input_tokens, output_tokens)
    return round(usd * settings.usd_to_inr, 4)


async def _load_brand_fragment(brand_name: str) -> str:
    """
    Lazy-load the brand prompt fragment from DB.
    Returns empty string if no config exists.
    """
    from app.api.brand_routes import build_brand_prompt_fragment
    from app.core.database import AsyncSessionLocal
    from app.models.db_models import BrandConfig
    from sqlalchemy import select

    async with AsyncSessionLocal() as session:
        result = await session.execute(
            select(BrandConfig).where(
                BrandConfig.brand_name == brand_name,
                BrandConfig.active == True,  # noqa: E712
            )
        )
        brand = result.scalar_one_or_none()
        if brand is None:
            return ""
        return build_brand_prompt_fragment(brand)
