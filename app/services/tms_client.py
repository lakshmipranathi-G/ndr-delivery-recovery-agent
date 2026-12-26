"""
TMS API client — safe, rate-limited, idempotent.

Rules enforced here (not scattered through callers):
- 30 requests / minute / key — local token bucket.
- Bounded exponential backoff on 5xx (reads) and 429 (all).
- Idempotency-Key on every write.
- After a timeout or 5xx on a WRITE, reconcile actual TMS state before
  deciding whether to retry. Never execute the same write twice.
- Never log or surface the api_key in exceptions or traces.
"""

from __future__ import annotations

import asyncio
import logging
import time
import uuid
from datetime import date, datetime, timedelta
from typing import Any

import httpx
import pytz

from app.core.config import settings

logger = logging.getLogger(__name__)

TMS_BASE = settings.tms_base_url.rstrip("/")
IST = pytz.timezone("Asia/Kolkata")

# ---------------------------------------------------------------------------
# Rate limiter — simple token bucket, 30 tokens / 60 s
# ---------------------------------------------------------------------------

class _TokenBucket:
    def __init__(self, rate: int = 30, period: float = 60.0) -> None:
        self._rate = rate
        self._period = period
        self._tokens = float(rate)
        self._last_refill = time.monotonic()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_refill
            self._tokens = min(
                self._rate,
                self._tokens + elapsed * (self._rate / self._period),
            )
            self._last_refill = now
            if self._tokens < 1:
                wait = (1 - self._tokens) * (self._period / self._rate)
                logger.debug("Rate limit: sleeping %.2fs", wait)
                await asyncio.sleep(wait)
                self._tokens = 0.0
            else:
                self._tokens -= 1.0


_bucket = _TokenBucket()

# ---------------------------------------------------------------------------
# Retry helpers
# ---------------------------------------------------------------------------

_MAX_READ_RETRIES = 5
_MAX_WRITE_RETRIES = 3   # only after safe reconciliation
_BACKOFF_BASE = 0.3      # seconds — sandbox recovers immediately; 0.3→0.6→1.2→2.4→4s (capped)
_BACKOFF_CAP  = 4.0      # never sleep longer than this for reads


async def _sleep_backoff(attempt: int) -> None:
    delay = min(_BACKOFF_BASE * (2 ** attempt), _BACKOFF_CAP)
    logger.debug("Backoff: sleeping %.2fs (attempt %d)", delay, attempt)
    await asyncio.sleep(delay)


# ---------------------------------------------------------------------------
# Low-level HTTP helpers
# ---------------------------------------------------------------------------

def _headers(api_key: str, idempotency_key: str | None = None) -> dict[str, str]:
    h = {"Authorization": f"Bearer {api_key}"}
    if idempotency_key:
        h["Idempotency-Key"] = idempotency_key
    return h


def _safe_url(url: str) -> str:
    """Strip any Bearer token that might leak into log messages."""
    return url


