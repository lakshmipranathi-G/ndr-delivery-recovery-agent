# Architecture — Dellivery NDR Recovery Agent

This document describes what is genuinely implemented in this repository. File names, endpoints, tables and commands are taken directly from the source tree.

## 1. Overall system architecture

```
                       ┌──────────────────────────────────────────┐
                       │              Browsers                     │
                       │  Operator SPA (app/templates/index.html) │
                       │  Customer Portal (customer.html)         │
                       │  Streamlit dashboard.py (optional, HTTP) │
                       └───────────────┬──────────────────────────┘
                                       │ HTTP (same origin / localhost:8000)
                                       ▼
        ┌──────────────────────── FastAPI app (app/main.py) ────────────────────────┐
        │  Routers:                                                                 │
        │   app/api/eval_routes.py       → /api/eval/*            (EVAL_MODE gated) │
        │   app/api/dashboard_routes.py → /api/dashboard/*                        │
        │   app/api/brand_routes.py     → /api/brands, /api/voice/*,               │
        │                                 /api/eval/run-harness, /api/outbound/*    │
        │  Static: /static (SPA assets) · GET / · GET /customer · /health           │
        └───────┬───────────────────────────────┬──────────────────────────────────┘
                │ service layer                  │
                ▼                                ▼
   app/services/agent.py            app/services/outbound_voice.py
   app/services/rules.py            (12-hour eligibility, reminders,
   app/services/llm_service.py       queue refresh, simulated calls)
   app/services/tms_client.py
                │                                │
        ┌───────┴────────┐              ┌───────┴────────┐
        ▼                ▼              ▼                ▼
  SQLite (dellivery.db,   Google        TMS sandbox      Gemini
  aiosqlite, SQLAlchemy)  Gemini        REST API         (structured
                          JSON turns                      JSON turns)
```

Startup (`create_app` lifespan) runs `settings.validate_required_for_runtime()` — the process exits with a clear message if `TMS_API_KEY` / `GEMINI_API_KEY` are missing — then `init_db()` creates any missing tables. Secrets live only in the server environment; no key is ever embedded in templates or static JS.

## 2. Frontend, backend and API structure

### Frontend

- `app/templates/index.html` — one-page operator shell. `app/static/js/app.js` is a hash router (`App.navigate`) mapping routes to page modules in `app/static/js/pages/` (dashboard, queue, conversations, shipments, history, analytics, outbound, brands, voice_history, eval, settings, integrations). `app/static/js/api.js` centralises browser fetches (status-checked, detail-surfacing); `components/sidebar.js` implements the collapsible white sidebar with `localStorage` persistence; `components/chat.js` renders the shared chat panel reused by the queue page and the shipment drawer.
- `app/templates/customer.html` — self-contained customer portal (lookup form, shipment card, chat/voice/history tabs, i18n for en/hi/ta). Talks only to `/api/dashboard/*` endpoints.
- `dashboard.py` — optional Streamlit operations view that reads the backend over HTTP (`API_BASE = http://localhost:8000`).

### Backend API surface

| Area | Endpoints |
|---|---|
| Health | `GET /health`, `GET /api/dashboard/health-detail` |
| Metrics & analytics | `GET /api/dashboard/metrics`, `GET /api/dashboard/analytics` (totals, language/reason/status breakdown, daily trend, outbound counts, ₹ cost block) |
| Conversations | `GET /api/dashboard/conversations`, `GET .../{id}`, `POST .../{id}/escalate`, `POST .../start` (server-key proxy), `POST .../{id}/messages` (server-key proxy used by the portal) |
| Shipments | `GET /api/dashboard/shipments`, `GET .../{awb}` (TMS-backed, PII-scrubbed, conversation-enriched) |
| Brands | `GET/POST /api/brands`, `GET/PUT /api/brands/{name}`, `GET .../prompt-preview` |
| Voice sessions | `POST /api/voice/sessions`, `PATCH /api/voice/sessions/{id}`, `GET /api/voice/sessions` |
| Outbound (simulated) | `GET /api/outbound/queue`, `POST /api/outbound/queue/refresh`, `POST /api/outbound/calls/{queue_item_id}/simulate`, `GET /api/outbound/calls`, `POST /api/outbound/reminders/send`, `GET /api/outbound/queue/status/{conversation_id}` |
| Evaluation | `POST /api/eval/conversations`, `POST /api/eval/conversations/{id}/messages` (both require `EVAL_MODE=true`); `POST /api/eval/run-harness`, `GET /api/eval/results`, `GET /api/eval/results/latest` |

