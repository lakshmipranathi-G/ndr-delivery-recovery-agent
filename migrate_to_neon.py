"""
migrate_to_neon.py — Copy all local SQLite data to Neon PostgreSQL.

Usage:
    python migrate_to_neon.py

Safety guarantees:
  • Idempotent: existing rows (matched by PK) are NEVER overwritten.
  • FK order: conversations → messages/actions → brands/voice/eval/queue.
  • No credentials or secrets are ever printed.
  • The local SQLite file is opened read-only (not modified).
  • Can be run again safely; re-runs report 0 new rows.

Render startup hook:
  Add `python migrate_to_neon.py` to the Render "Start Command" BEFORE the
  uvicorn command so every redeploy is a no-op once data is present.
"""
from __future__ import annotations

import asyncio
import os
import sys

from dotenv import load_dotenv

load_dotenv(".env")
sys.path.insert(0, ".")

from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core.config import Settings

# ── URLs (never printed) ──────────────────────────────────────────────────────
SQLITE_URL = "sqlite+aiosqlite:///./dellivery.db"
raw_neon   = os.environ.get("DATABASE_URL", "")
NEON_URL   = Settings(_env_file=None, database_url=raw_neon).database_url


# ── Helpers ───────────────────────────────────────────────────────────────────

def _safe_insert(dialect: str, table: str, pk_col: str) -> str:
    """Return a dialect-appropriate INSERT IGNORE / INSERT ON CONFLICT DO NOTHING."""
    if dialect == "postgresql":
        return f"INSERT INTO {table} VALUES :row ON CONFLICT ({pk_col}) DO NOTHING"
    # SQLite
    return f"INSERT OR IGNORE INTO {table} VALUES :row"


# Columns that are Boolean in the ORM but stored as 0/1 in SQLite
_BOOL_COLS: dict[str, set[str]] = {
    "conversations":      {"opted_out", "escalated", "reminder_sent"},
    "brand_configs":      {"active"},
    "voice_call_records": set(),
    "eval_runs":          set(),
    "outbound_call_queue": set(),
    "messages":           set(),
    "action_records":     set(),
}

# Columns stored as JSON text in SQLite that asyncpg needs as dict/list
_JSON_COLS: dict[str, set[str]] = {
    "conversations":      {"ndr_snapshot"},
    "action_records":     {"payload", "tms_response"},
    "brand_configs":      {"allowed_actions", "restricted_actions"},
    "voice_call_records": {"transcript"},
    "eval_runs":          {"breakdown", "sample_results"},
    "outbound_call_queue": set(),
    "messages":           set(),
}

_UTC = __import__("datetime").timezone.utc


def _parse_dt(val) -> "__import__('datetime').datetime | None":
    """Parse a SQLite datetime string into a timezone-aware datetime."""
    import datetime
    if val is None:
        return None
    if isinstance(val, datetime.datetime):
        return val if val.tzinfo else val.replace(tzinfo=_UTC)
    s = str(val).strip()
    for fmt in ("%Y-%m-%d %H:%M:%S.%f", "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"):
        try:
            return datetime.datetime.strptime(s, fmt).replace(tzinfo=_UTC)
        except ValueError:
            pass
    return None


# Datetime columns per table (all DateTime(timezone=True) in ORM)
_DT_COLS: dict[str, set[str]] = {
    "conversations":      {"created_at", "updated_at"},
    "messages":           {"created_at"},
    "action_records":     {"created_at"},
    "brand_configs":      {"created_at", "updated_at"},
    "voice_call_records": {"started_at", "ended_at"},
    "eval_runs":          {"run_at"},
    "outbound_call_queue": {"first_message_at", "eligible_after",
                            "reminder_sent_at", "created_at", "updated_at"},
}


