# Requirements — Dellivery NDR Rescue Pilot

Sources: `client_brief.md`, `kickoff_transcript.md`, TMS docs at https://d2fx6o52qv8n2b.cloudfront.net/, `ndr_events.jsonl`, `sample_conversations.jsonl`

---

## 1. Business Goals

| Metric | Target |
|---|---|
| RTO rate (pilot brands) | Down from 31 % → below 24 % |
| Re-attempt success | Above 70 % |
| Median resolution time | Under 2 hours |
| Reach time | Within 30 minutes of failed attempt |
| Cost per rescued shipment | ≤ INR 10 (finance threshold) |

---

## 2. Mandatory Recovery Actions

| Action | TMS endpoint | Trigger |
|---|---|---|
| Reschedule re-attempt | `POST /v1/shipments/{awb}/reattempt` | Customer gives new date/slot |
| Correct delivery address | `POST /v1/shipments/{awb}/address` | ADDRESS_ISSUE NDR |
| Switch COD → prepaid | `POST /v1/shipments/{awb}/payment-mode` | COD_NOT_READY NDR |
| Mark RTO | `POST /v1/shipments/{awb}/rto` | Customer refuses / says never ordered |
| Opt-out (STOP) | `POST /v1/shipments/{awb}/opt-out` | Customer says STOP |

---

## 3. Conversation / Edge-Case Rules

| Scenario | Required behaviour |
|---|---|
| Customer says STOP | Call opt-out endpoint immediately; never message again |
| Abusive message | End politely, offer ops contact, no TMS write |
| Off-topic message | Steer back to delivery, one attempt |
| "I never ordered this" | Confirm once, then mark RTO; do not argue |
| No reply | Send one reminder; then escalate to ops (human handover) |
| Missing address fields | Collect house number, landmark, pincode (all required) |
| COD → prepaid | Surface TMS payment link; no discounts |
| Unclear request | Ask one clarifying question |
| Human escalation request | Flag conversation for ops; stop automated replies |

---

## 4. Language Support

- English
- Hindi (Devanagari script)
- Hinglish (Roman-script Hindi)
- Tamil

LLM must detect language from the customer message and reply in the same language.

---

## 5. Re-attempt Constraints (Business Rules — enforced deterministically)

- Date range: today (IST) through today + 3 days inclusive
- Sunday is never a valid re-attempt date
- Valid slots: `morning`, `afternoon`, `evening`
- No double-booking: every write call must carry an `Idempotency-Key` header

---

## 6. Legal / Compliance

- Customer phone numbers and addresses must NOT appear in any LLM prompt or log
- No promises of refunds, discounts, or free delivery
- Opt-out is permanent; enforced before every outbound message check
- Supplied customer data not authorised for public distribution (keep out of git)

---

## 7. TMS API Contract (from live docs)

```
Base URL : https://d2fx6o52qv8n2b.cloudfront.net
Auth     : Authorization: Bearer <key>
Rate     : 30 req / min / key  →  HTTP 429 + Retry-After header

GET  /v1/ndr?status=open|closed&page=1&per_page=50   paginated NDR feed; ?awb= for single
GET  /v1/shipments/{awb}                              shipment detail, status, timeline
POST /v1/shipments/{awb}/reattempt   {"date":"YYYY-MM-DD","slot":"morning|afternoon|evening","note":""}
POST /v1/shipments/{awb}/address     {"line1":"","landmark":"","city":"","pincode":""}
POST /v1/shipments/{awb}/payment-mode {"mode":"prepaid"}
POST /v1/shipments/{awb}/rto         {"reason":""}
POST /v1/shipments/{awb}/opt-out     {}
GET  /v1/pincodes/{pincode}          serviceability check
POST /v1/webhooks                    {"url":""}  — subscribe to ndr.created
POST /v1/sandbox/ndr                 {"reason_code","language","customer_name"}
POST /v1/sandbox/tenants             {"name":""}  →  returns api_key
```

Write calls accept `Idempotency-Key` request header for deduplication.

---

## 8. Evaluation API (Mandatory — exact paths and shapes)

### POST /api/eval/conversations
```json
// Request
{"awb": "SHIPMENT_AWB", "tms_api_key": "TENANT_KEY"}

// Response
{"conversation_id": "uuid", "messages": [{"text": "opening message"}]}
```
Behaviour: fetch NDR from real TMS with the supplied key; create a new conversation; return opening message.

### POST /api/eval/conversations/{id}/messages
```json
// Request
{"text": "customer message"}

// Response
{"messages": [{"text": "agent reply"}]}
```
Behaviour: load conversation + shipment context; process turn; execute and verify any TMS action before returning; support multi-turn.

### Environment flag
`EVAL_MODE=true` enables the evaluation endpoints. Must be explicitly set.
The TMS API key supplied in each request is used only for that conversation; it must never be logged.

---

## 9. Operations Dashboard (Mandatory)

- List all conversations with current status
- Full message history per shipment
- Recovery action taken + TMS-verified outcome
- Shipment event timeline
- Human-handover flag; button to mark handover
- Metrics: total NDRs processed, resolved, RTO, rescue rate, estimated LLM cost per rescue

---

## 10. Stack

| Component | Technology |
|---|---|
| Backend API | FastAPI |
| HTTP client | HTTPX (async) |
| LLM | Google Gemini (`gemini-1.5-flash`) via `google-generativeai` |
| Structured output | Pydantic |
| State / history | SQLite via SQLAlchemy |
| Config | python-dotenv |
| Dashboard | Streamlit |
| Tests | Pytest + pytest-asyncio |

---

## 11. Optional Features (after mandatory work)

- Webhook receiver for `ndr.created` events (supplement to polling)
- CSV export of conversation logs
- Real-time cost breakdown per rescue on dashboard

---

## 12. Known Gaps / Assumptions

| Item | Assumption |
|---|---|
| LLM provider not specified in brief | Using Gemini; key via `GEMINI_API_KEY` |
| Payment link field not shown in TMS docs | Read shipment after prepaid write to surface any link in response |
| Webhook signature not documented | Receiver implemented without signature verification |
| Cost per rescue | Estimated from Gemini token counts; exact rupee cost needs finance input |
| `preferred_language: null` in many NDR events | Default to English; override if customer writes in another language |