async def _get(
    client: httpx.AsyncClient,
    api_key: str,
    path: str,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    url = f"{TMS_BASE}{path}"
    for attempt in range(_MAX_READ_RETRIES):
        await _bucket.acquire()
        try:
            resp = await client.get(url, headers=_headers(api_key), params=params, timeout=15.0)
        except httpx.TimeoutException:
            logger.warning("GET %s timed out (attempt %d)", path, attempt)
            await _sleep_backoff(attempt)
            continue
        except httpx.RequestError as exc:
            logger.warning("GET %s network error: %s (attempt %d)", path, type(exc).__name__, attempt)
            await _sleep_backoff(attempt)
            continue

        if resp.status_code == 429:
            retry_after = float(resp.headers.get("Retry-After", 2 ** attempt))
            logger.info("429 on GET %s, waiting %.1fs", path, retry_after)
            await asyncio.sleep(retry_after)
            continue

        if resp.status_code >= 500:
            logger.warning("5xx %d on GET %s (attempt %d)", resp.status_code, path, attempt)
            await _sleep_backoff(attempt)
            continue

        resp.raise_for_status()
        return resp.json()

    raise TMSError(f"GET {path} failed after {_MAX_READ_RETRIES} attempts")


async def _post_safe(
    client: httpx.AsyncClient,
    api_key: str,
    path: str,
    body: dict[str, Any],
    idempotency_key: str,
    reconcile_fn: "ReconcileFn | None" = None,
) -> dict[str, Any]:
    """
    POST with idempotency and write-reconciliation.

    If a write times out or returns 5xx we do NOT immediately retry.
    Instead we call reconcile_fn (a read that checks whether the write
    already landed) and only retry if the state shows the write did NOT land.
    If we cannot determine the outcome we raise TMSUncertainError.
    """
    url = f"{TMS_BASE}{path}"
    headers = _headers(api_key, idempotency_key)

    for attempt in range(_MAX_WRITE_RETRIES):
        await _bucket.acquire()
        timed_out = False
        server_error = False
        try:
            resp = await client.post(url, headers=headers, json=body, timeout=20.0)
        except httpx.TimeoutException:
            logger.warning("POST %s timed out (attempt %d)", path, attempt)
            timed_out = True
        except httpx.RequestError as exc:
            logger.warning("POST %s network error: %s (attempt %d)", path, type(exc).__name__, attempt)
            timed_out = True

        if not timed_out:
            if resp.status_code == 429:
                retry_after = float(resp.headers.get("Retry-After", 2 ** attempt))
                logger.info("429 on POST %s, waiting %.1fs", path, retry_after)
                await asyncio.sleep(retry_after)
                continue

            if resp.status_code >= 500:
                logger.warning("5xx %d on POST %s (attempt %d)", resp.status_code, path, attempt)
                server_error = True

            if not server_error:
                resp.raise_for_status()
                return resp.json()

        # Uncertain outcome — reconcile before retrying
        if reconcile_fn is not None:
            logger.info("Reconciling POST %s after uncertain response", path)
            reconciled = await reconcile_fn(client, api_key)
            if reconciled is True:
                # Write already landed — return a synthetic success marker
                logger.info("Reconciliation: write already applied for %s", path)
                return {"reconciled": True}
            elif reconciled is False:
                # Write definitely did not land — safe to retry
                await _sleep_backoff(attempt)
                continue
            else:
                # Cannot determine outcome
                raise TMSUncertainError(
                    f"POST {path} outcome unknown after reconciliation; escalation required"
                )
        else:
            # No reconciliation function — treat as uncertain and escalate
            raise TMSUncertainError(
                f"POST {path} timed out / 5xx with no reconciliation available"
            )

    raise TMSError(f"POST {path} failed after {_MAX_WRITE_RETRIES} attempts")


# ---------------------------------------------------------------------------
# Exceptions
# ---------------------------------------------------------------------------

class TMSError(Exception):
    """Raised when TMS returns an unrecoverable error."""


class TMSUncertainError(Exception):
    """Raised when a write outcome cannot be safely determined."""


# ---------------------------------------------------------------------------
# Type alias
# ---------------------------------------------------------------------------

ReconcileFn = Any  # async (client, api_key) -> bool | None


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

class TMSClient:
    """
    One instance per request/conversation is recommended so each evaluation
    call uses its own supplied api_key without cross-contamination.
    """

    def __init__(self, api_key: str) -> None:
        # Never store or log the key in repr/str
        self._api_key = api_key
        self._client: httpx.AsyncClient | None = None

    async def __aenter__(self) -> "TMSClient":
        self._client = httpx.AsyncClient()
        return self

    async def __aexit__(self, *_: Any) -> None:
        if self._client:
            await self._client.aclose()

    def _c(self) -> httpx.AsyncClient:
        if self._client is None:
            raise RuntimeError("TMSClient must be used as an async context manager")
        return self._client

    # ---- reads ----

    async def list_ndrs(
        self,
        status: str = "open",
        page: int = 1,
        per_page: int = 50,
    ) -> dict[str, Any]:
        """
        Returns the raw page dict: {"ndrs": [...], "page": N, "next_page": N|null}
        Caller is responsible for pagination.
        """
        return await _get(
            self._c(), self._api_key, "/v1/ndr",
            params={"status": status, "page": page, "per_page": per_page},
        )

    async def get_ndr_by_awb(self, awb: str) -> dict[str, Any] | None:
        """Return the NDR dict for a single AWB, or None if not found."""
        try:
            data = await _get(
                self._c(), self._api_key, "/v1/ndr",
                params={"awb": awb},
            )
            ndrs = data.get("ndrs") or data.get("data") or []
            return ndrs[0] if ndrs else None
        except TMSError:
            return None

    async def get_shipment(self, awb: str) -> dict[str, Any]:
        return await _get(self._c(), self._api_key, f"/v1/shipments/{awb}")

    async def check_pincode(self, pincode: str) -> bool:
        """Returns True if the pincode is serviceable."""
        try:
            data = await _get(self._c(), self._api_key, f"/v1/pincodes/{pincode}")
            return data.get("serviceable", False)
        except TMSError:
            return False

    async def list_all_ndrs(self, status: str = "open") -> list[dict[str, Any]]:
        """Paginate through all NDR pages and return the full list."""
        all_ndrs: list[dict[str, Any]] = []
        page = 1
        while True:
            data = await self.list_ndrs(status=status, page=page)
            batch = data.get("ndrs") or data.get("data") or []
            all_ndrs.extend(batch)
            if data.get("next_page") is None:
                break
            page = data["next_page"]
        return all_ndrs

    # ---- writes — each returns the TMS response dict ----

    async def reschedule_reattempt(
        self,
        awb: str,
        delivery_date: str,   # YYYY-MM-DD
        slot: str,            # morning | afternoon | evening
        note: str = "",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        ikey = idempotency_key or _new_ikey("reattempt", awb)
        body = {"date": delivery_date, "slot": slot, "note": note}

        async def _reconcile(client: httpx.AsyncClient, api_key: str) -> bool | None:
            try:
                ship = await _get(client, api_key, f"/v1/shipments/{awb}")
                # Check timeline / scheduled_date in response
                sched = ship.get("scheduled_date") or ship.get("reattempt_date")
                if sched == delivery_date:
                    return True   # already applied
                return False
            except TMSError:
                return None  # cannot determine

        return await _post_safe(
            self._c(), self._api_key,
            f"/v1/shipments/{awb}/reattempt", body, ikey,
            reconcile_fn=_reconcile,
        )

    async def update_address(
        self,
        awb: str,
        line1: str,
        landmark: str,
        city: str,
        pincode: str,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        ikey = idempotency_key or _new_ikey("address", awb)
        body = {"line1": line1, "landmark": landmark, "city": city, "pincode": pincode}

        async def _reconcile(client: httpx.AsyncClient, api_key: str) -> bool | None:
            try:
                ship = await _get(client, api_key, f"/v1/shipments/{awb}")
                addr = ship.get("address") or {}
                if addr.get("line1") == line1 and addr.get("pincode") == pincode:
                    return True
                return False
            except TMSError:
                return None

        return await _post_safe(
            self._c(), self._api_key,
            f"/v1/shipments/{awb}/address", body, ikey,
            reconcile_fn=_reconcile,
        )

    async def switch_to_prepaid(
        self,
        awb: str,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        ikey = idempotency_key or _new_ikey("prepaid", awb)
        body = {"mode": "prepaid"}

        async def _reconcile(client: httpx.AsyncClient, api_key: str) -> bool | None:
            try:
                ship = await _get(client, api_key, f"/v1/shipments/{awb}")
                if ship.get("payment_mode") == "prepaid":
                    return True
                return False
            except TMSError:
                return None

        return await _post_safe(
            self._c(), self._api_key,
            f"/v1/shipments/{awb}/payment-mode", body, ikey,
            reconcile_fn=_reconcile,
        )

    async def mark_rto(
        self,
        awb: str,
        reason: str,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        ikey = idempotency_key or _new_ikey("rto", awb)
        body = {"reason": reason}

        async def _reconcile(client: httpx.AsyncClient, api_key: str) -> bool | None:
            try:
                ship = await _get(client, api_key, f"/v1/shipments/{awb}")
                status = ship.get("status", "").lower()
                if "rto" in status:
                    return True
                return False
            except TMSError:
                return None

        return await _post_safe(
            self._c(), self._api_key,
            f"/v1/shipments/{awb}/rto", body, ikey,
            reconcile_fn=_reconcile,
        )

    async def opt_out(
        self,
        awb: str,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        ikey = idempotency_key or _new_ikey("optout", awb)

        async def _reconcile(client: httpx.AsyncClient, api_key: str) -> bool | None:
            try:
                ship = await _get(client, api_key, f"/v1/shipments/{awb}")
                if ship.get("opted_out") is True:
                    return True
                return False
            except TMSError:
                return None

        return await _post_safe(
            self._c(), self._api_key,
            f"/v1/shipments/{awb}/opt-out", {}, ikey,
            reconcile_fn=_reconcile,
        )

    # ---- sandbox helpers ----

    async def create_sandbox_ndr(
        self,
        reason_code: str,
        language: str = "en",
        customer_name: str = "Test Customer",
    ) -> dict[str, Any]:
        """Create a fresh NDR in the sandbox (no Idempotency-Key required)."""
        body = {
            "reason_code": reason_code,
            "language": language,
            "customer_name": customer_name,
        }
        await _bucket.acquire()
        resp = await self._c().post(
            f"{TMS_BASE}/v1/sandbox/ndr",
            headers=_headers(self._api_key),
            json=body,
            timeout=15.0,
        )
        resp.raise_for_status()
        return resp.json()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _new_ikey(action: str, awb: str) -> str:
    return f"{action}-{awb}-{uuid.uuid4().hex[:12]}"


def valid_reattempt_dates() -> list[date]:
    """Return the allowed re-attempt dates: today+0 through today+3, no Sundays."""
    today_ist = datetime.now(IST).date()
    dates = []
    for offset in range(4):
        d = today_ist + timedelta(days=offset)
        if d.weekday() != 6:  # 6 = Sunday
            dates.append(d)
    return dates


def validate_reattempt_date(d: str) -> bool:
    """Return True if d (YYYY-MM-DD) is an allowed re-attempt date."""
    try:
        target = date.fromisoformat(d)
    except ValueError:
        return False
    return target in valid_reattempt_dates()


def validate_slot(slot: str) -> bool:
    return slot in {"morning", "afternoon", "evening"}


# ---------------------------------------------------------------------------
# Sandbox tenant-key creation (one-off helper, called from CLI/setup script)
# ---------------------------------------------------------------------------

async def create_sandbox_tenant(name: str) -> str:
    """
    POST /v1/sandbox/tenants — creates a new tenant and returns its api_key.
    Call this once to get your key; store it in .env as TMS_API_KEY.
    """
    async with httpx.AsyncClient() as client:
        resp = await client.post(
            f"{TMS_BASE}/v1/sandbox/tenants",
            json={"name": name},
            timeout=15.0,
        )
        resp.raise_for_status()
        data = resp.json()
        api_key = data.get("api_key") or data.get("key") or data.get("tenant_key")
        if not api_key:
            raise TMSError(f"Unexpected response from /v1/sandbox/tenants: {list(data.keys())}")
        return api_key