## 3. Database models and relationships

All tables are defined in `app/models/db_models.py`. The engine (`app/core/database.py`) runs on async SQLite locally (`sqlite+aiosqlite:///./dellivery.db`) and on async PostgreSQL in deployment (`postgresql+asyncpg://…` via `DATABASE_URL`; scheme-normalized in `app/core/config.py`) — the same portable models, relationships and queries serve both dialects.

| Table | Key columns | Relationships |
|---|---|---|
| `conversations` | `id` (PK), `awb`, `ndr_id`, `brand`, `reason_code`, `language`, `status` (OPEN/RESOLVED/RTO/OPT_OUT/ESCALATED/NO_REPLY), `opted_out`, `escalated`, `ndr_snapshot` (JSON, phone-scrubbed), `estimated_cost_usd`, timestamps | 1—N `messages`, 1—N `action_records`; referenced by `outbound_call_queue` |
| `messages` | `id`, `conversation_id` (FK), `role` (`agent`/`customer`), `text`, `created_at` | N—1 conversation |
| `action_records` | `id`, `conversation_id` (FK), `action_type` (reattempt/address_update/prepaid/rto/opt_out), `idempotency_key`, `payload` (JSON), `tms_response` (JSON), `status` (PENDING/SUCCESS/FAILED/UNCERTAIN), `notes` | N—1 conversation |
| `brand_configs` | `brand_name` (unique), `agent_name`, `tone`, `allowed_languages`, `allowed_actions`/`restricted_actions` (JSON lists; normalized on read/write), `greeting`, `recovery_instructions`, `active` | standalone |
| `voice_call_records` | `id`, `conversation_id` (nullable FK), `awb`, `call_type` (`simulated`), `status`, `language`, `duration_seconds`, `transcript` (JSON), `outcome` | referenced by `outbound_call_queue.voice_call_id` |
| `eval_runs` | `id`, `run_at`, `total_samples`, `correct`, `incorrect`, `skipped`, `accuracy_pct`, `breakdown` (JSON), `sample_results` (JSON) | standalone history |
| `outbound_call_queue` | `id`, `conversation_id` (unique FK), `awb`, `language`, `status` (PENDING/SIMULATED/SKIPPED/FAILED), `voice_call_id` (FK), `outcome`, `attempt_count`, `notes`, `first_message_at`, `eligible_after`, `reminder_sent_at` | 1—1 conversation; N—0/1 voice call record |

The unique `conversation_id` on the queue table is the structural duplicate-prevention for eligibility entries; `attempt_count` caps re-simulation.

## 4. Shipment tracking and TMS integration

`app/services/tms_client.py` wraps the sandbox REST API:

- **Rate limiting:** token bucket, 30 requests / 60 s.
- **Reads:** up to 5 attempts with exponential backoff on 5xx/429/timeouts (`GET /v1/ndr`, `GET /v1/shipments/{awb}`, `GET /v1/pincodes/{pincode}`).
- **Writes:** idempotency-keyed `_post_safe` (`POST /v1/shipments/{awb}/reattempt|address|payment-mode|rto|opt-out`). On timeout/5xx it reconciles with a read before retrying; an inconclusive reconciliation raises `TMSUncertainError`, which the agent converts to human escalation instead of a false success claim.
- **Scheduling rules:** `valid_reattempt_dates()` returns today +3 days in IST excluding Sundays.

Dashboard shipment endpoints (`app/api/dashboard_routes.py`) fetch NDR pages / per-AWB NDR + shipment payloads server-side with the environment key, scrub phone numbers, cross-reference conversations by AWB, and return `ShipmentSummary` / `ShipmentDetail` models — the same sources power Shipment Management and the Customer Portal lookup, so both views can never disagree.

## 5. AI conversation workflow

Per customer turn (`app/services/agent.py → process_turn`):

