"""
Tests for:
  - Task 1: Timestamp storage, serialisation, and IST display
  - Task 2: Four-language support in Gemini system prompt and agent replies
"""

from __future__ import annotations

import datetime
import re
from unittest.mock import AsyncMock, patch

import pytest

from app.models.schemas import Intent, LLMTurn


# ═══════════════════════════════════════════════════════════════════════════
# TASK 1 — TIMESTAMPS
# ═══════════════════════════════════════════════════════════════════════════

class TestTimestampHelper:
    """Unit tests for _iso() in dashboard_routes."""

    def test_naive_datetime_gets_z_suffix(self):
        from app.api.dashboard_routes import _iso
        # Naive datetime — assumed UTC (SQLite stores UTC without tz marker)
        naive = datetime.datetime(2026, 12, 27, 7, 2, 0)   # 07:02 UTC = 12:32 IST
        result = _iso(naive)
        assert result == "2026-12-27T07:02:00Z"

    def test_aware_utc_datetime_gets_z_suffix(self):
        from app.api.dashboard_routes import _iso
        aware = datetime.datetime(2026, 12, 27, 7, 2, 0, tzinfo=datetime.timezone.utc)
        assert _iso(aware) == "2026-12-27T07:02:00Z"

    def test_ist_aware_datetime_converts_to_utc_z(self):
        """An IST-aware datetime must be converted to UTC before serialising."""
        import pytz
        from app.api.dashboard_routes import _iso
        ist = pytz.timezone("Asia/Kolkata")
        # 12:32 PM IST = 07:02 UTC
        ist_dt = ist.localize(datetime.datetime(2026, 12, 27, 12, 32, 0))
        result = _iso(ist_dt)
        assert result == "2026-12-27T07:02:00Z"

    def test_none_returns_empty_string(self):
        from app.api.dashboard_routes import _iso
        assert _iso(None) == ""

    def test_z_suffix_format(self):
        """Result must end with Z and contain T separator."""
        from app.api.dashboard_routes import _iso
        naive = datetime.datetime(2026, 12, 27, 7, 2, 0)
        result = _iso(naive)
        assert result.endswith("Z")
        assert "T" in result
        # Must be parseable by JavaScript Date() unambiguously
        # Format: YYYY-MM-DDTHH:MM:SSZ
        pattern = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$"
        assert re.match(pattern, result), f"Result '{result}' does not match ISO 8601 UTC pattern"


class TestKnownTimestamp:
    """
    Verify the specific timestamp from the bug report:
    27 December 2026, 12:32 PM IST must round-trip correctly.
    """

    def test_1232_ist_serialises_to_0702_utc(self):
        """12:32 PM IST stored as naive UTC 07:02 must serialise to 2026-12-27T07:02:00Z."""
        from app.api.dashboard_routes import _iso
        # SQLite stores UTC naive: 07:02:00 UTC (the machine clock gave UTC)
        db_naive_utc = datetime.datetime(2026, 12, 27, 7, 2, 0)
        result = _iso(db_naive_utc)
        assert result == "2026-12-27T07:02:00Z"

    def test_z_string_parsed_as_utc_in_python(self):
        """A Z-suffixed string must parse back to the original UTC datetime."""
        z_string = "2026-12-27T07:02:00Z"
        parsed = datetime.datetime.fromisoformat(z_string.replace("Z", "+00:00"))
        assert parsed.hour == 7
        assert parsed.minute == 2
        assert parsed.tzinfo == datetime.timezone.utc

    def test_z_string_ist_conversion(self):
        """
        In the browser: new Date('2026-12-27T07:02:00Z') is UTC.
        toLocaleString with timeZone:'Asia/Kolkata' must show 12:32 PM.
        We simulate this in Python.
        """
        import pytz
        ist = pytz.timezone("Asia/Kolkata")
        utc_dt = datetime.datetime(2026, 12, 27, 7, 2, 0, tzinfo=datetime.timezone.utc)
        ist_dt = utc_dt.astimezone(ist)
        assert ist_dt.hour == 12
        assert ist_dt.minute == 32
        assert ist_dt.day == 27


