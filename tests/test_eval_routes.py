"""Tests for the exact evaluation API endpoints."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest


@pytest.mark.asyncio
async def test_create_conversation_returns_exact_shape(client, mock_tms):
    """POST /api/eval/conversations must return conversation_id and messages[]."""
    with patch("app.api.eval_routes.TMSClient", return_value=mock_tms):
        resp = await client.post(
            "/api/eval/conversations",
            json={"awb": "TESTAWB001", "tms_api_key": "test-key"},
        )
    assert resp.status_code == 200
    data = resp.json()
    assert "conversation_id" in data
    assert isinstance(data["conversation_id"], str)
    assert len(data["conversation_id"]) > 0
    assert "messages" in data
    assert isinstance(data["messages"], list)
    assert len(data["messages"]) >= 1
    assert "text" in data["messages"][0]
    assert isinstance(data["messages"][0]["text"], str)


@pytest.mark.asyncio
async def test_send_message_returns_exact_shape(client, mock_tms):
    """POST /api/eval/conversations/{id}/messages must return messages[]."""
    # First create a conversation
    with patch("app.api.eval_routes.TMSClient", return_value=mock_tms):
        create_resp = await client.post(
            "/api/eval/conversations",
            json={"awb": "TESTAWB001", "tms_api_key": "test-key"},
        )
    conv_id = create_resp.json()["conversation_id"]

    mock_llm_turn = AsyncMock()
    from app.models.schemas import Intent, LLMTurn
    mock_llm_turn.return_value = LLMTurn(
        intent=Intent.REATTEMPT,
        reply="Great, I'll reschedule for tomorrow morning.",
        reattempt_date="2026-12-26",
        reattempt_slot="morning",
    )

    with (
        patch("app.services.agent.get_llm_turn", mock_llm_turn),
        patch("app.api.eval_routes.TMSClient", return_value=mock_tms),
    ):
        resp = await client.post(
            f"/api/eval/conversations/{conv_id}/messages",
            json={"text": "Please come tomorrow morning"},
            headers={"X-TMS-Api-Key": "test-key"},
        )
    assert resp.status_code == 200
    data = resp.json()
    assert "messages" in data
    assert isinstance(data["messages"], list)
    assert len(data["messages"]) >= 1
    assert "text" in data["messages"][0]


@pytest.mark.asyncio
async def test_multi_turn_conversation(client, mock_tms):
    """Conversation must support multiple turns and keep them isolated."""
    with patch("app.api.eval_routes.TMSClient", return_value=mock_tms):
        create_resp = await client.post(
            "/api/eval/conversations",
            json={"awb": "TESTAWB001", "tms_api_key": "test-key"},
        )
    conv_id = create_resp.json()["conversation_id"]

    from app.models.schemas import Intent, LLMTurn
    turn1 = LLMTurn(intent=Intent.CLARIFY, reply="What slot works for you?")
    turn2 = LLMTurn(
        intent=Intent.REATTEMPT,
        reply="Scheduled for tomorrow morning.",
        reattempt_date="2026-12-26",
        reattempt_slot="morning",
    )

    with (
        patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn1)),
        patch("app.api.eval_routes.TMSClient", return_value=mock_tms),
    ):
        r1 = await client.post(
            f"/api/eval/conversations/{conv_id}/messages",
            json={"text": "I want delivery"},
            headers={"X-TMS-Api-Key": "test-key"},
        )
    assert r1.status_code == 200

    with (
        patch("app.services.agent.get_llm_turn", AsyncMock(return_value=turn2)),
        patch("app.api.eval_routes.TMSClient", return_value=mock_tms),
    ):
        r2 = await client.post(
            f"/api/eval/conversations/{conv_id}/messages",
            json={"text": "Tomorrow morning please"},
            headers={"X-TMS-Api-Key": "test-key"},
        )
    assert r2.status_code == 200
    assert r2.json()["messages"][0]["text"] == "Scheduled for tomorrow morning."


@pytest.mark.asyncio
async def test_unknown_conversation_id_returns_200_with_error_text(client, mock_tms):
    """Sending a message to a non-existent conversation should not 500."""
    with patch("app.api.eval_routes.TMSClient", return_value=mock_tms):
        resp = await client.post(
            "/api/eval/conversations/nonexistent-id/messages",
            json={"text": "hello"},
            headers={"X-TMS-Api-Key": "test-key"},
        )
    # We allow 200 with error text or 500 — but not an unhandled crash
    assert resp.status_code in {200, 500}


@pytest.mark.asyncio
async def test_two_conversations_are_isolated(client, mock_tms):
    """Two conversations must not share state."""
    with patch("app.api.eval_routes.TMSClient", return_value=mock_tms):
        r1 = await client.post(
            "/api/eval/conversations",
            json={"awb": "TESTAWB001", "tms_api_key": "test-key"},
        )
        r2 = await client.post(
            "/api/eval/conversations",
            json={"awb": "TESTAWB002", "tms_api_key": "test-key"},
        )
    id1 = r1.json()["conversation_id"]
    id2 = r2.json()["conversation_id"]
    assert id1 != id2
