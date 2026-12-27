"""
Pydantic schemas used throughout the application.

LLM output is always parsed through these schemas — the LLM never
calls TMS directly and never returns free-form action strings.
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field, field_validator


# ---------------------------------------------------------------------------
# Intents the LLM may return
# ---------------------------------------------------------------------------

class Intent(str, Enum):
    REATTEMPT      = "reattempt"       # customer wants a new delivery slot
    ADDRESS_UPDATE = "address_update"  # customer gives corrected address
    PREPAID        = "prepaid"         # customer wants to pay online
    RTO            = "rto"             # customer refuses / says not ordered
    OPT_OUT        = "opt_out"         # customer says STOP
    ESCALATE       = "escalate"        # customer asks for a human
    CLARIFY        = "clarify"         # agent needs more info
    REDIRECT       = "redirect"        # off-topic, steer back
    CLOSE_POLITELY = "close_politely"  # abusive / no progress possible
    NO_REPLY       = "no_reply"        # customer has not replied yet
    UNKNOWN        = "unknown"         # catch-all


# ---------------------------------------------------------------------------
# Structured LLM output
# ---------------------------------------------------------------------------

class LLMTurn(BaseModel):
    """
    What the LLM returns for every customer message.
    The agent validates this before executing any TMS action.
    """
    intent: Intent
    reply: str = Field(description="The message to send to the customer, in their language")
    # Reattempt fields
    reattempt_date: str | None = Field(None, description="YYYY-MM-DD")
    reattempt_slot: str | None = Field(None, description="morning|afternoon|evening")
    # Address fields
    address_line1: str | None = None
    address_landmark: str | None = None
    address_city: str | None = None
    address_pincode: str | None = None
    # Misc
    rto_reason: str | None = None
    # Estimated token usage for cost tracking (populated by LLM service)
    input_tokens: int = 0
    output_tokens: int = 0

    @field_validator("reattempt_slot")
    @classmethod
    def slot_must_be_valid(cls, v: str | None) -> str | None:
        if v is not None and v not in {"morning", "afternoon", "evening"}:
            raise ValueError(f"Invalid slot: {v}")
        return v


# ---------------------------------------------------------------------------
# Eval API request / response schemas (exact shapes required by evaluator)
# ---------------------------------------------------------------------------

class EvalStartRequest(BaseModel):
    awb: str
    tms_api_key: str


class EvalMessageRequest(BaseModel):
    text: str


class MessageOut(BaseModel):
    text: str


class EvalStartResponse(BaseModel):
    conversation_id: str
    messages: list[MessageOut]


class EvalMessageResponse(BaseModel):
    messages: list[MessageOut]


# ---------------------------------------------------------------------------
# Dashboard / internal schemas
# ---------------------------------------------------------------------------

class ConversationSummary(BaseModel):
    id: str
    awb: str
    brand: str | None
    reason_code: str | None
    status: str
    escalated: bool
    opted_out: bool
    message_count: int
    created_at: str
    updated_at: str


class ConversationDetail(BaseModel):
    id: str
    awb: str
    brand: str | None
    reason_code: str | None
    status: str
    escalated: bool
    opted_out: bool
    ndr_snapshot: dict[str, Any] | None
    estimated_cost_usd: float
    messages: list[dict[str, Any]]
    actions: list[dict[str, Any]]
    created_at: str
    updated_at: str


class DashboardMetrics(BaseModel):
    total_conversations: int
    resolved: int
    rto: int
    opted_out: int
    escalated: int
    no_reply: int
    rescue_rate_pct: float
    total_estimated_cost_usd: float
    avg_cost_per_rescue_usd: float


# ---------------------------------------------------------------------------
# Brand configuration schemas (Phase B)
# ---------------------------------------------------------------------------

class BrandConfigIn(BaseModel):
    brand_name: str
    agent_name: str = "Delivery Assistant"
    tone: str = "empathetic"            # friendly|professional|empathetic|formal
    allowed_languages: str = "en,hi,hinglish,ta"
    allowed_actions: list[str] | str | None = None       # str form is normalized to a list
    restricted_actions: list[str] | str | None = None    # str form is normalized to a list
    greeting: str | None = None
    recovery_instructions: str | None = None
    active: bool = True

    @field_validator("tone")
    @classmethod
    def tone_valid(cls, v: str) -> str:
        valid = {"friendly", "professional", "empathetic", "formal"}
        if v not in valid:
            raise ValueError(f"tone must be one of {valid}")
        return v


class BrandConfigOut(BrandConfigIn):
    id: int
    created_at: str
    updated_at: str


# ---------------------------------------------------------------------------
# Voice call record schemas (Phase B)
# ---------------------------------------------------------------------------

class VoiceCallIn(BaseModel):
    conversation_id: str | None = None
    awb: str | None = None
    language: str | None = None


class VoiceCallUpdate(BaseModel):
    status: str | None = None
    duration_seconds: int | None = None
    transcript: list[dict[str, Any]] | None = None
    outcome: str | None = None


class VoiceCallOut(BaseModel):
    id: int
    conversation_id: str | None
    awb: str | None
    call_type: str
    status: str
    language: str | None
    duration_seconds: int | None
    transcript: list[dict[str, Any]] | None
    outcome: str | None
    started_at: str
    ended_at: str | None


# ---------------------------------------------------------------------------
# Evaluation harness schemas (Phase C)
# ---------------------------------------------------------------------------

class EvalRunOut(BaseModel):
    id: int
    run_at: str
    total_samples: int
    correct: int
    incorrect: int
    skipped: int
    accuracy_pct: float
    breakdown: dict[str, Any] | None


# ---------------------------------------------------------------------------
# Outbound call queue schemas
# ---------------------------------------------------------------------------

class OutboundQueueItemOut(BaseModel):
    """One row from the outbound_call_queue table."""
    id: int
    conversation_id: str
    awb: str
    language: str | None
    status: str           # pending | simulated | skipped | failed
    voice_call_id: int | None
    outcome: str | None
    attempt_count: int
    notes: str | None
    # 12-hour timer fields (all UTC, Z-suffixed)
    first_message_at: str | None   # when the first recovery message was sent
    eligible_after: str | None     # first_message_at + 12 hours
    reminder_sent_at: str | None   # when the 6-hour reminder was sent
    created_at: str
    updated_at: str


class SimulatedCallOut(BaseModel):
    """
    Result of running a simulated outbound call.
    Contains the full transcript and the final recovery outcome.
    """
    queue_item_id: int
    voice_call_id: int | None      # None when the call was skipped before creating a VCR
    conversation_id: str
    awb: str
    language: str
    transcript: list[dict[str, Any]]
    outcome: str
    tms_action_status: str
    duration_seconds: int
    is_simulated: bool = True
    simulation_label: str = "⚠️ SIMULATED CALL — not a real telephone call"



# ---------------------------------------------------------------------------
# Shipment management (Phase 3)
# ---------------------------------------------------------------------------

class ShipmentItem(BaseModel):
    sku: str | None = None
    name: str | None = None
    qty: int | None = None


class ShipmentSummary(BaseModel):
    """
    One row in the shipment management table.
    Phone number is never included — PII policy.
    """
    ndr_id: str
    awb: str
    brand: str | None = None
    reason_code: str | None = None
    courier_remark: str | None = None
    attempt_no: int | None = None
    attempted_at: str | None = None
    payment_mode: str | None = None
    city: str | None = None
    items: list[ShipmentItem] = []
    # Recovery status from our DB (None = no conversation started yet)
    conversation_id: str | None = None
    conversation_status: str | None = None
    escalated: bool = False


class ShipmentDetail(BaseModel):
    """Full detail for one shipment — shown in the detail drawer."""
    ndr_id: str
    awb: str
    brand: str | None = None
    reason_code: str | None = None
    courier_remark: str | None = None
    attempt_no: int | None = None
    attempted_at: str | None = None
    payment_mode: str | None = None
    # Customer portal display fields (optional; absent sources render as None)
    order_id: str | None = None
    customer_name: str | None = None
    expected_delivery_date: str | None = None
    # Address fields (no raw phone)
    address_line1: str | None = None
    address_city: str | None = None
    address_pincode: str | None = None
    items: list[ShipmentItem] = []
    # TMS shipment-level fields (from /v1/shipments/{awb})
    tms_status: str | None = None
    tms_timeline: list[dict[str, Any]] = []
    # DB conversation
    conversation_id: str | None = None
    conversation_status: str | None = None
    escalated: bool = False
    message_count: int = 0
