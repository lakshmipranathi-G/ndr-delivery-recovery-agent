"""Central configuration — loaded once from environment / .env file."""

from __future__ import annotations

import sys

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # TMS sandbox
    tms_api_key: str = ""
    tms_base_url: str = "https://d2fx6o52qv8n2b.cloudfront.net"

    # LLM
    gemini_api_key: str = ""
    gemini_model: str = "gemini-3.5-flash-lite"

    # App
    eval_mode: bool = True
    database_url: str = "sqlite+aiosqlite:///./dellivery.db"
    log_level: str = "INFO"
    host: str = "0.0.0.0"
    port: int = 8000

    # Cost conversion — configurable without code changes
    usd_to_inr: float = 84.0        # update when exchange rate changes

    @field_validator("database_url", mode="before")
    @classmethod
    def _normalize_database_url(cls, v: str) -> str:
        """
        Accept common DATABASE_URL spellings and force an ASYNC driver scheme
        so `create_async_engine` always works:

          sqlite:///…                 → sqlite+aiosqlite:///…      (local default)
          postgres://…                 → postgresql+asyncpg://…
          postgresql://…               → postgresql+asyncpg://…
          postgresql+psycopg2://…       → postgresql+asyncpg://…

        Credentials are never logged or rewritten — only the scheme.
        """
        url = (v or "").strip()
        if not url:
            return "sqlite+aiosqlite:///./dellivery.db"

        if url.startswith("postgres://"):
            url = "postgresql+asyncpg://" + url[len("postgres://"):]
        elif url.startswith("postgresql://"):
            url = "postgresql+asyncpg://" + url[len("postgresql://"):]
        elif url.startswith("postgresql+psycopg2://"):
            url = "postgresql+asyncpg://" + url[len("postgresql+psycopg2://"):]
        elif url.startswith("postgresql+psycopg://"):
            url = "postgresql+asyncpg://" + url[len("postgresql+psycopg://"):]
        elif url.startswith("sqlite://") and not url.startswith("sqlite+"):
            url = "sqlite+aiosqlite://" + url[len("sqlite://"):]

        # Strip / translate libpq-only query parameters that asyncpg rejects.
        # Neon and Render append these; asyncpg uses its own parameter names.
        #   sslmode=require  → ssl=require   (asyncpg's native TLS kwarg)
        #   channel_binding, gssencmode, sslrootcert, sslcrl, sslpassword,
        #   passfile, service → remove entirely
        if url.startswith("postgresql+asyncpg://") and "?" in url:
            base, _, query = url.partition("?")
            new_params: list[str] = []
            for kv in query.split("&"):
                k, _, v = kv.partition("=")
                k_lo = k.lower()
                if k_lo == "sslmode":
                    # sslmode=require → ssl=require; others just drop
                    if v.lower() in ("require", "verify-ca", "verify-full"):
                        new_params.append(f"ssl={v}")
                elif k_lo in {
                    "channel_binding", "gssencmode", "sslrootcert", "sslcrl",
                    "sslpassword", "passfile", "service", "servicefile",
                }:
                    pass  # discard
                else:
                    new_params.append(kv)
            url = base + ("?" + "&".join(new_params) if new_params else "")
        return url

    def validate_required_for_runtime(self) -> None:
        """
        Called at startup. Missing keys are logged as warnings so Render can
        still start the process; individual API endpoints guard themselves
        (Shipment Management returns 503 when tms_api_key is empty; the LLM
        service falls back gracefully when gemini_api_key is empty).

        A hard exit is avoided on PaaS hosts where env vars are injected
        after the first deploy and a restart is used to pick them up.
        """
        import logging
        _log = logging.getLogger(__name__)
        missing = []
        if not self.tms_api_key:
            missing.append("TMS_API_KEY")
        if not self.gemini_api_key:
            missing.append("GEMINI_API_KEY")
        if missing:
            _log.warning(
                "[STARTUP] Required environment variable(s) not set: %s. "
                "API endpoints that need these keys will return 503 until "
                "they are configured in the deployment environment.",
                ", ".join(missing),
            )


settings = Settings()
