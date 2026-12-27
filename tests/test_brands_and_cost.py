"""
Regression tests for the two fixes:
  1. Brand Configuration "Unexpected token" error — legacy rows storing
     allowed/restricted actions as comma-strings must serialize as JSON lists,
     and CRUD + prompt-preview must keep working.
  2. Evaluation ₹ cost panel — /api/dashboard/analytics must expose
     cost_per_rescued_inr with the documented formula and zero-safe N/A.
"""
from __future__ import annotations

import uuid

import pytest

from app.models.db_models import BrandConfig, Conversation, ConversationStatus


# ── Fixtures ──────────────────────────────────────────────────────────────────

async def _legacy_brand(db):
    """A brand stored the OLD way: comma-string actions (root-cause reproducer)."""
    db.add(BrandConfig(
        brand_name="LegacyStrBrand",
        agent_name="Legacy Agent",
        tone="friendly",
        allowed_languages="en, hinglish",            # string (valid)
        allowed_actions="reattempt, address_update, prepaid",   # legacy string, not list
        restricted_actions="rto, opt_out",                         # legacy string
        greeting=None,
        recovery_instructions=None,
        active=True,
    ))
    await db.commit()


async def _make_conv(db, awb, status, cost_usd=0.0):
    db.add(Conversation(
        id=uuid.uuid4().hex,
        awb=awb,
        brand="B",
        reason_code="CUSTOMER_NOT_REACHABLE",
        language="en",
        status=status,
        estimated_cost_usd=cost_usd,
        ndr_snapshot={"awb": awb, "reason_code": "CUSTOMER_NOT_REACHABLE",
                      "payment_mode": "COD", "customer": {"name": "T"},
                      "address": {"city": "Mumbai"}, "items": []},
    ))
    await db.commit()


BRAND_PAYLOAD = {
    "brand_name": "NewBrand",
    "agent_name": "Neo Agent",
    "tone": "professional",
    "allowed_languages": "en,ta",
    "allowed_actions": ["reattempt", "prepaid"],
    "restricted_actions": ["rto"],
    "greeting": "Hello!",
    "recovery_instructions": None,
    "active": True,
}


# ── 1. Brand serialization with legacy string rows ───────────────────────────

@pytest.mark.asyncio
async def test_brands_list_ok_with_legacy_string_actions(client, db_session):
    """GET /api/brands must return valid JSON even when a row stores
    comma-string action columns (previous 500 → frontend 'Unexpected token')."""
    await _legacy_brand(db_session)
    resp = await client.get("/api/brands")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    legacy = next((b for b in data if b["brand_name"] == "LegacyStrBrand"), None)
    assert legacy is not None
    assert legacy["allowed_languages"] == "en, hinglish"
    assert legacy["allowed_actions"] == ["reattempt", "address_update", "prepaid"]
    assert legacy["restricted_actions"] == ["rto", "opt_out"]


@pytest.mark.asyncio
async def test_brand_get_and_prompt_preview_with_legacy_row(client, db_session):
    await _legacy_brand(db_session)
    r = await client.get("/api/brands/LegacyStrBrand")
    assert r.status_code == 200
    assert r.json()["allowed_actions"] == ["reattempt", "address_update", "prepaid"]

    p = await client.get("/api/brands/LegacyStrBrand/prompt-preview")
    assert p.status_code == 200, p.text
    frag = p.json()["prompt_fragment"]
    assert "reattempt" in frag and "address_update" in frag


@pytest.mark.asyncio
async def test_brand_create_update_roundtrip(client, db_session):
    # Create
    r = await client.post("/api/brands", json=BRAND_PAYLOAD)
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["allowed_actions"] == ["reattempt", "prepaid"]
    assert created["restricted_actions"] == ["rto"]

    # Duplicate is rejected with a readable JSON detail
    dup = await client.post("/api/brands", json=BRAND_PAYLOAD)
    assert dup.status_code == 409
    assert "already exists" in dup.json()["detail"]

    # Update — existing data preserved, fields replaced with normalized values
    upd_payload = dict(BRAND_PAYLOAD)
    upd_payload["agent_name"] = "Renamed Agent"
    upd_payload["allowed_actions"] = "rto, opt_out"          # string form must normalize
    upd_payload["restricted_actions"] = None
    u = await client.put("/api/brands/NewBrand", json=upd_payload)
    assert u.status_code == 200, u.text
    updated = u.json()
    assert updated["agent_name"] == "Renamed Agent"
    assert updated["allowed_actions"] == ["rto", "opt_out"]
    assert updated["restricted_actions"] is None
    assert updated["tone"] == "professional"                  # untouched field persists

    # Unknown brand → readable 404 JSON (not a plain-text 500)
    nf = await client.get("/api/brands/DoesNotExist")
    assert nf.status_code == 404
    assert "not found" in nf.json()["detail"]

    # Blank name is rejected before touching the DB
    bad = dict(BRAND_PAYLOAD); bad["brand_name"] = "   "
    r422 = await client.post("/api/brands", json=bad)
    assert r422.status_code == 422


# ── 2. ₹ cost metrics from /api/dashboard/analytics ──────────────────────────

@pytest.mark.asyncio
async def test_cost_per_rescued_is_none_when_zero_rescued(client, db_session):
    await _make_conv(db_session, "COST-A", ConversationStatus.RTO)
    resp = await client.get("/api/dashboard/analytics")
    assert resp.status_code == 200
    c = resp.json()["cost_inr"]
    assert c["rescued_shipments"] == 0
    assert c["cost_per_rescued_inr"] is None            # N/A case — no division


@pytest.mark.asyncio
async def test_cost_per_rescued_formula(client, db_session):
    # 3 conversations: 2 rescued with recorded AI cost, 1 RTO with none.
    await _make_conv(db_session, "COST-R1", ConversationStatus.RESOLVED, cost_usd=0.01)
    await _make_conv(db_session, "COST-R2", ConversationStatus.RESOLVED, cost_usd=0.02)
    await _make_conv(db_session, "COST-X1", ConversationStatus.RTO)
    await _legacy_brand(db_session)   # unrelated rows must not break analytics

    resp = await client.get("/api/dashboard/analytics")
    assert resp.status_code == 200
    d = resp.json()
    c = d["cost_inr"]

    rate = c["usd_to_inr"]
    expected_ai = round(0.03 * rate, 4)
    assert abs(c["total_ai_cost_inr"] - expected_ai) < 1e-3
    assert c["rescued_shipments"] == d["totals"]["resolved"]
    assert c["rescued_shipments"] >= 2

    expected_ops = c["ops_cost_inr"] + c["outbound_call_cost_inr"] + c["total_ai_cost_inr"]
    assert abs(c["total_recovery_cost_inr"] - round(expected_ops, 4)) < 1e-3
    expected_per_rescued = round(c["total_recovery_cost_inr"] / c["rescued_shipments"], 4)
    assert abs(c["cost_per_rescued_inr"] - expected_per_rescued) < 1e-3

    # Average AI cost per conversation = total AI ₹ / conversations
    total_convs = d["totals"]["conversations"]
    assert total_convs >= 3
    assert abs(c["avg_ai_cost_per_conversation_inr"] - round(c["total_ai_cost_inr"] / total_convs, 6)) < 1e-5

    # Estimated flag + configurable FX rate present for the ESTIMATED label
    assert c["estimated"] is True
    assert rate > 0