1. Acquire the per-conversation `asyncio.Lock` (prevents duplicate TMS writes from double-clicks).
2. Persist the customer message; call `outbound_voice.cancel_if_replied()` so any pending outbound queue entry is skipped.
3. Deterministic guards (`app/services/rules.py`): exact-match STOP/UNSUBSCRIBE → permanent opt-out; abuse keywords → escalation.
4. `llm_service.get_llm_turn()` calls Gemini in JSON mode (temperature 0.2, 3× retry on 5xx, safe fallback turn on client errors), optionally injecting the brand prompt fragment built by `brand_routes.build_brand_prompt_fragment`. Phone numbers are stripped from prompt context.
5. `sanitise_reply()` strips unsolicited COD/payment content unless the customer asked about payment or the intent is `prepaid`.
6. `validate_turn()` blocks invalid reattempt dates/slots, incomplete address fields, and prepaid switches on non-COD orders.
7. The intent handler (`_handle_reattempt`, `_handle_address`, `_handle_prepaid`, `_handle_rto`, `_handle_opt_out`, or direct reply/redirect/escalation) creates an `action_record`, executes the TMS write through the verified client, and stores the TMS response/status. Escalation is recorded on uncertain writes.
8. Estimated token cost is accumulated on `conversations.estimated_cost_usd`.

Brand configuration gates tone, allowed languages and allowed/restricted actions for the injected prompt fragment; legacy comma-string values are normalized to JSON lists on read and write.

## 6. Customer Portal workflow (`/customer`)

1. **Lookup:** the browser calls `GET /api/dashboard/shipments/{awb}`. Unknown AWBs (no NDR and no shipment in TMS) return a readable 404 — no fabricated record.
2. **Conversation binding:** `POST /api/dashboard/conversations/start` first re-validates the AWB against TMS, then reuses the most recent conversation for that AWB or creates one through `agent.start_conversation` (which also enrols the 12-hour timer). Duplicate conversations per AWB are therefore impossible.
3. **History:** `GET /api/dashboard/conversations/{id}` returns all messages (rendered chronologically) plus the PII-scrubbed snapshot.
4. **Chat:** `POST /api/dashboard/conversations/{id}/messages` proxies to `process_turn` with the server key; the reply is real Gemini output. Sending is disabled while a request is in flight and bound to the conversation captured at lookup time.
5. **Persistence:** the last AWB is stored in `localStorage` and re-looked-up on refresh, restoring the persisted history; "Search again" clears it.

## 7. NDR recovery and rescheduling workflow

Intent → verified TMS action mapping:

| Customer intent | Rule | TMS write |
|---|---|---|
| Reattempt | date within today+3 IST, not Sunday; slot morning/afternoon/evening | `POST /v1/shipments/{awb}/reattempt` |
| Address update | line1 + landmark/city + pincode present; pincode serviceable | `POST /v1/shipments/{awb}/address` |
| Prepaid | only when current payment mode is COD | `POST /v1/shipments/{awb}/payment-mode` |
| RTO / refusal | customer states non-order or refusal | `POST /v1/shipments/{awb}/rto` |
| Opt-out | exact STOP/UNSUBSCRIBE — enforced before every future reply | `POST /v1/shipments/{awb}/opt-out` |
| Escalate / uncertain | abusive text, human request, or `TMSUncertainError` | conversation flagged `escalated` |

Every executed action lands in `action_records` with status and notes, which the History & Audit page surfaces.

## 8. 12-hour outbound call eligibility (simulation only)

Implemented in `app/services/outbound_voice.py`; every call record uses `call_type="simulated"` and the UI labels calls SIMULATED — no telephone call is ever placed.

| Phase | Mechanism |
|---|---|
| Timer start | `agent.start_conversation` calls `enqueue_on_start`, storing `first_message_at` and `eligible_after = first_message_at + 12h` on a PENDING queue row (idempotent per conversation). |
| Reminder | `send_reminder_if_due` (endpoint `POST /api/outbound/reminders/send`) sends at most one language-aware reminder at +6 hours, guarded by `reminder_sent_at`; replied/opted-out/non-open conversations are skipped instead. |
| Reply exclusion | Any customer turn triggers `cancel_if_replied`, moving a PENDING row to SKIPPED; SIMULATED rows are never touched. |
| Opt-out exclusion | Opted-out and non-open conversations are excluded at enrolment, refresh, reminder and simulation time. |
| Eligibility | `refresh_outbound_queue` (`POST /api/outbound/queue/refresh`) scans OPEN no-reply conversations, computes eligibility from the earliest agent message, and enforces the 12-hour rule (`?require_12h=false` exists solely for demo bypass). `GET /api/outbound/queue/status/{conversation_id}` exposes `seconds_remaining` for countdown display. |
| Simulation | `POST /api/outbound/calls/{queue_item_id}/simulate` runs `run_simulated_call`: a Gemini-driven customer persona (reason-code-specific scenario, up to 6 turns) whose utterances are fed through the real `process_turn` pipeline, so genuine TMS actions can result. Transcript, duration, language and outcome are persisted on `voice_call_records`; the queue row becomes SIMULATED with the linked `voice_call_id`, preventing duplicate calls. |

