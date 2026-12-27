"""Internal API routes consumed by the HTML/JS frontend dashboard."""

from __future__ import annotations

import asyncio
import datetime
import logging
from typing import Any, Optional

import httpx
from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.config import settings
from app.core.database import get_db
from app.models.db_models import (
    ActionRecord,
    Conversation,
    ConversationStatus,
    Message,
)
from app.models.schemas import (
    ConversationDetail,
    ConversationSummary,
    DashboardMetrics,
    ShipmentDetail,
    ShipmentItem,
    ShipmentSummary,
)

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/dashboard", tags=["dashboard"])


# ---------------------------------------------------------------------------
# Timestamp helper — always emit UTC ISO 8601 with explicit Z suffix.
#
# SQLite stores naive datetime strings (no tz info). SQLAlchemy returns
# them as naive datetime objects. Without an explicit offset the browser
# cannot determine the timezone, so it may mis-parse the value.
# Appending Z makes the UTC basis unambiguous and lets the browser convert
# to the user's local timezone (e.g. IST) correctly via toLocaleString.
# ---------------------------------------------------------------------------
_UTC = datetime.timezone.utc


def _iso(dt: datetime.datetime | None) -> str:
    """Return ISO 8601 string with explicit Z suffix, or empty string."""
    if dt is None:
        return ""
    # If the datetime is naive (no tzinfo), assume it is UTC — this is correct
    # because SQLite's datetime('now') / func.now() always returns UTC wall-clock.
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_UTC)
    # Normalise to UTC then format with Z
    utc_dt = dt.astimezone(_UTC)
    return utc_dt.strftime("%Y-%m-%dT%H:%M:%SZ")


# ── Metrics ───────────────────────────────────────────────────────────────────

@router.get("/metrics", response_model=DashboardMetrics)
async def get_metrics(db: AsyncSession = Depends(get_db)) -> DashboardMetrics:
    result = await db.execute(select(Conversation))
    convs = result.scalars().all()

    total = len(convs)
    resolved = sum(1 for c in convs if c.status == ConversationStatus.RESOLVED)
    rto = sum(1 for c in convs if c.status == ConversationStatus.RTO)
    opted_out = sum(1 for c in convs if c.status == ConversationStatus.OPT_OUT)
    escalated = sum(1 for c in convs if c.status == ConversationStatus.ESCALATED)
    no_reply = sum(1 for c in convs if c.status == ConversationStatus.NO_REPLY)

    rescue_rate = round((resolved / total * 100) if total > 0 else 0.0, 1)
    total_cost = sum(c.estimated_cost_usd or 0.0 for c in convs)
    avg_cost = round((total_cost / resolved) if resolved > 0 else 0.0, 6)

    return DashboardMetrics(
        total_conversations=total,
        resolved=resolved,
        rto=rto,
        opted_out=opted_out,
        escalated=escalated,
        no_reply=no_reply,
        rescue_rate_pct=rescue_rate,
        total_estimated_cost_usd=round(total_cost, 6),
        avg_cost_per_rescue_usd=avg_cost,
    )


# ── Analytics & Reports (aggregated for the Analytics page + Eval ₹ costs) ───

