"""
Tests for Shipment Management TMS integration (GET /api/dashboard/shipments).

Covers:
  1. Successful shipment list from TMS (HTTP 200)
  2. TMS 401 → 503 (was 500 before the fix — root-cause regression guard)
  3. TMS 403 → 503
  4. TMS 404 → 502
  5. TMS 500 (all retries exhausted) → 502
  6. TMS timeout (all retries exhausted) → 504
  7. Network error → 502
  8. TMS 429 rate-limit is retried and succeeds on retry
  9. No TMS key configured → 503 (existing guard)
 10. Response is PII-safe: no phone numbers leaked to client

No TMS credentials are needed — all TMS calls are mocked.
"""
from __future__ import annotations

import json
from unittest.mock import AsyncMock, MagicMock, patch, call

import httpx
import pytest


# ── helpers ──────────────────────────────────────────────────────────────────

def _mock_tms_response(status: int, body: dict | None = None) -> MagicMock:
    r = MagicMock()
    r.status_code = status
    r.headers = {}
    r.is_success = 200 <= status < 300
    r.json = MagicMock(return_value=body or {})

    def _raise():
        if status >= 400:
            raise httpx.HTTPStatusError(
                str(status), request=MagicMock(),
                response=MagicMock(status_code=status))
    r.raise_for_status = MagicMock(side_effect=_raise)
    return r


GOOD_NDR_PAGE = {
    "ndrs": [
        {
            "ndr_id": "NDR001", "awb": "AWB001", "brand": "TestBrand",
            "reason_code": "CUSTOMER_NOT_REACHABLE",
            "courier_remark": "No answer", "attempt_no": 1,
            "attempted_at": "2026-12-27T10:00:00Z",
            "payment_mode": "COD",
            "customer": {"name": "Test User", "phone": "9999999999"},
            "address": {"line1": "123 St", "city": "Mumbai", "pincode": "400001"},
            "items": [{"sku": "SKU1", "name": "T-shirt", "qty": 1}],
        }
    ]
}


# ── 1. Successful retrieval ───────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_shipments_200_success(client):
    good = _mock_tms_response(200, GOOD_NDR_PAGE)
    with patch("app.api.dashboard_routes.httpx.AsyncClient") as M:
        M.return_value.__aenter__.return_value.get = AsyncMock(return_value=good)
        r = await client.get("/api/dashboard/shipments",
                             params={"page": 1, "per_page": 5, "ndr_status": "open"})
    assert r.status_code == 200
    rows = r.json()
    assert isinstance(rows, list) and len(rows) == 1
    assert rows[0]["awb"] == "AWB001"


# ── 2. TMS 401 → was HTTP 500, must now be 503 ───────────────────────────────

@pytest.mark.asyncio
async def test_shipments_tms_401_returns_503_not_500(client):
    """ROOT-CAUSE REGRESSION GUARD: before the fix, TMS 401 caused
    raise_for_status() → unhandled HTTPStatusError → HTTP 500.
    After the fix it must map to HTTP 503."""
    bad = _mock_tms_response(401)
    with patch("app.api.dashboard_routes.httpx.AsyncClient") as M:
        M.return_value.__aenter__.return_value.get = AsyncMock(return_value=bad)
        r = await client.get("/api/dashboard/shipments",
                             params={"page": 1, "per_page": 5, "ndr_status": "open"})
    assert r.status_code == 503, (
        f"TMS 401 must return 503 (was 500 before fix), got {r.status_code}"
    )
    detail = r.json().get("detail", "")
    # Must give a useful message but not leak the key
    assert "TMS" in detail or "authentication" in detail.lower()
    assert "Bearer" not in detail
    assert "tms_" not in detail.lower()


# ── 3. TMS 403 → 503 ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_shipments_tms_403_returns_503(client):
    bad = _mock_tms_response(403)
    with patch("app.api.dashboard_routes.httpx.AsyncClient") as M:
        M.return_value.__aenter__.return_value.get = AsyncMock(return_value=bad)
        r = await client.get("/api/dashboard/shipments",
                             params={"page": 1, "per_page": 5, "ndr_status": "open"})
    assert r.status_code == 503


