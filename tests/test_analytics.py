"""
Tests for GET /api/dashboard/analytics — aggregated reporting endpoint
used by the Analytics page and the Evaluation ₹ cost panel.
"""
from __future__ import annotations

import uuid

import pytest

from app.models.db_models import Conversation, ConversationStatus


async def _make_conv(db, awb, status, language, reason="CUSTOMER_NOT_REACHABLE", cost=0.0):
    db.add(Conversation(
        id=uuid.uuid4().hex,
        awb=awb,
        brand="TestBrand",
        reason_code=reason,
        language=language,
        status=status,
        estimated_cost_usd=cost,
        ndr_snapshot={"awb": awb, "reason_code": reason, "payment_mode": "COD",
                      "customer": {"name": "T"}, "address": {"city": "Mumbai"}, "items": []},
    ))
    await db.commit()


@pytest.mark.asyncio
async def test_analytics_empty_db_zero_safe(client):
    """With no conversations, endpoint returns zeros and no division errors."""
    resp = await client.get("/api/dashboard/analytics")
    assert resp.status_code == 200
    data = resp.json()
    assert data["totals"]["conversations"] == 0
    assert data["totals"]["rescue_rate_pct"] == 0.0
    c = data["cost_inr"]
    assert c["total_ai_cost_inr"] == 0.0
    assert c["cost_per_rescued_inr"] is None          # zero rescued → no crash
    assert c["avg_ai_cost_per_conversation_inr"] == 0.0
    assert c["estimated"] is True
    assert data["outbound"]["queue_pending"] == 0
    assert data["outbound"]["simulated_calls"] == 0


@pytest.mark.asyncio
async def test_analytics_totals_language_reason_breakdown(client, db_session):
    await _make_conv(db_session, "AN-1", ConversationStatus.RESOLVED, "en",
                     reason="ADDRESS_ISSUE", cost=0.01)
    await _make_conv(db_session, "AN-2", ConversationStatus.RTO, "hi",
                     reason="CUSTOMER_REFUSED")
    await _make_conv(db_session, "AN-3", ConversationStatus.RESOLVED, "ta",
                     reason="ADDRESS_ISSUE")
    await _make_conv(db_session, "AN-4", ConversationStatus.NO_REPLY, "hinglish",
                     reason="CUSTOMER_NOT_REACHABLE")

    resp = await client.get("/api/dashboard/analytics")
    assert resp.status_code == 200
    data = resp.json()

    t = data["totals"]
    assert t["conversations"] >= 4
    assert t["resolved"] >= 2
    assert t["rto"] >= 1
    assert t["no_reply"] >= 1
    assert 0 <= t["rescue_rate_pct"] <= 100

    # Language-wise counts must include every language present
    by_lang = data["by_language"]
    for lang in ("en", "hi", "ta", "hinglish"):
        assert lang in by_lang and by_lang[lang]["total"] >= 1
    assert by_lang["en"]["resolved"] >= 1
    assert by_lang["ta"]["resolved"] >= 1
    assert by_lang["hi"]["rto"] >= 1

    # Reason-wise aggregation
    by_reason = data["by_reason"]
    assert by_reason["ADDRESS_ISSUE"]["total"] >= 2
    assert by_reason["ADDRESS_ISSUE"]["resolved"] >= 2
    assert by_reason["CUSTOMER_NOT_REACHABLE"]["total"] >= 1

    # ₹ costs derived from conversation cost field
    c = data["cost_inr"]
    assert c["total_ai_cost_inr"] > 0            # at least one conversation had cost
    assert c["rescued_shipments"] == t["resolved"]
    assert c["usd_to_inr"] > 0
    assert c["cost_per_rescued_inr"] is not None  # rescued >= 2 → computable


@pytest.mark.asyncio
async def test_analytics_daily_series_and_status_counts(client, db_session):
    await _make_conv(db_session, "AN-D1", ConversationStatus.RESOLVED, "en")
    resp = await client.get("/api/dashboard/analytics")
    data = resp.json()
    assert isinstance(data["daily"], list)
    assert len(data["daily"]) >= 1
    assert data["daily"][-1]["created"] >= 1
    # status counts sum to total conversations
    counts = data["by_status"]
    assert sum(counts.values()) == data["totals"]["conversations"]