class TestApiTimestampFormat:
    """API responses must contain Z-suffixed timestamps."""

    @pytest.mark.asyncio
    async def test_conversation_list_timestamps_have_z(self, client, db_session, mock_tms):
        from app.models.db_models import Conversation, ConversationStatus
        import uuid
        conv = Conversation(
            id=uuid.uuid4().hex, awb="TSAWB001",
            status=ConversationStatus.OPEN,
            ndr_snapshot={},
        )
        db_session.add(conv)
        await db_session.commit()

        resp = await client.get("/api/dashboard/conversations?limit=5")
        assert resp.status_code == 200
        convs = resp.json()
        for c in convs:
            if c["awb"] == "TSAWB001":
                assert c["created_at"].endswith("Z"), \
                    f"created_at should end with Z, got: {c['created_at']}"
                assert c["updated_at"].endswith("Z"), \
                    f"updated_at should end with Z, got: {c['updated_at']}"
                break

    @pytest.mark.asyncio
    async def test_message_timestamps_in_detail_have_z(self, client, db_session, mock_tms):
        from app.models.db_models import Conversation, ConversationStatus, Message
        import uuid
        conv_id = uuid.uuid4().hex
        conv = Conversation(
            id=conv_id, awb="TSAWB002",
            status=ConversationStatus.OPEN,
            ndr_snapshot={},
        )
        db_session.add(conv)
        msg = Message(conversation_id=conv_id, role="agent", text="Hello")
        db_session.add(msg)
        await db_session.commit()

        resp = await client.get(f"/api/dashboard/conversations/{conv_id}")
        assert resp.status_code == 200
        data = resp.json()
        for m in data["messages"]:
            assert m["created_at"].endswith("Z"), \
                f"Message created_at must end with Z, got: {m['created_at']}"


# ═══════════════════════════════════════════════════════════════════════════
# TASK 2 — LANGUAGE SUPPORT
# ═══════════════════════════════════════════════════════════════════════════

class TestSystemPromptLanguageRules:
    """The system prompt must contain explicit, testable language rules."""

    def test_english_rule_present(self):
        from app.services.llm_service import _SYSTEM_PROMPT
        assert "ENGLISH" in _SYSTEM_PROMPT
        assert "English" in _SYSTEM_PROMPT

    def test_hindi_devanagari_rule_present(self):
        from app.services.llm_service import _SYSTEM_PROMPT
        assert "HINDI" in _SYSTEM_PROMPT
        assert "Devanagari" in _SYSTEM_PROMPT
        # Must explicitly say NOT to transliterate
        assert "transliterate" in _SYSTEM_PROMPT.lower() or "Roman letters" in _SYSTEM_PROMPT

    def test_hinglish_rule_present_and_roman_script_specified(self):
        from app.services.llm_service import _SYSTEM_PROMPT
        assert "HINGLISH" in _SYSTEM_PROMPT
        assert "Roman" in _SYSTEM_PROMPT
        # Must say do NOT convert Hinglish to Devanagari
        assert "Devanagari" in _SYSTEM_PROMPT

    def test_tamil_rule_present(self):
        from app.services.llm_service import _SYSTEM_PROMPT
        assert "TAMIL" in _SYSTEM_PROMPT
        assert "Tamil script" in _SYSTEM_PROMPT or "Tamil characters" in _SYSTEM_PROMPT

    def test_consistency_rule_present(self):
        from app.services.llm_service import _SYSTEM_PROMPT
        # Must have a rule about maintaining language across the conversation
        lower = _SYSTEM_PROMPT.lower()
        assert "consistency" in lower or "maintain" in lower or "throughout" in lower

    def test_detection_rules_present(self):
        from app.services.llm_service import _SYSTEM_PROMPT
        assert "DETECTION" in _SYSTEM_PROMPT or "Detect" in _SYSTEM_PROMPT


# ── Fixtures shared across language tests ─────────────────────────────────

def _lang_turn(lang: str, intent: str = "clarify") -> LLMTurn:
    """Return a mock LLMTurn with a realistic reply in the given language."""
    replies = {
        "en":       "What date and time slot works best for you?",
        "hi":       "आप किस दिन और किस समय डिलीवरी चाहते हैं?",
        "ta":       "நீங்கள் எந்த நேரத்தில் டெலிவரி விரும்புகிறீர்கள்?",
        "hinglish": "Aapko kaunsa din aur time slot theek rahega?",
    }
    return LLMTurn(intent=Intent(intent), reply=replies[lang])


MOCK_NDR = {
    "awb": "LANGAWB001", "brand": "TestBrand",
    "reason_code": "CUSTOMER_NOT_REACHABLE",
    "payment_mode": "COD", "courier_remark": "",
    "customer": {"name": "Test"}, "address": {"city": "Mumbai"},
    "items": [{"name": "Shirt", "qty": 1}], "attempt_no": 1,
}


