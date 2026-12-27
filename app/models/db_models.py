"""SQLAlchemy ORM models for conversations, messages, action history,
brand configuration, voice call records, and evaluation results."""

from __future__ import annotations

import enum
from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


class ConversationStatus(str, enum.Enum):
    OPEN = "open"
    RESOLVED = "resolved"
    RTO = "rto"
    OPT_OUT = "opt_out"
    ESCALATED = "escalated"
    NO_REPLY = "no_reply"


class ActionStatus(str, enum.Enum):
    PENDING = "pending"
    SUCCESS = "success"
    FAILED = "failed"
    UNCERTAIN = "uncertain"  # write succeeded but response lost


class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[str] = mapped_column(String(64), primary_key=True)
    awb: Mapped[str] = mapped_column(String(64), index=True, nullable=False)
    ndr_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    brand: Mapped[str | None] = mapped_column(String(128), nullable=True)
    reason_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    status: Mapped[ConversationStatus] = mapped_column(
        Enum(ConversationStatus), default=ConversationStatus.OPEN, nullable=False
    )
    opted_out: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    escalated: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    reminder_sent: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    ndr_snapshot: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    estimated_cost_usd: Mapped[float] = mapped_column(default=0.0, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    messages: Mapped[list[Message]] = relationship(
        "Message", back_populates="conversation", order_by="Message.created_at"
    )
    actions: Mapped[list[ActionRecord]] = relationship(
        "ActionRecord", back_populates="conversation", order_by="ActionRecord.created_at"
    )


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("conversations.id"), nullable=False, index=True
    )
    role: Mapped[str] = mapped_column(String(16), nullable=False)  # "agent" | "customer"
    text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    conversation: Mapped[Conversation] = relationship("Conversation", back_populates="messages")


class ActionRecord(Base):
    __tablename__ = "action_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("conversations.id"), nullable=False, index=True
    )
    action_type: Mapped[str] = mapped_column(String(64), nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    payload: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    tms_response: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    status: Mapped[ActionStatus] = mapped_column(
        Enum(ActionStatus), default=ActionStatus.PENDING, nullable=False
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    conversation: Mapped[Conversation] = relationship("Conversation", back_populates="actions")


# ── Brand Configuration ───────────────────────────────────────────────────────

class BrandConfig(Base):
    """Per-brand AI configuration. Controls tone, language, allowed actions."""
    __tablename__ = "brand_configs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    brand_name: Mapped[str] = mapped_column(String(128), unique=True, nullable=False, index=True)
    agent_name: Mapped[str] = mapped_column(String(128), default="Delivery Assistant")
    # tone: friendly | professional | empathetic | formal
    tone: Mapped[str] = mapped_column(String(32), default="empathetic")
    # comma-separated: en,hi,ta,hinglish
    allowed_languages: Mapped[str] = mapped_column(String(64), default="en,hi,hinglish,ta")
    # JSON list of allowed action strings, e.g. ["reattempt","address_update","prepaid","rto","opt_out"]
    allowed_actions: Mapped[list | None] = mapped_column(JSON, nullable=True)
    # JSON list of restricted action strings
    restricted_actions: Mapped[list | None] = mapped_column(JSON, nullable=True)
    greeting: Mapped[str | None] = mapped_column(Text, nullable=True)
    recovery_instructions: Mapped[str | None] = mapped_column(Text, nullable=True)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )


# ── Voice Call Records (browser-based voice sessions) ────────────────────────

class VoiceCallStatus(str, enum.Enum):
    IN_PROGRESS = "in_progress"
    COMPLETED   = "completed"
    FAILED      = "failed"
    ABANDONED   = "abandoned"


class VoiceCallRecord(Base):
    """Records browser-based AI voice conversation sessions."""
    __tablename__ = "voice_call_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str | None] = mapped_column(
        String(64), ForeignKey("conversations.id"), nullable=True, index=True
    )
    awb: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    # browser | telephony
    call_type: Mapped[str] = mapped_column(String(32), default="browser")
    status: Mapped[VoiceCallStatus] = mapped_column(
        Enum(VoiceCallStatus), default=VoiceCallStatus.IN_PROGRESS
    )
    language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    duration_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # JSON list of {role, text, ts} transcript entries
    transcript: Mapped[list | None] = mapped_column(JSON, nullable=True)
    outcome: Mapped[str | None] = mapped_column(String(64), nullable=True)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# ── Evaluation Results ────────────────────────────────────────────────────────

class EvalRun(Base):
    """One evaluation run against the 300-sample dataset."""
    __tablename__ = "eval_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    total_samples: Mapped[int] = mapped_column(Integer, default=0)
    correct: Mapped[int] = mapped_column(Integer, default=0)
    incorrect: Mapped[int] = mapped_column(Integer, default=0)
    skipped: Mapped[int] = mapped_column(Integer, default=0)
    accuracy_pct: Mapped[float] = mapped_column(Float, default=0.0)
    # JSON: breakdown per action category and per language
    breakdown: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    # JSON: list of per-sample results
    sample_results: Mapped[list | None] = mapped_column(JSON, nullable=True)


# ── Outbound Call Queue ───────────────────────────────────────────────────────

class OutboundCallStatus(str, enum.Enum):
    PENDING   = "pending"    # eligible, not yet called
    SIMULATED = "simulated"  # simulation completed
    SKIPPED   = "skipped"    # opted-out / already resolved before call
    FAILED    = "failed"     # simulation error


class OutboundCallQueue(Base):
    """
    Tracks customers who have not replied after the opening message + reminder
    and are therefore eligible for a simulated outbound AI voice call.

    One row per conversation. Duplicate prevention: unique on conversation_id.

    Timer logic:
    - first_message_at  : UTC time the first agent message was sent (the recovery message).
    - eligible_after    : first_message_at + 12 hours — when the outbound call becomes eligible.
    - reminder_sent_at  : UTC time the 6-hour reminder was sent (None = not sent yet).
    """
    __tablename__ = "outbound_call_queue"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(
        String(64), ForeignKey("conversations.id"), unique=True, nullable=False, index=True
    )
    awb: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    language: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # Status of the outbound call attempt
    status: Mapped[OutboundCallStatus] = mapped_column(
        Enum(OutboundCallStatus), default=OutboundCallStatus.PENDING, nullable=False
    )
    # Link to the VoiceCallRecord once a simulation is run
    voice_call_id: Mapped[int | None] = mapped_column(
        Integer, ForeignKey("voice_call_records.id"), nullable=True
    )
    # Outcome after simulation: reattempt | rto | address_update | prepaid | no_outcome
    outcome: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # Number of simulation attempts (capped at 2 to prevent spam)
    attempt_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 12-hour timer fields — all stored as UTC
    first_message_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    eligible_after:   Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

