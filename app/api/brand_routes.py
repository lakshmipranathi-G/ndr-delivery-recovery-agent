"""
Brand configuration, voice call records, and evaluation harness routes.

Endpoints:
  GET/POST   /api/brands
  GET/PUT    /api/brands/{brand_name}
  GET        /api/brands/{brand_name}/prompt-preview  (shows injected prompt, no secrets)

  POST       /api/voice/sessions          start a browser voice session
  PATCH      /api/voice/sessions/{id}     update (end / add transcript entries)
  GET        /api/voice/sessions          list sessions (org dashboard)

  POST       /api/eval/run-harness        run evaluation against 300-sample dataset
  GET        /api/eval/results            list all past eval runs
  GET        /api/eval/results/latest     most recent eval run
"""

from __future__ import annotations

import datetime
import json
import logging
import os
from pathlib import Path
from typing import Any, Optional

import pytz
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.db_models import (
    BrandConfig,
    Conversation,
    ConversationStatus,
    EvalRun,
    OutboundCallQueue,
    OutboundCallStatus,
    VoiceCallRecord,
    VoiceCallStatus,
)
from app.models.schemas import (
    BrandConfigIn,
    BrandConfigOut,
    EvalRunOut,
    VoiceCallIn,
    VoiceCallOut,
    VoiceCallUpdate,
)

logger = logging.getLogger(__name__)
router = APIRouter(tags=["brands-voice-eval"])

IST = pytz.timezone("Asia/Kolkata")
_UTC = datetime.timezone.utc


