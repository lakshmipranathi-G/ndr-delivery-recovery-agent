"""Tests for TMS client — pagination, rate limiting, retries, idempotency."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import httpx
import pytest
import respx

from app.services.tms_client import (
    TMSClient,
    TMSError,
    TMSUncertainError,
    create_sandbox_tenant,
    valid_reattempt_dates,
    validate_reattempt_date,
    validate_slot,
)


TMS_BASE = "https://d2fx6o52qv8n2b.cloudfront.net"


# ---------------------------------------------------------------------------
# Date / slot validation
# ---------------------------------------------------------------------------

def test_validate_slot_valid():
    assert validate_slot("morning")
    assert validate_slot("afternoon")
    assert validate_slot("evening")


def test_validate_slot_invalid():
    assert not validate_slot("night")
    assert not validate_slot("")
    assert not validate_slot("MORNING")


def test_valid_reattempt_dates_no_sundays():
    dates = valid_reattempt_dates()
    for d in dates:
        assert d.weekday() != 6, f"{d} is a Sunday"
    assert len(dates) >= 1


def test_validate_reattempt_date_out_of_window():
    assert not validate_reattempt_date("2020-01-01")  # far past
    assert not validate_reattempt_date("2030-01-01")  # far future
    assert not validate_reattempt_date("not-a-date")


# ---------------------------------------------------------------------------
# NDR pagination
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@respx.mock
async def test_list_all_ndrs_paginates():
    """list_all_ndrs must follow next_page until null."""
    respx.get(f"{TMS_BASE}/v1/ndr").mock(side_effect=[
        httpx.Response(200, json={"ndrs": [{"ndr_id": "N1"}], "next_page": 2}),
        httpx.Response(200, json={"ndrs": [{"ndr_id": "N2"}], "next_page": None}),
    ])
    async with TMSClient("test-key") as tms:
        result = await tms.list_all_ndrs()
    assert len(result) == 2
    assert result[0]["ndr_id"] == "N1"
    assert result[1]["ndr_id"] == "N2"


# ---------------------------------------------------------------------------
# 500 retry on reads
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@respx.mock
async def test_get_retries_on_500():
    respx.get(f"{TMS_BASE}/v1/ndr").mock(side_effect=[
        httpx.Response(500),
        httpx.Response(500),
        httpx.Response(200, json={"ndrs": [], "next_page": None}),
    ])
    with patch("app.services.tms_client._sleep_backoff", AsyncMock()):
        async with TMSClient("test-key") as tms:
            result = await tms.list_ndrs()
    assert result["ndrs"] == []


@pytest.mark.asyncio
@respx.mock
async def test_get_raises_after_max_retries():
    respx.get(f"{TMS_BASE}/v1/ndr").mock(return_value=httpx.Response(500))
    with patch("app.services.tms_client._sleep_backoff", AsyncMock()):
        async with TMSClient("test-key") as tms:
            with pytest.raises(TMSError):
                await tms.list_ndrs()


# ---------------------------------------------------------------------------
# 429 rate limit on reads
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@respx.mock
async def test_get_respects_retry_after_on_429():
    respx.get(f"{TMS_BASE}/v1/ndr").mock(side_effect=[
        httpx.Response(429, headers={"Retry-After": "1"}),
        httpx.Response(200, json={"ndrs": [], "next_page": None}),
    ])
    with patch("asyncio.sleep", AsyncMock()):
        async with TMSClient("test-key") as tms:
            result = await tms.list_ndrs()
    assert result is not None


# ---------------------------------------------------------------------------
# Write with idempotency key
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@respx.mock
async def test_reattempt_sends_idempotency_key():
    route = respx.post(f"{TMS_BASE}/v1/shipments/TESTAWB001/reattempt").mock(
        return_value=httpx.Response(200, json={"status": "scheduled"})
    )
    async with TMSClient("test-key") as tms:
        await tms.reschedule_reattempt(
            "TESTAWB001", "2026-12-26", "morning", idempotency_key="ikey-123"
        )
    assert route.called
    sent_headers = dict(route.calls[0].request.headers)
    assert "idempotency-key" in sent_headers


# ---------------------------------------------------------------------------
# Write timeout → reconcile → succeed (write already applied)
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@respx.mock
async def test_write_timeout_reconcile_already_applied():
    """
    POST times out. Reconcile shows the write already landed.
    Should return reconciled=True without retrying the write.
    """
    post_route = respx.post(f"{TMS_BASE}/v1/shipments/TESTAWB001/reattempt").mock(
        side_effect=httpx.TimeoutException("timeout")
    )
    get_route = respx.get(f"{TMS_BASE}/v1/shipments/TESTAWB001").mock(
        return_value=httpx.Response(
            200, json={"scheduled_date": "2026-12-26", "reattempt_date": "2026-12-26"}
        )
    )
    with patch("app.services.tms_client._sleep_backoff", AsyncMock()):
        async with TMSClient("test-key") as tms:
            result = await tms.reschedule_reattempt("TESTAWB001", "2026-12-26", "morning")
    assert result.get("reconciled") is True
    assert post_route.call_count == 1  # only tried once — no duplicate write


# ---------------------------------------------------------------------------
# Write timeout → reconcile → not applied → retry
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@respx.mock
async def test_write_timeout_reconcile_not_applied_retries():
    post_calls = 0

    def post_handler(request):
        nonlocal post_calls
        post_calls += 1
        if post_calls < 2:
            raise httpx.TimeoutException("timeout")
        return httpx.Response(200, json={"status": "scheduled"})

    respx.post(f"{TMS_BASE}/v1/shipments/TESTAWB001/reattempt").mock(side_effect=post_handler)
    # Reconcile returns False (write not applied)
    respx.get(f"{TMS_BASE}/v1/shipments/TESTAWB001").mock(
        return_value=httpx.Response(200, json={"scheduled_date": None, "reattempt_date": None})
    )

    with patch("app.services.tms_client._sleep_backoff", AsyncMock()):
        async with TMSClient("test-key") as tms:
            result = await tms.reschedule_reattempt("TESTAWB001", "2026-12-26", "morning")
    assert result.get("status") == "scheduled"
    assert post_calls == 2  # retried exactly once after reconcile confirmed not applied


# ---------------------------------------------------------------------------
# Duplicate prevention — idempotency key same on retry
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@respx.mock
async def test_same_idempotency_key_used_on_retry():
    """The same Idempotency-Key must be sent on the retry, not a new one."""
    seen_keys = []

    def handler(request):
        seen_keys.append(request.headers.get("idempotency-key"))
        if len(seen_keys) == 1:
            raise httpx.TimeoutException("timeout")
        return httpx.Response(200, json={"status": "scheduled"})

    respx.post(f"{TMS_BASE}/v1/shipments/TESTAWB001/reattempt").mock(side_effect=handler)
    respx.get(f"{TMS_BASE}/v1/shipments/TESTAWB001").mock(
        return_value=httpx.Response(200, json={"scheduled_date": None})
    )

    with patch("app.services.tms_client._sleep_backoff", AsyncMock()):
        async with TMSClient("test-key") as tms:
            await tms.reschedule_reattempt(
                "TESTAWB001", "2026-12-26", "morning", idempotency_key="fixed-ikey"
            )
    assert seen_keys[0] == seen_keys[1] == "fixed-ikey"


# ---------------------------------------------------------------------------
# Uncertain outcome — reconcile returns None → TMSUncertainError
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@respx.mock
async def test_uncertain_outcome_raises():
    respx.post(f"{TMS_BASE}/v1/shipments/TESTAWB001/rto").mock(
        side_effect=httpx.TimeoutException("timeout")
    )
    respx.get(f"{TMS_BASE}/v1/shipments/TESTAWB001").mock(
        side_effect=httpx.TimeoutException("timeout")  # reconcile also fails
    )
    with patch("app.services.tms_client._sleep_backoff", AsyncMock()):
        async with TMSClient("test-key") as tms:
            with pytest.raises(TMSUncertainError):
                await tms.mark_rto("TESTAWB001", "Customer refused")


# ---------------------------------------------------------------------------
# Pincode check
# ---------------------------------------------------------------------------

@pytest.mark.asyncio
@respx.mock
async def test_check_pincode_serviceable():
    respx.get(f"{TMS_BASE}/v1/pincodes/400001").mock(
        return_value=httpx.Response(200, json={"serviceable": True})
    )
    async with TMSClient("test-key") as tms:
        assert await tms.check_pincode("400001") is True


@pytest.mark.asyncio
@respx.mock
async def test_check_pincode_not_serviceable():
    respx.get(f"{TMS_BASE}/v1/pincodes/999999").mock(
        return_value=httpx.Response(200, json={"serviceable": False})
    )
    async with TMSClient("test-key") as tms:
        assert await tms.check_pincode("999999") is False