@router.get("/analytics")
async def get_analytics(db: AsyncSession = Depends(get_db)) -> dict:
    """
    Aggregate analytics computed from the conversations table plus
    ESTIMATED recovery costs in Indian Rupees (₹).

    Pricing assumptions (configurable):
      - Gemini token costs are estimated per-conversation in
        estimated_cost_usd (already accumulated by the agent service).
      - Outbound simulated call: ₹3.00 per simulated call (no real calls).
      - Ops overhead: ₹2.00 per conversation.
      - USD→INR conversion uses settings.usd_to_inr.
    All monetary figures are ESTIMATES, flagged estimated=True.
    """
    import datetime as dt
    from sqlalchemy import func

    OUTBOUND_CALL_COST_INR = 3.0     # ₹ per simulated outbound call
    OPS_COST_PER_CONV_INR = 2.0       # ₹ ops overhead per conversation

    result = await db.execute(select(Conversation))
    convs = result.scalars().all()

    total = len(convs)
    counts = {"resolved": 0, "rto": 0, "opt_out": 0, "escalated": 0, "no_reply": 0, "open": 0}
    for c in convs:
        key = c.status.value if isinstance(c.status, ConversationStatus) else str(c.status)
        counts[key] = counts.get(key, 0) + 1

    resolved = counts["resolved"]
    rescue_rate = round(resolved / total * 100, 1) if total else 0.0

    # Language / reason breakdown
    by_language: dict[str, dict] = {}
    by_reason: dict[str, dict] = {}
    daily: dict[str, dict] = {}
    total_ai_cost_usd = 0.0
    for c in convs:
        lang = c.language or "unknown"
        lang_key = c.status.value if isinstance(c.status, ConversationStatus) else str(c.status)
        entry = by_language.setdefault(lang, {"total": 0, "resolved": 0, "rto": 0})
        entry["total"] += 1
        if lang_key == "resolved":
            entry["resolved"] += 1
        elif lang_key == "rto":
            entry["rto"] += 1

        reason = c.reason_code or "UNKNOWN"
        r_entry = by_reason.setdefault(reason, {"total": 0, "resolved": 0})
        r_entry["total"] += 1
        if lang_key == "resolved":
            r_entry["resolved"] += 1

        day = (c.created_at or dt.datetime.now(dt.timezone.utc)).strftime("%Y-%m-%d")
        d_entry = daily.setdefault(day, {"created": 0, "resolved": 0})
        d_entry["created"] += 1
        if lang_key == "resolved":
            d_entry["resolved"] += 1

        total_ai_cost_usd += c.estimated_cost_usd or 0.0

    daily_series = [
        {"date": day, **daily[day]} for day in sorted(daily.keys())
    ]

    # Outbound queue + simulated calls
    from app.models.db_models import OutboundCallQueue, OutboundCallStatus, VoiceCallRecord

    now_utc = dt.datetime.now(dt.timezone.utc)
    q_rows = (await db.execute(select(OutboundCallQueue))).scalars().all()
    pending_queue = sum(1 for q in q_rows if q.status == OutboundCallStatus.PENDING)
    eligible_queue = sum(
        1 for q in q_rows
        if q.status == OutboundCallStatus.PENDING and q.eligible_after is not None
        and (q.eligible_after if q.eligible_after.tzinfo else q.eligible_after.replace(tzinfo=dt.timezone.utc)) <= now_utc
    )

    simulated_calls = len(
        (await db.execute(
            select(VoiceCallRecord.id).where(VoiceCallRecord.call_type == "simulated")
        )).all()
    )

    inr_rate = float(settings.usd_to_inr)
    total_ai_cost_inr = total_ai_cost_usd * inr_rate
    outbound_cost_inr = simulated_calls * OUTBOUND_CALL_COST_INR
    ops_cost_inr = total * OPS_COST_PER_CONV_INR
    total_recovery_inr = total_ai_cost_inr + outbound_cost_inr + ops_cost_inr

    avg_ai_per_conv_inr = (total_ai_cost_inr / total) if total else 0.0
    cost_per_rescued_inr = (total_recovery_inr / resolved) if resolved else None

    return {
        "totals": {
            "conversations": total,
            "resolved": resolved,
            "rto": counts["rto"],
            "opted_out": counts["opt_out"],
            "escalated": counts["escalated"],
            "no_reply": counts["no_reply"],
            "open": counts["open"],
            "rescue_rate_pct": rescue_rate,
        },
        "by_language": by_language,
        "by_reason": by_reason,
        "by_status": counts,
        "daily": daily_series,
        "outbound": {
            "queue_pending": pending_queue,
            "queue_eligible": eligible_queue,
            "simulated_calls": simulated_calls,
        },
        "cost_inr": {
            "estimated": True,
            "usd_to_inr": inr_rate,
            "total_ai_cost_inr": round(total_ai_cost_inr, 4),
            "outbound_call_cost_inr": round(outbound_cost_inr, 2),
            "ops_cost_inr": round(ops_cost_inr, 2),
            "total_recovery_cost_inr": round(total_recovery_inr, 4),
            "rescued_shipments": resolved,
            "cost_per_rescued_inr": round(cost_per_rescued_inr, 4) if cost_per_rescued_inr is not None else None,
            "avg_ai_cost_per_conversation_inr": round(avg_ai_per_conv_inr, 6),
        },
    }