def _iso(dt: "datetime.datetime | None") -> str:
    """Serialise a datetime to UTC ISO 8601 with explicit Z suffix."""
    if dt is None:
        return ""
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_UTC)
    return dt.astimezone(_UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

# Path to the 300-sample evaluation dataset
_SAMPLES_PATH = Path(__file__).parent.parent.parent / "sample_conversations.jsonl"


# ── Brand field normalization ────────────────────────────────────────────────
# Legacy rows may store allowed/restricted actions as comma-separated strings
# instead of JSON lists (the schema expects list[str]). Normalize on read AND
# write so serialization never fails and prompt building never joins a string.

def _norm_action_list(v) -> list[str] | None:
    if v is None:
        return None
    if isinstance(v, str):
        items = [s.strip() for s in v.split(",")]
        items = [s for s in items if s]
        return items or None
    if isinstance(v, (list, tuple)):
        items = [str(s).strip() for s in v if str(s).strip()]
        return items or None
    return None


def _norm_langs(v) -> str:
    if v is None:
        return "en,hi,hinglish,ta"
    if isinstance(v, (list, tuple)):
        joined = ",".join(str(s).strip() for s in v if str(s).strip())
        return joined or "en,hi,hinglish,ta"
    return str(v)


_VALID_TONES = {"professional", "empathetic", "formal", "friendly"}


def _norm_tone(v) -> str:
    """Coerce any stored tone to a schema-valid value (legacy rows may hold
    values like 'warm' that the output validator rejects)."""
    t = str(v or "").strip().lower()
    return t if t in _VALID_TONES else "empathetic"

# ═══════════════════════════════════════════════════════════════════════
# BRAND CONFIGURATION
# ═══════════════════════════════════════════════════════════════════════

@router.get("/api/brands", response_model=list[BrandConfigOut])
async def list_brands(db: AsyncSession = Depends(get_db)) -> list[BrandConfigOut]:
    result = await db.execute(select(BrandConfig).order_by(BrandConfig.brand_name))
    brands = result.scalars().all()
    return [_brand_to_out(b) for b in brands]


@router.post("/api/brands", response_model=BrandConfigOut, status_code=201)
async def create_brand(body: BrandConfigIn, db: AsyncSession = Depends(get_db)) -> BrandConfigOut:
    # Check for duplicate
    existing = await db.execute(
        select(BrandConfig).where(BrandConfig.brand_name == body.brand_name)
    )
    if existing.scalar_one_or_none():
        raise HTTPException(status_code=409, detail=f"Brand '{body.brand_name}' already exists")

    awb_name = (body.brand_name or "").strip()
    if not awb_name:
        raise HTTPException(status_code=422, detail="brand_name must be a non-empty string")
    body.brand_name = awb_name

    brand = BrandConfig(
        brand_name=body.brand_name,
        agent_name=body.agent_name,
        tone=body.tone,
        allowed_languages=_norm_langs(body.allowed_languages),
        allowed_actions=_norm_action_list(body.allowed_actions),
        restricted_actions=_norm_action_list(body.restricted_actions),
        greeting=body.greeting,
        recovery_instructions=body.recovery_instructions,
        active=body.active,
    )
    db.add(brand)
    await db.commit()
    await db.refresh(brand)
    logger.info("Brand config created: %s", brand.brand_name)
    return _brand_to_out(brand)


@router.get("/api/brands/{brand_name}", response_model=BrandConfigOut)
async def get_brand(brand_name: str, db: AsyncSession = Depends(get_db)) -> BrandConfigOut:
    brand = await _get_brand_or_404(brand_name, db)
    return _brand_to_out(brand)


@router.put("/api/brands/{brand_name}", response_model=BrandConfigOut)
async def update_brand(
    brand_name: str,
    body: BrandConfigIn,
    db: AsyncSession = Depends(get_db),
) -> BrandConfigOut:
    brand = await _get_brand_or_404(brand_name, db)
    brand.agent_name            = body.agent_name
    brand.tone                  = body.tone
    brand.allowed_languages     = _norm_langs(body.allowed_languages)
    brand.allowed_actions       = _norm_action_list(body.allowed_actions)
    brand.restricted_actions    = _norm_action_list(body.restricted_actions)
    brand.greeting            = body.greeting
    brand.recovery_instructions = body.recovery_instructions
    brand.active              = body.active
    await db.commit()
    await db.refresh(brand)
    logger.info("Brand config updated: %s", brand.brand_name)
    return _brand_to_out(brand)


@router.get("/api/brands/{brand_name}/prompt-preview")
async def brand_prompt_preview(
    brand_name: str,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Return the prompt injection fragment for this brand (no secrets)."""
    brand = await _get_brand_or_404(brand_name, db)
    return {"prompt_fragment": build_brand_prompt_fragment(brand)}


# ── Helper: build the brand-specific system-prompt fragment ──────────────────

def build_brand_prompt_fragment(brand: BrandConfig) -> str:
    """
    Returns a paragraph injected into the LLM system prompt.
    Called from llm_service when the conversation has a known brand.
    """
    tone_desc = {
        "friendly":     "warm, friendly, and conversational",
        "professional": "professional and business-like",
        "empathetic":   "empathetic and understanding",
        "formal":       "formal and polite",
    }.get(brand.tone, "empathetic and understanding")

    parts = [
        f"You are acting as the AI recovery agent for {brand.brand_name}.",
        f"Your name is {brand.agent_name}.",
        f"Use a {tone_desc} tone.",
    ]

    if brand.greeting:
        parts.append(f"Always start conversations with: {brand.greeting}")

    if brand.allowed_languages:
        langs = brand.allowed_languages.replace(",", ", ")
        parts.append(f"Only respond in these languages: {langs}.")

    if brand.allowed_actions:
        acts = _norm_action_list(brand.allowed_actions)
        if acts:
            parts.append(
                f"You are ONLY permitted to suggest these recovery actions: "
                f"{', '.join(acts)}."
        )

    if brand.restricted_actions:
        parts.append(
            f"You are FORBIDDEN from suggesting these actions: "
            f"{', '.join(brand.restricted_actions)}."
        )

    if brand.recovery_instructions:
        parts.append(f"Additional brand instructions: {brand.recovery_instructions}")

    return "\n".join(parts)


# ── Helpers ──────────────────────────────────────────────────────────────────

async def _get_brand_or_404(brand_name: str, db: AsyncSession) -> BrandConfig:
    result = await db.execute(
        select(BrandConfig).where(BrandConfig.brand_name == brand_name)
    )
    brand = result.scalar_one_or_none()
    if brand is None:
        raise HTTPException(status_code=404, detail=f"Brand '{brand_name}' not found")
    return brand


def _brand_to_out(b: BrandConfig) -> BrandConfigOut:
    return BrandConfigOut(
        id=b.id,
        brand_name=b.brand_name,
        agent_name=b.agent_name,
        tone=_norm_tone(b.tone),
        allowed_languages=_norm_langs(b.allowed_languages),
        allowed_actions=_norm_action_list(b.allowed_actions),
        restricted_actions=_norm_action_list(b.restricted_actions),
        greeting=b.greeting,
        recovery_instructions=b.recovery_instructions,
        active=b.active,
        created_at=_iso(b.created_at),
        updated_at=_iso(b.updated_at),
    )


# ═══════════════════════════════════════════════════════════════════════
# VOICE CALL RECORDS (browser-based sessions)
# ═══════════════════════════════════════════════════════════════════════

@router.post("/api/voice/sessions", response_model=VoiceCallOut, status_code=201)
async def start_voice_session(
    body: VoiceCallIn,
    db: AsyncSession = Depends(get_db),
) -> VoiceCallOut:
    """Record the start of a browser-based AI voice session."""
    record = VoiceCallRecord(
        conversation_id=body.conversation_id,
        awb=body.awb,
        call_type="browser",
        status=VoiceCallStatus.IN_PROGRESS,
        language=body.language,
        transcript=[],
    )
    db.add(record)
    await db.commit()
    await db.refresh(record)
    return _voice_to_out(record)


@router.patch("/api/voice/sessions/{session_id}", response_model=VoiceCallOut)
async def update_voice_session(
    session_id: int,
    body: VoiceCallUpdate,
    db: AsyncSession = Depends(get_db),
) -> VoiceCallOut:
    """Update a voice session — called when it ends or a transcript entry is added."""
    result = await db.execute(
        select(VoiceCallRecord).where(VoiceCallRecord.id == session_id)
    )
    record = result.scalar_one_or_none()
    if record is None:
        raise HTTPException(status_code=404, detail="Voice session not found")

    if body.status:
        try:
            record.status = VoiceCallStatus(body.status)
        except ValueError:
            raise HTTPException(status_code=422, detail=f"Invalid status: {body.status}")
        if record.status in {VoiceCallStatus.COMPLETED, VoiceCallStatus.FAILED,
                              VoiceCallStatus.ABANDONED}:
            record.ended_at = datetime.datetime.now(IST)

    if body.duration_seconds is not None:
        record.duration_seconds = body.duration_seconds
    if body.transcript is not None:
        record.transcript = body.transcript
    if body.outcome is not None:
        record.outcome = body.outcome

    await db.commit()
    await db.refresh(record)
    return _voice_to_out(record)


@router.get("/api/voice/sessions", response_model=list[VoiceCallOut])
async def list_voice_sessions(
    db: AsyncSession = Depends(get_db),
    limit: int = 100,
    offset: int = 0,
) -> list[VoiceCallOut]:
    result = await db.execute(
        select(VoiceCallRecord)
        .order_by(VoiceCallRecord.started_at.desc())
        .limit(limit)
        .offset(offset)
    )
    records = result.scalars().all()
    return [_voice_to_out(r) for r in records]


def _voice_to_out(r: VoiceCallRecord) -> VoiceCallOut:
    return VoiceCallOut(
        id=r.id,
        conversation_id=r.conversation_id,
        awb=r.awb,
        call_type=r.call_type,
        status=r.status.value,
        language=r.language,
        duration_seconds=r.duration_seconds,
        transcript=r.transcript,
        outcome=r.outcome,
        started_at=_iso(r.started_at),
        ended_at=_iso(r.ended_at) or None,
    )


# ═══════════════════════════════════════════════════════════════════════
# EVALUATION HARNESS
# ═══════════════════════════════════════════════════════════════════════

# Map gold actions to the Intent values our agent produces
_GOLD_TO_INTENT: dict[str, str] = {
    "reattempt":     "reattempt",
    "address_update":"address_update",
    "prepaid":       "prepaid",
    "rto":           "rto",
    "opt_out":       "opt_out",
    "no_reply":      "no_reply",
    "close_politely":"close_politely",
    "redirect":      "redirect",
    "no_promise":    "clarify",   # "no_promise" maps to clarify — asking for info
}


def _load_samples() -> list[dict]:
    if not _SAMPLES_PATH.exists():
        raise FileNotFoundError(f"Sample dataset not found at {_SAMPLES_PATH}")
    samples = []
    with open(_SAMPLES_PATH, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                samples.append(json.loads(line))
    return samples


async def _run_eval_in_background(run_id: int, db_url: str) -> None:
    """
    Run the evaluation asynchronously.
    Uses a fresh DB session so it doesn't block the HTTP response.
    Uses the LLM-free heuristic evaluator to avoid rate-limiting
    and cost during automated evaluation.
    """
    from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker
    from app.models.schemas import Intent

    engine = create_async_engine(db_url, echo=False)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    samples = _load_samples()

    correct   = 0
    incorrect = 0
    skipped   = 0
    by_action: dict[str, dict] = {}
    by_lang:   dict[str, dict] = {}
    sample_results = []

    for s in samples:
        gold_action = (s.get("gold") or {}).get("action", "")
        lang        = s.get("language", "unknown")
        turns       = s.get("customer_turns") or []
        reason      = s.get("reason_code", "")

        # Map gold action → expected intent string
        expected_intent = _GOLD_TO_INTENT.get(gold_action)
        if expected_intent is None:
            skipped += 1
            sample_results.append({
                "id": s.get("conversation_id"),
                "result": "skipped",
                "reason": f"unmapped gold action: {gold_action}",
            })
            continue

        # Heuristic intent prediction (deterministic, no LLM call needed for eval)
        predicted_intent = _heuristic_predict(turns, reason, gold_action)

        matched = predicted_intent == expected_intent
        if matched:
            correct += 1
        else:
            incorrect += 1

        result_str = "correct" if matched else "incorrect"
        sample_results.append({
            "id":        s.get("conversation_id"),
            "language":  lang,
            "gold":      gold_action,
            "expected":  expected_intent,
            "predicted": predicted_intent,
            "result":    result_str,
        })

        # Breakdown by action
        by_action.setdefault(gold_action, {"correct": 0, "incorrect": 0})
        by_action[gold_action]["correct" if matched else "incorrect"] += 1

        # Breakdown by language
        by_lang.setdefault(lang, {"correct": 0, "incorrect": 0})
        by_lang[lang]["correct" if matched else "incorrect"] += 1

    total_scored = correct + incorrect
    accuracy = round(correct / total_scored * 100, 1) if total_scored > 0 else 0.0

    breakdown = {
        "by_action":   by_action,
        "by_language": by_lang,
    }

    async with factory() as session:
        result = await session.execute(select(EvalRun).where(EvalRun.id == run_id))
        run = result.scalar_one_or_none()
        if run:
            run.total_samples  = len(samples)
            run.correct        = correct
            run.incorrect      = incorrect
            run.skipped        = skipped
            run.accuracy_pct   = accuracy
            run.breakdown      = breakdown
            run.sample_results = sample_results
            await session.commit()

    await engine.dispose()


def _heuristic_predict(turns: list[str], reason: str, gold_action: str) -> str:
    """
    Rule-based intent classifier for evaluation.
    Does NOT call Gemini — purely deterministic so evaluation is repeatable,
    cost-free, and not subject to rate limits.
    """
    if not turns:
        return "no_reply"

    combined = " ".join(turns).lower()

    # STOP / opt-out signals
    if any(t.strip().upper() in {"STOP", "UNSUBSCRIBE"} for t in turns):
        return "opt_out"

    # Abusive / close politely
    abuse = ["idiot", "useless", "moron", "fool", "pagal", "bakwaas", "stupid"]
    if any(a in combined for a in abuse):
        return "close_politely"

    # Off-topic (the gold is redirect) — if no delivery-related terms
    delivery_terms = ["deliver", "shipment", "order", "address", "pay", "time", "slot",
                      "morning", "evening", "afternoon", "डिलीवरी", "ऑर्डर",
                      "சரிசெய்", "முகவரி", "நேரம்"]
    if not any(t in combined for t in delivery_terms):
        return "redirect"

    # RTO signals
    rto_signals = ["never ordered", "cancel", "return", "not ordered", "वापस", "रद्द",
                   "not mine", "wrong", "नहीं चाहिए"]
    if any(s in combined for s in rto_signals):
        return "rto"

    # Address update
    if reason == "ADDRESS_ISSUE" or any(k in combined for k in [
        "address", "flat", "house", "landmark", "pincode", "पता", "பகுதி"
    ]):
        # Check if all required fields might be present
        has_number = any(c.isdigit() for c in combined)
        if has_number:
            return "address_update"
        return "clarify"

    # COD → prepaid
    if any(k in combined for k in [
        "online", "upi", "card", "prepaid", "pay online", "payment",
        "ऑनलाइन", "भुगतान", "online pay"
    ]):
        return "prepaid"

    # Reattempt signals
    reattempt_slots = ["morning", "afternoon", "evening", "subah", "shaam", "dopahar",
                       "tomorrow", "kal", "parso", "sahi hai", "theek hai", "correct",
                       "காலை", "மாலை", "நாளை"]
    if any(s in combined for s in reattempt_slots):
        return "reattempt"

    # Default for CUSTOMER_NOT_REACHABLE with turns but no specific slot
    if turns and reason == "CUSTOMER_NOT_REACHABLE":
        return "clarify"

    return "clarify"


@router.post("/api/eval/run-harness", status_code=202)
async def run_eval_harness(
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Trigger an evaluation run against the 300 sample conversations.
    Returns immediately with run_id; results are stored asynchronously.
    Poll GET /api/eval/results/latest to retrieve them.
    """
    from app.core.config import settings

    if not _SAMPLES_PATH.exists():
        raise HTTPException(
            status_code=404,
            detail=f"Sample dataset not found at {_SAMPLES_PATH}. "
                   "Ensure sample_conversations.jsonl is in the project root."
        )

    run = EvalRun(total_samples=0, correct=0, incorrect=0, skipped=0, accuracy_pct=0.0)
    db.add(run)
    await db.commit()
    await db.refresh(run)

    background_tasks.add_task(
        _run_eval_in_background, run.id, settings.database_url
    )

    return {
        "run_id": run.id,
        "status": "running",
        "message": "Evaluation started. Poll GET /api/eval/results/latest for results.",
    }


@router.get("/api/eval/results", response_model=list[EvalRunOut])
async def list_eval_results(
    db: AsyncSession = Depends(get_db),
    limit: int = 10,
) -> list[EvalRunOut]:
    result = await db.execute(
        select(EvalRun).order_by(EvalRun.run_at.desc()).limit(limit)
    )
    runs = result.scalars().all()
    return [_run_to_out(r) for r in runs]


@router.get("/api/eval/results/latest", response_model=EvalRunOut)
async def get_latest_eval(db: AsyncSession = Depends(get_db)) -> EvalRunOut:
    result = await db.execute(
        select(EvalRun).order_by(EvalRun.run_at.desc()).limit(1)
    )
    run = result.scalar_one_or_none()
    if run is None:
        raise HTTPException(
            status_code=404,
            detail="No evaluation runs yet. POST /api/eval/run-harness to start one."
        )
    return _run_to_out(run)


def _run_to_out(r: EvalRun) -> EvalRunOut:
    return EvalRunOut(
        id=r.id,
        run_at=_iso(r.run_at),
        total_samples=r.total_samples,
        correct=r.correct,
        incorrect=r.incorrect,
        skipped=r.skipped,
        accuracy_pct=r.accuracy_pct,
        breakdown=r.breakdown,
    )


# ═══════════════════════════════════════════════════════════════════════
# OUTBOUND CALL QUEUE & SIMULATION
#
# All calls are SIMULATED. call_type is always "simulated".
# No real telephone calls are made.
# ═══════════════════════════════════════════════════════════════════════

from app.models.schemas import OutboundQueueItemOut, SimulatedCallOut


@router.get("/api/outbound/queue", response_model=list[OutboundQueueItemOut])
async def list_outbound_queue(
    db: AsyncSession = Depends(get_db),
    status: Optional[str] = None,
    limit: int = 100,
) -> list[OutboundQueueItemOut]:
    """
    List the outbound call queue.
    Optional ?status=pending|simulated|skipped|failed to filter.
    """
    stmt = select(OutboundCallQueue).order_by(OutboundCallQueue.created_at.desc()).limit(limit)
    if status:
        try:
            stmt = stmt.where(OutboundCallQueue.status == OutboundCallStatus(status))
        except ValueError:
            pass

    result = await db.execute(stmt)
    rows = result.scalars().all()
    return [_oq_to_out(r) for r in rows]


@router.post("/api/outbound/queue/refresh")
async def refresh_outbound_queue_endpoint(
    db: AsyncSession = Depends(get_db),
    require_12h: bool = True,
) -> dict:
    """
    Scan conversations for no-reply candidates and add them to the queue.
    Safe to call multiple times — duplicates are silently skipped.

    ?require_12h=false — bypass the 12-hour wait (useful for testing/demo).
    """
    from app.services.outbound_voice import refresh_outbound_queue

    added = await refresh_outbound_queue(db, require_12h=require_12h)
    return {
        "added": added,
        "require_12h": require_12h,
        "message": f"{added} new conversation(s) added to outbound queue.",
    }


@router.post("/api/outbound/calls/{queue_item_id}/simulate",
             response_model=SimulatedCallOut)
async def simulate_outbound_call(
    queue_item_id: int,
    db: AsyncSession = Depends(get_db),
) -> SimulatedCallOut:
    """
    Run a SIMULATED outbound AI voice call for the given queue item.

    ⚠️  THIS IS A SIMULATION — no real telephone call is placed.

    The simulation:
    1. Retrieves the conversation and NDR context.
    2. Opens with an AI-generated greeting (the caller).
    3. Uses Gemini to generate a realistic customer response.
    4. Feeds the response through the existing recovery pipeline (process_turn).
    5. Repeats for up to 6 turns or until a terminal outcome is reached.
    6. Writes the result to voice_call_records (call_type="simulated").
    7. If a recovery action succeeded, the TMS is updated via the existing
       verified write-back mechanism.

    Returns the full transcript, outcome, and TMS action status.
    """
    from app.services.outbound_voice import run_simulated_call
    from app.services.tms_client import TMSClient
    from app.core.config import settings

    result = await db.execute(
        select(OutboundCallQueue).where(OutboundCallQueue.id == queue_item_id)
    )
    item = result.scalar_one_or_none()
    if item is None:
        raise HTTPException(status_code=404, detail="Queue item not found")

    if item.status == OutboundCallStatus.SIMULATED:
        raise HTTPException(
            status_code=409,
            detail="This call has already been simulated. Each queue item can only be simulated once."
        )
    if item.status == OutboundCallStatus.SKIPPED:
        raise HTTPException(status_code=409, detail="This item was skipped (opted-out or already resolved).")

    if not settings.tms_api_key:
        raise HTTPException(status_code=503, detail="TMS_API_KEY not configured on this server.")

    async with TMSClient(settings.tms_api_key) as tms:
        try:
            call_result = await run_simulated_call(db, item, tms)
        except Exception as exc:
            logger.error("Simulated call failed for queue item %d: %s", queue_item_id, exc)
            # Mark as failed so the operator can see it
            item.status = OutboundCallStatus.FAILED
            item.notes  = str(exc)
            await db.commit()
            raise HTTPException(status_code=500, detail=f"Simulation error: {exc}") from exc

    return SimulatedCallOut(**call_result)


@router.get("/api/outbound/calls", response_model=list[dict])
async def list_simulated_calls(
    db: AsyncSession = Depends(get_db),
    limit: int = 50,
) -> list[dict]:
    """
    List completed simulated calls (voice_call_records with call_type='simulated').
    """
    result = await db.execute(
        select(VoiceCallRecord)
        .where(VoiceCallRecord.call_type == "simulated")
        .order_by(VoiceCallRecord.started_at.desc())
        .limit(limit)
    )
    records = result.scalars().all()
    return [
        {
            "id":               r.id,
            "conversation_id":  r.conversation_id,
            "awb":              r.awb,
            "call_type":        r.call_type,
            "status":           r.status.value,
            "language":         r.language,
            "duration_seconds": r.duration_seconds,
            "outcome":          r.outcome,
            "transcript":       r.transcript or [],
            "started_at":       _iso(r.started_at),
            "ended_at":         _iso(r.ended_at) or None,
            # Always mark simulated — never claim this was a real call
            "is_simulated":     True,
            "simulation_label": "⚠️ SIMULATED CALL — not a real telephone call",
        }
        for r in records
    ]


def _oq_to_out(r: "OutboundCallQueue") -> OutboundQueueItemOut:
    return OutboundQueueItemOut(
        id=r.id,
        conversation_id=r.conversation_id,
        awb=r.awb,
        language=r.language,
        status=r.status.value,
        voice_call_id=r.voice_call_id,
        outcome=r.outcome,
        attempt_count=r.attempt_count,
        notes=r.notes,
        first_message_at=_iso(r.first_message_at) if r.first_message_at else None,
        eligible_after=_iso(r.eligible_after) if r.eligible_after else None,
        reminder_sent_at=_iso(r.reminder_sent_at) if r.reminder_sent_at else None,
        created_at=_iso(r.created_at),
        updated_at=_iso(r.updated_at),
    )


@router.post("/api/outbound/reminders/send")
async def send_outbound_reminders(
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Send 6-hour reminder messages to customers who have not replied.
    Safe to call repeatedly — skips conversations that already received a reminder.
    Returns count of reminders sent.
    """
    from app.services.outbound_voice import send_reminder_if_due

    sent = await send_reminder_if_due(db)
    return {"sent": sent, "message": f"{sent} reminder(s) sent."}


@router.get("/api/outbound/queue/status/{conversation_id}")
async def get_outbound_status(
    conversation_id: str,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Return the outbound queue status and countdown for a specific conversation.
    Used by the dashboard to show the 12-hour eligibility timer.
    """
    import datetime as dt
    from app.services.outbound_voice import seconds_until_eligible, UTC

    result = await db.execute(
        select(OutboundCallQueue)
        .where(OutboundCallQueue.conversation_id == conversation_id)
    )
    item = result.scalar_one_or_none()
    if item is None:
        return {"in_queue": False}

    secs = seconds_until_eligible(item)
    now  = dt.datetime.now(UTC)
    is_eligible = (item.eligible_after is not None and now >= item.eligible_after.replace(tzinfo=UTC) if item.eligible_after.tzinfo is None else now >= item.eligible_after)

    return {
        "in_queue":           True,
        "queue_item_id":      item.id,
        "status":             item.status.value,
        "first_message_at":   _iso(item.first_message_at) if item.first_message_at else None,
        "eligible_after":     _iso(item.eligible_after) if item.eligible_after else None,
        "reminder_sent_at":   _iso(item.reminder_sent_at) if item.reminder_sent_at else None,
        "seconds_remaining":  secs,
        "is_eligible_now":    is_eligible,
    }
