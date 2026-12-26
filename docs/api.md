# API Documentation

Base URL: `http://localhost:8000`

All request and response bodies are JSON. The evaluation endpoints require `EVAL_MODE=true`.

---

## Evaluation endpoints

### POST /api/eval/conversations

Start a new conversation for a shipment AWB using a specific TMS tenant key.

**Request**
```json
{
  "awb": "DLVSAMPLE100000",
  "tms_api_key": "your-tenant-api-key"
}
```

**Response 200**
```json
{
  "conversation_id": "a3f1b2c4d5e6...",
  "messages": [
    {
      "text": "Hi Kavya! Our courier attempted to deliver your Kurta from Wakefit but couldn't reach you. When would you like us to try again? Please share a preferred date and time (morning/afternoon/evening)."
    }
  ]
}
```

**Response 502** — TMS unreachable or AWB not found.

---

### POST /api/eval/conversations/{conversation_id}/messages

Send a customer message and get the agent's reply.

**Path parameter:** `conversation_id` — returned by the start endpoint.

**Headers (optional):** `X-TMS-Api-Key: <your-key>` — if not supplied, falls back to `TMS_API_KEY` env var.

**Request**
```json
{
  "text": "Please come tomorrow morning"
}
```

**Response 200 — reattempt scheduled**
```json
{
  "messages": [
    {
      "text": "Great, I've rescheduled your delivery for 2026-12-26 (morning). Our courier will be there!"
    }
  ]
}
```

**Response 200 — agent asks for clarification**
```json
{
  "messages": [
    {
      "text": "What date works for you? We can deliver today through the next 3 days (not Sundays), morning, afternoon, or evening."
    }
  ]
}
```

**Response 200 — opted out (no further messages)**
```json
{
  "messages": []
}
```

**Response 500** — internal error.

---

## Dashboard endpoints

### GET /api/dashboard/metrics

Returns aggregate metrics.

**Response 200**
```json
{
  "total_conversations": 42,
  "resolved": 28,
  "rto": 5,
  "opted_out": 2,
  "escalated": 4,
  "no_reply": 3,
  "rescue_rate_pct": 66.7,
  "total_estimated_cost_usd": 0.000312,
  "avg_cost_per_rescue_usd": 0.0000111
}
```

---

### GET /api/dashboard/conversations

List all conversations, newest first.

**Query parameters:** `limit` (default 100), `offset` (default 0)

**Response 200**
```json
[
  {
    "id": "a3f1b2c4...",
    "awb": "DLVSAMPLE100000",
    "brand": "Wakefit",
    "reason_code": "CUSTOMER_NOT_REACHABLE",
    "status": "resolved",
    "escalated": false,
    "opted_out": false,
    "message_count": 4,
    "created_at": "2026-12-25T14:00:00",
    "updated_at": "2026-12-25T14:03:22"
  }
]
```

---

### GET /api/dashboard/conversations/{conversation_id}

Full detail for one conversation including messages, actions, and NDR snapshot.

**Response 200**
```json
{
  "id": "a3f1b2c4...",
  "awb": "DLVSAMPLE100000",
  "brand": "Wakefit",
  "reason_code": "CUSTOMER_NOT_REACHABLE",
  "status": "resolved",
  "escalated": false,
  "opted_out": false,
  "ndr_snapshot": {"awb": "...", "brand": "...", "reason_code": "..."},
  "estimated_cost_usd": 0.0000111,
  "messages": [
    {"role": "agent", "text": "Hi Kavya! ...", "created_at": "2026-12-25T14:00:00"},
    {"role": "customer", "text": "Come tomorrow morning", "created_at": "2026-12-25T14:01:00"},
    {"role": "agent", "text": "Great, rescheduled for tomorrow morning.", "created_at": "2026-12-25T14:01:05"}
  ],
  "actions": [
    {
      "action_type": "reattempt",
      "status": "success",
      "payload": {"date": "2026-12-26", "slot": "morning"},
      "notes": null,
      "created_at": "2026-12-25T14:01:05"
    }
  ],
  "created_at": "2026-12-25T14:00:00",
  "updated_at": "2026-12-25T14:01:05"
}
```

**Response 404** — conversation not found.

---

### POST /api/dashboard/conversations/{conversation_id}/escalate

Mark a conversation as escalated to the ops team.

**Response 200**
```json
{"ok": true}
```

---

## Health check

### GET /health

```json
{"status": "ok", "eval_mode": true}
```
