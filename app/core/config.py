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
            return "postgresql+asyncpg://" + url[len("postgres://"):]
        if url.startswith("postgresql://"):
            return "postgresql+asyncpg://" + url[len("postgresql://"):]
        if url.startswith("postgresql+psycopg2://"):
            return "postgresql+asyncpg://" + url[len("postgresql+psycopg2://"):]
        if url.startswith("postgresql+psycopg://"):
            return "postgresql+asyncpg://" + url[len("postgresql+psycopg://"):]
        if url.startswith("sqlite://") and not url.startswith("sqlite+"):
            return "sqlite+aiosqlite://" + url[len("sqlite://"):]
        return url

    def validate_required_for_runtime(self) -> None:
        """
        Call this at application startup (not at import time, so tests can run
        without real keys). Exits with a clear message if a required key is
        missing. Never prints or logs the key values themselves.
        """
        missing = []
        if not self.tms_api_key:
            missing.append("TMS_API_KEY")
        if not self.gemini_api_key:
            missing.append("GEMINI_API_KEY")
        if missing:
            print(
                f"\n[ERROR] Required environment variable(s) not set: {', '.join(missing)}\n"
                f"  Open the .env file in the project root and fill in the missing values.\n"
                f"  See .env.example for the correct variable names.\n",
                file=sys.stderr,
            )
            sys.exit(1)


settings = Settings()