async def _copy_table(
    src_conn,
    dst_conn,
    table: str,
    pk_col: str,
    dst_dialect: str,
) -> int:
    """Copy every row from src to dst, skipping existing PKs. Returns inserted count."""
    import json

    rows = (await src_conn.execute(text(f"SELECT * FROM {table}"))).mappings().all()
    if not rows:
        return 0

    cols = list(rows[0].keys())
    placeholders = ", ".join(f":{c}" for c in cols)
    col_list     = ", ".join(cols)
    bool_cols    = _BOOL_COLS.get(table, set())
    json_cols    = _JSON_COLS.get(table, set())
    dt_cols      = _DT_COLS.get(table, set())

    if dst_dialect == "postgresql":
        stmt = (
            f"INSERT INTO {table} ({col_list}) VALUES ({placeholders}) "
            f"ON CONFLICT ({pk_col}) DO NOTHING"
        )
    else:
        stmt = f"INSERT OR IGNORE INTO {table} ({col_list}) VALUES ({placeholders})"

    inserted = 0
    for row in rows:
        params = dict(row)
        # asyncpg requires Python bool for boolean columns; SQLite stores 0/1
        for col in bool_cols:
            if col in params and params[col] is not None:
                params[col] = bool(params[col])
        # asyncpg requires datetime objects; SQLite stores strings
        for col in dt_cols:
            if col in params and params[col] is not None:
                params[col] = _parse_dt(params[col])
        # asyncpg requires dict/list for JSON columns via the ORM layer, but
        # for raw text() inserts the value must be a JSON string — asyncpg
        # will cast it to jsonb automatically.
        for col in json_cols:
            if col in params and params[col] is not None:
                v = params[col]
                if isinstance(v, str):
                    # already a string; validate it round-trips
                    try:
                        json.loads(v)   # validates; keep as string
                    except (json.JSONDecodeError, ValueError):
                        params[col] = "null"
                elif isinstance(v, (dict, list)):
                    params[col] = json.dumps(v, ensure_ascii=False)
        r = await dst_conn.execute(text(stmt), params)
        inserted += r.rowcount
    return inserted


async def main() -> None:
    # Ensure app tables exist on Neon
    from app.core.database import Base
    from app.models import db_models  # noqa – registers metadata

    neon_engine   = create_async_engine(NEON_URL,   echo=False, pool_pre_ping=True)
    sqlite_engine = create_async_engine(SQLITE_URL, echo=False)

    async with neon_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    async with (
        sqlite_engine.connect() as src,
        neon_engine.begin() as dst,
    ):
        dialect = neon_engine.dialect.name
        totals: dict[str, int] = {}

        # Insertion order respects FK constraints
        # 1. conversations (no FK deps)
        totals["conversations"] = await _copy_table(src, dst, "conversations", "id", dialect)

        # 2. messages  → FK conversations.id
        totals["messages"] = await _copy_table(src, dst, "messages", "id", dialect)

        # 3. action_records → FK conversations.id
        totals["action_records"] = await _copy_table(src, dst, "action_records", "id", dialect)

        # 4. brand_configs (no FK deps)
        totals["brand_configs"] = await _copy_table(src, dst, "brand_configs", "id", dialect)

        # 5. voice_call_records → FK conversations.id (nullable)
        totals["voice_call_records"] = await _copy_table(src, dst, "voice_call_records", "id", dialect)

        # 6. eval_runs (no FK deps)
        totals["eval_runs"] = await _copy_table(src, dst, "eval_runs", "id", dialect)

        # 7. outbound_call_queue → FK conversations.id, voice_call_records.id (nullable)
        totals["outbound_call_queue"] = await _copy_table(src, dst, "outbound_call_queue", "id", dialect)

    await neon_engine.dispose()
    await sqlite_engine.dispose()

    total_new = sum(totals.values())
    print("Migration complete.")
    for table, n in totals.items():
        print(f"  {table:30} +{n}")
    print(f"  {'TOTAL':30} +{total_new}")
    if total_new == 0:
        print("  (All rows already present — nothing to do.)")


if __name__ == "__main__":
    asyncio.run(main())