# ── Conversations list (with optional search + status filter) ─────────────────

@router.get("/conversations", response_model=list[ConversationSummary])
async def list_conversations(
    db: AsyncSession = Depends(get_db),
    limit: int = 100,
    offset: int = 0,
    search: Optional[str] = None,
    status: Optional[str] = None,
) -> list[ConversationSummary]:
    """
    List conversations, newest first.

    Optional query params:
    - search: matches against awb or brand (case-insensitive substring)
    - status: one of open|resolved|rto|opt_out|escalated|no_reply
    - limit / offset: pagination
    """
    stmt = (
        select(Conversation)
        .options(selectinload(Conversation.messages))
        .order_by(Conversation.created_at.desc())
    )

    # Status filter
    if status:
        try:
            status_enum = ConversationStatus(status)
            stmt = stmt.where(Conversation.status == status_enum)
        except ValueError:
            pass  # ignore unknown status values

    # Text search against awb and brand
    if search:
        q = f"%{search.lower()}%"
        stmt = stmt.where(
            or_(
                Conversation.awb.ilike(q),
                Conversation.brand.ilike(q),
                Conversation.reason_code.ilike(q),
            )
        )

    stmt = stmt.limit(limit).offset(offset)
    result = await db.execute(stmt)
    convs = result.scalars().all()

    return [
        ConversationSummary(
            id=c.id,
            awb=c.awb,
            brand=c.brand,
            reason_code=c.reason_code,
            status=c.status.value,
            escalated=c.escalated,
            opted_out=c.opted_out,
            message_count=len(c.messages),
            created_at=_iso(c.created_at),
            updated_at=_iso(c.updated_at),
        )
        for c in convs
    ]


# ── Single conversation detail ────────────────────────────────────────────────

@router.get("/conversations/{conversation_id}", response_model=ConversationDetail)
async def get_conversation(
    conversation_id: str,
    db: AsyncSession = Depends(get_db),
) -> ConversationDetail:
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
        raise HTTPException(status_code=404, detail="Conversation not found")

    return ConversationDetail(
        id=conv.id,
        awb=conv.awb,
        brand=conv.brand,
        reason_code=conv.reason_code,
        status=conv.status.value,
        escalated=conv.escalated,
        opted_out=conv.opted_out,
        ndr_snapshot=conv.ndr_snapshot,
        estimated_cost_usd=conv.estimated_cost_usd or 0.0,
        messages=[
            {
                "role": m.role,
                "text": m.text,
                "created_at": _iso(m.created_at),
            }
            for m in conv.messages
        ],
        actions=[
            {
                "action_type": a.action_type,
                "status": a.status.value,
                "payload": a.payload,
                "notes": a.notes,
                "created_at": _iso(a.created_at),
            }
            for a in conv.actions
        ],
        created_at=_iso(conv.created_at),
        updated_at=_iso(conv.updated_at),
    )


# ── Escalate ──────────────────────────────────────────────────────────────────

@router.post("/conversations/{conversation_id}/escalate")
async def escalate_conversation(
    conversation_id: str,
    db: AsyncSession = Depends(get_db),
) -> dict:
    result = await db.execute(
        select(Conversation).where(Conversation.id == conversation_id)
    )
    conv = result.scalar_one_or_none()
    if conv is None:
        raise HTTPException(status_code=404, detail="Conversation not found")
    conv.escalated = True
    conv.status = ConversationStatus.ESCALATED
    await db.commit()
    return {"ok": True}