## 9. Evaluation harness (300 sample conversations)

- Dataset: `sample_conversations.jsonl` — 300 labelled samples (94 English, 88 Hinglish, 69 Hindi, 49 Tamil) with per-sample conversation turns, language, NDR reason and gold action.
- Trigger: `POST /api/eval/run-harness` (202) schedules a background task. Each sample is scored by `_heuristic_predict` — a deterministic multilingual rule classifier (STOP, abuse, redirect, RTO, address, prepaid, reattempt signals) that deliberately does **not** call Gemini, keeping runs repeatable and cost-free.
- Scoring: predicted intent vs. gold action → correct/incorrect/skipped; `Outcome Accuracy = correct / total scored × 100`. Results are persisted to `eval_runs` with `breakdown.by_action`, `breakdown.by_language` and full `sample_results`; history is served via `GET /api/eval/results` and `/results/latest`.
- The Evaluation page renders accuracy cards, action/language breakdown bars and incorrect-prediction details.

## 10. Cost-per-rescued-shipment calculation (₹, ESTIMATED)

Computed in `GET /api/dashboard/analytics` from real records:

```
Total AI Cost (₹)            = Σ conversations.estimated_cost_usd × USD_TO_INR
Outbound Calling Cost (₹)     = simulated voice_call_records × ₹3.00 per call
Other Recovery Ops Cost (₹)   = conversations × ₹2.00 per conversation
Total Recovery Operation Cost = AI + Outbound + Ops
Cost per Rescued Shipment     = Total Recovery Operation Cost ÷ resolved conversations
Average AI Cost / Conversation= Total AI Cost (₹) ÷ conversations
```

Zero-rescued shipments yield `cost_per_rescued_inr = null`, which the Evaluation and Analytics pages render as **N/A** — never a division error. All amounts are flagged `estimated: true`, use the configurable `USD_TO_INR` rate, and no invented provider charges are shown.

## 11. Component communication and data flow

**Customer turn (operator chat or portal):**

```
Browser → POST /api/dashboard/conversations/{id}/messages
        → dashboard proxy → agent.process_turn
            ├─ rules guards → llm_service (Gemini JSON) → sanitise/validate
            ├─ tms_client verified write (+ idempotency/reconcile)
            ├─ action_records + messages persisted (SQLite)
            └─ outbound queue row skipped if it was PENDING
        ← {"messages":[{"text": reply}]} → chat bubble rendered
```

**Portal lookup:**

```
customer.html → GET /api/dashboard/shipments/{awb}      (validate + details)
              → POST /api/dashboard/conversations/start (validate, reuse-or-create + 12h enrol)
              → GET  /api/dashboard/conversations/{id}  (history)
```

**Outbound lifecycle:**

```
start_conversation → enqueue (PENDING, +12h)
  ├─ +6h  reminder (once) ── reminder endpoint
  ├─ reply → SKIPPED
  ├─ STOP / resolved → excluded
  └─ +12h → eligible → simulate → VoiceCallRecord(simulated) + queue=SIMULATED
```

**Evaluation + reporting:**

```
run-harness → background task → heuristic scores vs gold → eval_runs
analytics endpoint → aggregates conversations/queue/voice tables → totals,
  language/reason/status/daily series, outbound counts, ₹ cost block
```

## 12. Testing architecture

`pytest.ini` enables asyncio auto mode; `tests/conftest.py` provisions an in-memory SQLite engine per test, overrides FastAPI's `get_db`, and supplies a fully-stubbed async TMS mock. The suite (191 tests) covers: agent scenarios across languages (`test_agent.py`), TMS retry/idempotency (`test_tms_client.py`), payment-scope sanitising (`test_payment_scope.py`), 12-hour timers and duplicate prevention (`test_12h_timer.py`), simulated-call pipeline (`test_outbound.py`), dashboard message proxy and portal workflow incl. invalid-AWB 404 with zero fabricated rows (`test_dashboard_messages.py`, `test_customer_portal.py`, `test_phase4_chat.py`), analytics/₹ formulas (`test_analytics.py`, `test_brands_and_cost.py`), and chat/timestamp features (`test_phase4_chat.py`, `test_timestamps_and_lang.py`, `test_new_features.py`, `test_eval_routes.py`).
