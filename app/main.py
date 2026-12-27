"""FastAPI application entry point."""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.brand_routes import router as brand_router
from app.api.dashboard_routes import router as dashboard_router
from app.api.eval_routes import router as eval_router
from app.core.config import settings
from app.core.database import init_db

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

# Resolve paths relative to this file so they work regardless of CWD
_HERE = Path(__file__).parent
_STATIC_DIR = _HERE / "static"
_TEMPLATES_DIR = _HERE / "templates"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Fail fast with a clear message if credentials are missing.
    # Only checked at real startup — not during pytest (which overrides keys via env vars).
    settings.validate_required_for_runtime()
    await init_db()
    logger.info("Database initialised. EVAL_MODE=%s", settings.eval_mode)

    # On PostgreSQL deployments (Render + Neon), run the idempotent demo seeder
    # so the app displays all demonstration data on a fresh deploy.
    # seed_demo.seed() is completely idempotent: it skips rows that already exist
    # and never deletes anything. The local SQLite path is unaffected.
    from app.core.database import DB_DIALECT
    if DB_DIALECT == "postgresql":
        try:
            from seed_demo import seed as _seed
            created, skipped, brands_added = await _seed()
            logger.info(
                "Demo seed completed: +%d conversations, %d existing, +%d brands.",
                created, skipped, brands_added,
            )
        except Exception as exc:
            logger.warning("Demo seed step failed (non-fatal): %s", exc)

    yield


def create_app() -> FastAPI:
    app = FastAPI(
        title="Dellivery NDR Recovery Agent",
        version="1.0.0",
        description="AI-powered last-mile delivery recovery for Dellivery",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # ── API routers ───────────────────────────────────
    app.include_router(eval_router)
    app.include_router(dashboard_router)
    app.include_router(brand_router)

    # ── Static files (/static/css/…, /static/js/…) ───
    if _STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    # ── Health ────────────────────────────────────────
    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok", "eval_mode": settings.eval_mode}

    # ── Frontend shell — serve index.html for / ───────
    @app.get("/", include_in_schema=False)
    async def frontend() -> FileResponse:
        index = _TEMPLATES_DIR / "index.html"
        return FileResponse(str(index))

    # ── Customer portal ───────────────────────────────
    @app.get("/customer", include_in_schema=False)
    async def customer_portal() -> FileResponse:
        page = _TEMPLATES_DIR / "customer.html"
        return FileResponse(str(page))

    # Catch-all for client-side hash routes (e.g. /#queue)
    # so a hard refresh on any hash still loads the shell
    @app.get("/{full_path:path}", include_in_schema=False)
    async def catch_all(full_path: str) -> FileResponse:
        # Only serve the SPA for non-API, non-static paths
        if not full_path.startswith(("api/", "static/", "docs", "openapi")):
            index = _TEMPLATES_DIR / "index.html"
            if index.exists():
                return FileResponse(str(index))
        from fastapi import HTTPException
        raise HTTPException(status_code=404)

    return app


app = create_app()