# ── Send a message (customer portal proxy) ───────────────────────────────────

@router.post("/conversations/{conversation_id}/messages")
async def send_conversation_message(
    conversation_id: str,
    body: dict,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Process one customer message turn via the AI agent.
    Used by the customer portal — does not require EVAL_MODE.
    Uses the server-side TMS_API_KEY; the key never reaches the browser.
    """
    from app.services.agent import process_turn
    from app.services.tms_client import TMSClient

    text = (body.get("text") or "").strip()
    if not text:
        raise HTTPException(status_code=422, detail="text is required")

    if not settings.tms_api_key:
        raise HTTPException(status_code=503, detail="TMS_API_KEY not configured on this server")

    result = await db.execute(
        select(Conversation).where(Conversation.id == conversation_id)
    )
    if result.scalar_one_or_none() is None:
        raise HTTPException(status_code=404, detail="Conversation not found")

    async with TMSClient(settings.tms_api_key) as tms:
        try:
            reply = await process_turn(db, tms, conversation_id, text)
        except Exception as exc:
            logger.error("process_turn failed for conv %s: %s", conversation_id, exc)
            raise HTTPException(status_code=500, detail="Internal agent error") from exc

    if reply:
        return {"messages": [{"text": reply}]}
    return {"messages": []}


# ── Health detail — used by the Integrations page ────────────────────────────

@router.get("/health-detail")
async def health_detail() -> dict:
    """
    Returns reachability status for TMS, Gemini and DB.
    Never exposes API keys — only reports ok/not-ok.
    """
    tms_ok: bool | None = None
    gemini_ok: bool | None = None
    db_ok: bool = True  # if we got here, the DB is up

    # TMS probe — cheap read of one NDR page
    async def _probe_tms() -> bool:
        if not settings.tms_api_key:
            return False
        try:
            async with httpx.AsyncClient() as client:
                r = await client.get(
                    f"{settings.tms_base_url}/v1/ndr",
                    headers={"Authorization": f"Bearer {settings.tms_api_key}"},
                    params={"status": "open", "page": 1, "per_page": 1},
                    timeout=8.0,
                )
                return r.status_code < 500
        except Exception:
            return False

    # Gemini probe — list models (no generation, no cost)
    async def _probe_gemini() -> bool:
        if not settings.gemini_api_key:
            return False
        try:
            async with httpx.AsyncClient() as client:
                r = await client.get(
                    "https://generativelanguage.googleapis.com/v1beta/models",
                    params={"key": settings.gemini_api_key},
                    timeout=8.0,
                )
                return r.status_code == 200
        except Exception:
            return False

    tms_ok, gemini_ok = await asyncio.gather(_probe_tms(), _probe_gemini())

    return {
        "backend": True,
        "tms": tms_ok,
        "gemini": gemini_ok,
        "db": db_ok,
    }


# ── Start conversation (server-side key proxy) ────────────────────────────────
#
# The browser sends only the AWB. This endpoint reads TMS_API_KEY from
# the server environment and calls the eval endpoint logic directly —
# the API key never travels to the browser.

@router.post("/conversations/start")
async def start_conversation_proxy(
    body: dict,
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Create a new AI recovery conversation for a given AWB.

    Request body: {"awb": "SHIPMENT_AWB"}
    Response:     {"conversation_id": "...", "messages": [{"text": "..."}]}

    Uses the server-side TMS_API_KEY — the key never reaches the browser.
    Returns 503 if TMS_API_KEY is not configured.
    Returns 409 if a conversation for this AWB already exists (returns existing one).
    """
    from app.services.agent import start_conversation as _start_conv
    from app.services.tms_client import TMSClient

    awb = (body.get("awb") or "").strip()
    if not awb:
        raise HTTPException(status_code=422, detail="awb is required")

    # Validate the AWB against TMS BEFORE anything else: an AWB that has
    # neither an NDR nor a shipment must produce a clear 404 instead of a
    # fallback conversation with fabricated data.
    ndr_probe = await _fetch_tms_ndr_by_awb(awb)
    ship_probe = None
    if ndr_probe is None:
        ship_probe = await _fetch_tms_shipment(awb)
    if ndr_probe is None and ship_probe is None:
        raise HTTPException(
            status_code=404,
            detail=f"AWB {awb} not found. Please check your AWB / Order ID and try again.",
        )

    if not settings.tms_api_key:
        raise HTTPException(status_code=503, detail="TMS_API_KEY not configured on this server")

    # If a conversation already exists for this AWB, return it
    result = await db.execute(
        select(Conversation)
        .options(selectinload(Conversation.messages))
        .where(Conversation.awb == awb)
        .order_by(Conversation.created_at.desc())
        .limit(1)
    )
    existing = result.scalar_one_or_none()
    if existing:
        # Return the existing conversation rather than starting a duplicate
        first_agent_msg = next(
            (m.text for m in existing.messages if m.role == "agent"), ""
        )
        return {
            "conversation_id": existing.id,
            "messages": [{"text": first_agent_msg}] if first_agent_msg else [],
            "existing": True,
        }

    # Create a fresh conversation via the agent service
    async with TMSClient(settings.tms_api_key) as tms:
        try:
            conv, opening = await _start_conv(db, tms, awb)
        except Exception as exc:
            logger.error("Failed to start conversation for AWB %s: %s", awb, exc)
            raise HTTPException(status_code=502, detail="Could not reach TMS or AWB not found") from exc

    return {
        "conversation_id": conv.id,
        "messages": [{"text": opening}],
        "existing": False,
    }



#
# Data source: TMS sandbox via the server-side TMS_API_KEY.
# The key is never sent to the browser.
# Phone numbers are stripped before the response leaves the backend.
# DB conversation records are cross-referenced so the UI shows recovery status.

def _scrub_ndr(ndr: dict[str, Any]) -> dict[str, Any]:
    """Remove phone from an NDR dict. Returns a shallow copy."""
    result = dict(ndr)
    if "customer" in result and isinstance(result["customer"], dict):
        customer = dict(result["customer"])
        customer.pop("phone", None)
        result["customer"] = customer
    return result


async def _fetch_tms_ndr_page(
    page: int, per_page: int, ndr_status: str = "open"
) -> dict[str, Any]:
    """Call TMS NDR list endpoint. Returns the raw page dict."""
    async with httpx.AsyncClient() as client:
        for attempt in range(5):
            try:
                resp = await client.get(
                    f"{settings.tms_base_url}/v1/ndr",
                    headers={"Authorization": f"Bearer {settings.tms_api_key}"},
                    params={
                        "status": ndr_status,
                        "page": page,
                        "per_page": per_page,
                    },
                    timeout=15.0,
                )
            except httpx.TimeoutException:
                if attempt < 4:
                    await asyncio.sleep(0.3 * (2 ** attempt))
                    continue
                raise
            if resp.status_code == 429:
                retry_after = float(resp.headers.get("Retry-After", 2))
                await asyncio.sleep(retry_after)
                continue
            if resp.status_code >= 500 and attempt < 4:
                await asyncio.sleep(0.3 * (2 ** attempt))
                continue
            resp.raise_for_status()
            return resp.json()
    raise HTTPException(status_code=502, detail="TMS unreachable after retries")


async def _fetch_tms_shipment(awb: str) -> dict[str, Any] | None:
    """Fetch /v1/shipments/{awb}. Returns None on 404."""
    async with httpx.AsyncClient() as client:
        for attempt in range(5):
            try:
                resp = await client.get(
                    f"{settings.tms_base_url}/v1/shipments/{awb}",
                    headers={"Authorization": f"Bearer {settings.tms_api_key}"},
                    timeout=15.0,
                )
            except httpx.TimeoutException:
                if attempt < 4:
                    await asyncio.sleep(0.3 * (2 ** attempt))
                    continue
                return None
            if resp.status_code == 404:
                return None
            if resp.status_code == 429:
                retry_after = float(resp.headers.get("Retry-After", 2))
                await asyncio.sleep(retry_after)
                continue
            if resp.status_code >= 500 and attempt < 4:
                await asyncio.sleep(0.3 * (2 ** attempt))
                continue
            if not resp.is_success:
                return None
            return resp.json()
    return None


async def _fetch_tms_ndr_by_awb(awb: str) -> dict[str, Any] | None:
    """Fetch /v1/ndr?awb=. Returns the first NDR or None."""
    async with httpx.AsyncClient() as client:
        for attempt in range(5):
            try:
                resp = await client.get(
                    f"{settings.tms_base_url}/v1/ndr",
                    headers={"Authorization": f"Bearer {settings.tms_api_key}"},
                    params={"awb": awb},
                    timeout=15.0,
                )
            except httpx.TimeoutException:
                if attempt < 4:
                    await asyncio.sleep(0.3 * (2 ** attempt))
                    continue
                return None
            if resp.status_code == 404:
                return None
            if resp.status_code == 429:
                retry_after = float(resp.headers.get("Retry-After", 2))
                await asyncio.sleep(retry_after)
                continue
            if resp.status_code >= 500 and attempt < 4:
                await asyncio.sleep(0.3 * (2 ** attempt))
                continue
            if not resp.is_success:
                return None
            data = resp.json()
            ndrs = data.get("ndrs") or data.get("data") or []
            return ndrs[0] if ndrs else None
    return None


@router.get("/shipments", response_model=list[ShipmentSummary])
async def list_shipments(
    db: AsyncSession = Depends(get_db),
    page: int = 1,
    per_page: int = 50,
    ndr_status: str = "open",
    search: Optional[str] = None,
    reason: Optional[str] = None,
) -> list[ShipmentSummary]:
    """
    Return a page of NDR shipments from the TMS, enriched with
    conversation recovery status from our local database.

    Query params:
    - page / per_page  — TMS pagination (default 1 / 50)
    - ndr_status       — open | closed (default open)
    - search           — substring match on AWB, brand, customer name, city
    - reason           — exact reason_code filter (e.g. ADDRESS_ISSUE)
    """
    if not settings.tms_api_key:
        raise HTTPException(status_code=503, detail="TMS_API_KEY not configured")

    tms_page = await _fetch_tms_ndr_page(page, per_page, ndr_status)
    ndrs: list[dict[str, Any]] = tms_page.get("ndrs") or tms_page.get("data") or []

    # Apply client-side filters (TMS has no search/reason query params on /v1/ndr)
    if search:
        q = search.lower()
        ndrs = [
            n for n in ndrs
            if q in (n.get("awb") or "").lower()
            or q in (n.get("brand") or "").lower()
            or q in (n.get("customer", {}).get("name") or "").lower()
            or q in (n.get("address", {}).get("city") or "").lower()
        ]
    if reason:
        ndrs = [n for n in ndrs if n.get("reason_code") == reason]

    if not ndrs:
        return []

    # Bulk-fetch conversations matching any of the AWBs in one SQL query
    awbs = [n["awb"] for n in ndrs]
    result = await db.execute(
        select(Conversation)
        .options(selectinload(Conversation.messages))
        .where(Conversation.awb.in_(awbs))
        .order_by(Conversation.created_at.desc())
    )
    all_convs = result.scalars().all()

    # Build AWB → most-recent conversation map
    awb_to_conv: dict[str, Conversation] = {}
    for conv in all_convs:
        if conv.awb not in awb_to_conv:
            awb_to_conv[conv.awb] = conv

    summaries: list[ShipmentSummary] = []
    for n in ndrs:
        safe = _scrub_ndr(n)
        conv = awb_to_conv.get(safe["awb"])
        summaries.append(
            ShipmentSummary(
                ndr_id=safe.get("ndr_id", ""),
                awb=safe["awb"],
                brand=safe.get("brand"),
                reason_code=safe.get("reason_code"),
                courier_remark=safe.get("courier_remark"),
                attempt_no=safe.get("attempt_no"),
                attempted_at=safe.get("attempted_at"),
                payment_mode=safe.get("payment_mode"),
                city=safe.get("address", {}).get("city"),
                items=[
                    ShipmentItem(
                        sku=i.get("sku"),
                        name=i.get("name"),
                        qty=i.get("qty"),
                    )
                    for i in safe.get("items", [])
                ],
                conversation_id=conv.id if conv else None,
                conversation_status=conv.status.value if conv else None,
                escalated=conv.escalated if conv else False,
            )
        )

    return summaries


@router.get("/shipments/{awb}", response_model=ShipmentDetail)
async def get_shipment(
    awb: str,
    db: AsyncSession = Depends(get_db),
) -> ShipmentDetail:
    """
    Full detail for one shipment AWB.
    Fetches NDR and shipment-level data from TMS in parallel,
    then enriches with our DB conversation record.
    Phone number is never returned.
    """
    if not settings.tms_api_key:
        raise HTTPException(status_code=503, detail="TMS_API_KEY not configured")

    # Fetch NDR and shipment from TMS in parallel
    ndr_task = asyncio.create_task(_fetch_tms_ndr_by_awb(awb))
    ship_task = asyncio.create_task(_fetch_tms_shipment(awb))
    ndr, ship = await asyncio.gather(ndr_task, ship_task)

    if ndr is None and ship is None:
        raise HTTPException(status_code=404, detail=f"AWB {awb} not found in TMS")

    # Use NDR as primary source; fall back to shipment fields
    safe_ndr = _scrub_ndr(ndr) if ndr else {}
    addr = safe_ndr.get("address") or (ship or {}).get("address") or {}

    # Timeline from shipment endpoint
    tms_status = None
    tms_timeline: list[dict[str, Any]] = []
    if ship:
        tms_status = ship.get("status")
        tms_timeline = ship.get("timeline") or []

    # DB conversation (most recent for this AWB)
    result = await db.execute(
        select(Conversation)
        .options(selectinload(Conversation.messages))
        .where(Conversation.awb == awb)
        .order_by(Conversation.created_at.desc())
        .limit(1)
    )
    conv = result.scalar_one_or_none()

    return ShipmentDetail(
        ndr_id=safe_ndr.get("ndr_id", ""),
        awb=awb,
        brand=safe_ndr.get("brand") or (ship or {}).get("brand"),
        reason_code=safe_ndr.get("reason_code"),
        courier_remark=safe_ndr.get("courier_remark"),
        attempt_no=safe_ndr.get("attempt_no"),
        attempted_at=safe_ndr.get("attempted_at"),
        payment_mode=safe_ndr.get("payment_mode") or (ship or {}).get("payment_mode"),
        order_id=safe_ndr.get("order_id") or (ship or {}).get("order_id"),
        customer_name=(safe_ndr.get("customer") or (ship or {}).get("customer") or {}).get("name"),
        expected_delivery_date=(
            safe_ndr.get("expected_delivery_date")
            or (ship or {}).get("expected_delivery_date")
        ),
        address_line1=addr.get("line1"),
        address_city=addr.get("city"),
        address_pincode=addr.get("pincode"),
        items=[
            ShipmentItem(sku=i.get("sku"), name=i.get("name"), qty=i.get("qty"))
            for i in safe_ndr.get("items") or (ship or {}).get("items") or []
        ],
        tms_status=tms_status,
        tms_timeline=[
            {k: v for k, v in t.items() if k not in ("phone",)}
            for t in tms_timeline
        ],
        conversation_id=conv.id if conv else None,
        conversation_status=conv.status.value if conv else None,
        escalated=conv.escalated if conv else False,
        message_count=len(conv.messages) if conv else 0,
    )