# ── 4. TMS 404 → 502 ─────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_shipments_tms_404_returns_502(client):
    bad = _mock_tms_response(404)
    with patch("app.api.dashboard_routes.httpx.AsyncClient") as M:
        M.return_value.__aenter__.return_value.get = AsyncMock(return_value=bad)
        r = await client.get("/api/dashboard/shipments",
                             params={"page": 1, "per_page": 5, "ndr_status": "open"})
    assert r.status_code == 502


# ── 5. TMS 500 all retries exhausted → 502 ───────────────────────────────────

@pytest.mark.asyncio
async def test_shipments_tms_500_all_retries_returns_502(client):
    bad = _mock_tms_response(500)
    with patch("app.api.dashboard_routes.httpx.AsyncClient") as M, \
         patch("app.api.dashboard_routes.asyncio.sleep", AsyncMock()):
        M.return_value.__aenter__.return_value.get = AsyncMock(return_value=bad)
        r = await client.get("/api/dashboard/shipments",
                             params={"page": 1, "per_page": 5, "ndr_status": "open"})
    assert r.status_code == 502


# ── 6. TMS timeout all retries → 504 ─────────────────────────────────────────

@pytest.mark.asyncio
async def test_shipments_tms_timeout_returns_504(client):
    with patch("app.api.dashboard_routes.httpx.AsyncClient") as M, \
         patch("app.api.dashboard_routes.asyncio.sleep", AsyncMock()):
        M.return_value.__aenter__.return_value.get = AsyncMock(
            side_effect=httpx.TimeoutException("timeout"))
        r = await client.get("/api/dashboard/shipments",
                             params={"page": 1, "per_page": 5, "ndr_status": "open"})
    assert r.status_code == 504


# ── 7. Network error → 502 ───────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_shipments_network_error_returns_502(client):
    with patch("app.api.dashboard_routes.httpx.AsyncClient") as M, \
         patch("app.api.dashboard_routes.asyncio.sleep", AsyncMock()):
        M.return_value.__aenter__.return_value.get = AsyncMock(
            side_effect=httpx.ConnectError("refused"))
        r = await client.get("/api/dashboard/shipments",
                             params={"page": 1, "per_page": 5, "ndr_status": "open"})
    assert r.status_code == 502


# ── 8. TMS 429 retried; succeeds on second call ───────────────────────────────

@pytest.mark.asyncio
async def test_shipments_tms_429_retried_then_success(client):
    rate_limited = _mock_tms_response(429)
    rate_limited.headers = {"Retry-After": "0"}
    good = _mock_tms_response(200, GOOD_NDR_PAGE)
    with patch("app.api.dashboard_routes.httpx.AsyncClient") as M, \
         patch("app.api.dashboard_routes.asyncio.sleep", AsyncMock()):
        M.return_value.__aenter__.return_value.get = AsyncMock(
            side_effect=[rate_limited, good])
        r = await client.get("/api/dashboard/shipments",
                             params={"page": 1, "per_page": 5, "ndr_status": "open"})
    assert r.status_code == 200


# ── 9. No TMS key → 503 ──────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_shipments_no_tms_key_returns_503(client):
    from unittest.mock import patch as _patch
    from app.core.config import settings as _s
    orig = _s.tms_api_key
    try:
        _s.tms_api_key = ""
        r = await client.get("/api/dashboard/shipments",
                             params={"page": 1, "per_page": 5, "ndr_status": "open"})
        assert r.status_code == 503
        assert "TMS_API_KEY" in r.json().get("detail", "")
    finally:
        _s.tms_api_key = orig


# ── 10. Response is PII-safe (phone number stripped) ─────────────────────────

@pytest.mark.asyncio
async def test_shipments_response_strips_phone(client):
    good = _mock_tms_response(200, GOOD_NDR_PAGE)
    with patch("app.api.dashboard_routes.httpx.AsyncClient") as M:
        M.return_value.__aenter__.return_value.get = AsyncMock(return_value=good)
        r = await client.get("/api/dashboard/shipments",
                             params={"page": 1, "per_page": 5, "ndr_status": "open"})
    assert r.status_code == 200
    body_text = r.text
    assert "9999999999" not in body_text, "Phone number must be stripped before returning to client"
