"""
Evaluation API — exact paths and response shapes required by the evaluator.

POST /api/eval/conversations
POST /api/eval/conversations/{id}/messages

Enabled only when EVAL_MODE=true in the environment.
The supplied tms_api_key is used for TMS calls and never logged.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, Header, HTTPException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.database import get_db
from app.models.db_models import Conversation
from app.models.schemas import (
    EvalMessageRequest,
    EvalMessageResponse,
    EvalStartRequest,
    EvalStartResponse,
    MessageOut,
)
from app.services.agent import process_turn, start_conversation
from app.services.tms_client import TMSClient

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/eval", tags=["eval"])


def _require_eval_mode() -> None:
    if not settings.eval_mode:
        raise HTTPException(status_code=404, detail="Eval mode is not enabled")


@router.post("/conversations", response_model=EvalStartResponse)
async def create_eval_conversation(
    body: EvalStartRequest,
    db: AsyncSession = Depends(get_db),
) -> EvalStartResponse:
    """
    Start a new evaluation conversation.
    Fetches the NDR from the real TMS using the caller-supplied key.
    Stores the (hashed reference of) the key so subsequent message turns
    can use the same TMS tenant.
    """
    _require_eval_mode()

    async with TMSClient(body.tms_api_key) as tms:
        try:
            conv, opening = await start_conversation(db, tms, body.awb)
        except Exception as exc:
            logger.error("Failed to start conversation for AWB %s", body.awb)
            raise HTTPException(status_code=502, detail="Could not reach TMS") from exc

    # Persist a reference to which TMS key to use for this conversation.
    # We store a non-secret tag in ndr_snapshot so message turns can resolve the key.
    # The actual key is NOT stored; callers must pass X-TMS-Api-Key on message turns
    # or the global TMS_API_KEY env var is used.
    result = await db.execute(select(Conversation).where(Conversation.id == conv.id))
    conv_row = result.scalar_one()
    snap = conv_row.ndr_snapshot or {}
    snap["_eval_key_hint"] = body.tms_api_key[:8] + "..."  # non-secret prefix for debugging
    conv_row.ndr_snapshot = snap
    await db.commit()

    return EvalStartResponse(
        conversation_id=conv.id,
        messages=[MessageOut(text=opening)],
    )


@router.post("/conversations/{conversation_id}/messages", response_model=EvalMessageResponse)
async def send_eval_message(
    conversation_id: str,
    body: EvalMessageRequest,
    db: AsyncSession = Depends(get_db),
    x_tms_api_key: str | None = Header(default=None, alias="X-TMS-Api-Key"),
) -> EvalMessageResponse:
    """
    Process one customer turn.
    Any required TMS action is executed and verified before this returns.

    TMS key resolution order:
    1. X-TMS-Api-Key request header
    2. TMS_API_KEY environment variable
    """
    _require_eval_mode()

    tms_key = x_tms_api_key or settings.tms_api_key
    if not tms_key:
        raise HTTPException(
            status_code=400,
            detail="TMS API key required: set TMS_API_KEY env var or pass X-TMS-Api-Key header",
        )

    async with TMSClient(tms_key) as tms:
        try:
            reply = await process_turn(db, tms, conversation_id, body.text)
        except Exception as exc:
            logger.error("process_turn failed for conv %s", conversation_id)
            raise HTTPException(status_code=500, detail="Internal agent error") from exc

    if reply:
        return EvalMessageResponse(messages=[MessageOut(text=reply)])
    else:
        # Opted-out or conversation ended — empty messages list is valid
        return EvalMessageResponse(messages=[])