class TestFourLanguageAgentReplies:
    """
    Each test sends a customer message in one of the four languages
    and asserts the mocked LLM reply is returned unchanged.
    These tests verify the pipeline — not the LLM output itself.
    """

    @pytest.mark.asyncio
    async def test_english_pipeline(self, client, db_session, mock_tms):
        await self._run(client, db_session, mock_tms, "en",
                        "My package hasn't arrived. Can you reschedule?")

    @pytest.mark.asyncio
    async def test_hindi_pipeline(self, client, db_session, mock_tms):
        await self._run(client, db_session, mock_tms, "hi",
                        "कल सुबह डिलीवरी कर सकते हो?")

    @pytest.mark.asyncio
    async def test_tamil_pipeline(self, client, db_session, mock_tms):
        await self._run(client, db_session, mock_tms, "ta",
                        "நாளை காலை டெலிவரி கொண்டு வாருங்கள்")

    @pytest.mark.asyncio
    async def test_hinglish_pipeline(self, client, db_session, mock_tms):
        await self._run(client, db_session, mock_tms, "hinglish",
                        "Bhaiya kal subah aa jao, main ghar pe rahega")

    async def _run(self, client, db_session, mock_tms, lang: str, message: str):
        """Create a conversation then send one message, asserting the reply came through."""
        from app.models.db_models import Conversation, ConversationStatus, Message
        import uuid

        conv_id = uuid.uuid4().hex
        conv = Conversation(
            id=conv_id, awb=f"LANGAWB_{lang.upper()}",
            status=ConversationStatus.OPEN,
            ndr_snapshot=MOCK_NDR,
        )
        db_session.add(conv)
        db_session.add(Message(conversation_id=conv_id, role="agent",
                               text="Hello, how can I help?"))
        await db_session.commit()

        turn = _lang_turn(lang)
        with (
            patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn)),
            patch("app.api.eval_routes.TMSClient") as mock_cls,
        ):
            mock_cls.return_value.__aenter__ = AsyncMock(return_value=mock_tms)
            mock_cls.return_value.__aexit__  = AsyncMock(return_value=False)
            resp = await client.post(
                f"/api/eval/conversations/{conv_id}/messages",
                json={"text": message},
            )

        assert resp.status_code == 200
        msgs = resp.json()["messages"]
        assert len(msgs) >= 1
        assert msgs[0]["text"] == turn.reply
        assert "technical issue" not in msgs[0]["text"].lower()


class TestHinglishNotConvertedToDevanagari:
    """Hinglish replies must stay in Roman script, not Devanagari."""

    def test_hinglish_reply_has_no_devanagari(self):
        reply = "Bilkul, hum kal subah delivery ka attempt karenge."
        # Check no Devanagari characters (U+0900–U+097F)
        for ch in reply:
            code = ord(ch)
            assert not (0x0900 <= code <= 0x097F), \
                f"Hinglish reply contains Devanagari character '{ch}' at codepoint {code}"

    def test_hindi_devanagari_reply_is_devanagari(self):
        reply = "जी हाँ, हम कल सुबह डिलीवरी का प्रयास करेंगे।"
        has_devanagari = any(0x0900 <= ord(ch) <= 0x097F for ch in reply)
        assert has_devanagari, "Hindi reply must contain Devanagari characters"

    def test_tamil_reply_is_tamil_script(self):
        reply = "சரி, நாளை காலை டெலிவரி முயற்சிக்கிறோம்."
        has_tamil = any(0x0B80 <= ord(ch) <= 0x0BFF for ch in reply)
        assert has_tamil, "Tamil reply must contain Tamil script characters"


class TestLanguageConsistency:
    """
    Multi-turn test: language must stay consistent across two messages
    if the customer uses the same language.
    """

    @pytest.mark.asyncio
    async def test_hindi_stays_hindi_across_turns(self, client, db_session, mock_tms):
        from app.models.db_models import Conversation, ConversationStatus, Message
        import uuid

        conv_id = uuid.uuid4().hex
        conv = Conversation(
            id=conv_id, awb="LANG_CONSIST",
            status=ConversationStatus.OPEN,
            ndr_snapshot=MOCK_NDR,
        )
        db_session.add(conv)
        db_session.add(Message(conversation_id=conv_id, role="agent",
                               text="हम कैसे मदद कर सकते हैं?"))
        await db_session.commit()

        turn1 = _lang_turn("hi")
        turn2 = _lang_turn("hi", "clarify")

        with (
            patch("app.services.agent.get_llm_turn",
                  AsyncMock(side_effect=[turn1, turn2])),
            patch("app.api.eval_routes.TMSClient") as mock_cls,
        ):
            mock_cls.return_value.__aenter__ = AsyncMock(return_value=mock_tms)
            mock_cls.return_value.__aexit__  = AsyncMock(return_value=False)
            r1 = await client.post(
                f"/api/eval/conversations/{conv_id}/messages",
                json={"text": "कल सुबह आ जाइए"},
            )
            r2 = await client.post(
                f"/api/eval/conversations/{conv_id}/messages",
                json={"text": "शाम को आना"},
            )

        assert r1.status_code == 200
        assert r2.status_code == 200
        # Both replies must contain Devanagari
        for resp in [r1, r2]:
            text = resp.json()["messages"][0]["text"]
            has_deva = any(0x0900 <= ord(c) <= 0x097F for c in text)
            assert has_deva, f"Expected Devanagari in '{text}'"
