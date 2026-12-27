# Dellivery NDR Recovery Agent

An AI-powered conversational agent that contacts customers after a failed delivery attempt (NDR), understands their situation in English / Hindi / Hinglish / Tamil, and resolves the issue by updating the TMS — all within 30 minutes of the failed attempt.

## Objectives

- Turn failed deliveries (NDRs) into recovered shipments through automated, multilingual customer conversations.
- Execute verified recovery actions directly in the Transport Management System (TMS): re-attempts, address corrections, COD→prepaid switching, RTO, and opt-out.
- Give operations staff a complete dashboard (live NDR queue, shipment management, audit trail, analytics, evaluation) and give customers a self-service tracking + AI chat portal.
- Escalate no-reply shipments to **simulated** outbound AI calls after a 12-hour window — never real telephone calls.
- Measure outcome accuracy on a 300-conversation labelled dataset and report recovery economics in Indian Rupees (₹).

## Problem statement and solution

**Problem.** A failed delivery attempt creates an NDR record. Reaching the customer, understanding the failure reason in their preferred language, collecting a corrected address or a new delivery slot, and pushing that resolution into the TMS is manual, slow, and language-dependent. Customers who never reply silently become RTOs.

**Solution.** This application opens an AI conversation per NDR, classifies customer intent with Gemini under strict deterministic business rules, writes the resulting action to the TMS with idempotency and write verification, records every message and action for audit, and — when a customer does not reply within 12 hours — queues the shipment for a clearly-labelled simulated outbound AI call.

## Implemented features

**Recovery agent**
- Multilingual conversations (English, Hindi, Hinglish, Tamil) with language-aware replies.
- Deterministic guard rules: STOP/opt-out (permanent), abuse detection → escalation, off-topic redirection, payment-scope sanitising (COD content stripped unless payment is discussed).
- TMS write actions with idempotency keys, retry/backoff, reconciliation, and `TMSUncertainError` → human escalation. The agent never claims success before the write is verified.
- Re-attempt scheduling (today +3 days, IST, Sundays excluded; morning/afternoon/evening slots), address updates (line1/landmark-or-city/pincode validated, pincode serviceability checked), COD→prepaid switching, RTO, opt-out.
- Per-conversation asyncio locking to prevent duplicate TMS writes on double-submits.
- Estimated Gemini token cost tracked per conversation.

**12-hour outbound-call workflow (simulation only)**
- First agent message timestamp recorded (`first_message_at`); eligibility = +12 hours.
- One optional 6-hour reminder (single-shot, `reminder_sent_at` guard).
- Customer reply at any time cancels the pending queue entry; STOP/opt-out never queues.
- Queue refresh endpoint enforces (or, for demos, bypasses) the 12-hour rule; duplicate queue entries are prevented by a unique conversation key.
- Simulated AI outbound calls with persona-driven customer turns routed through the real recovery pipeline; transcript, duration, language and outcome stored on `voice_call_records` with `call_type="simulated"` and explicit SIMULATED labelling everywhere.

**Operator dashboard (SPA served by FastAPI at `/`)**
- Collapsible white sidebar (state persisted in `localStorage`), active-page highlighting, mobile drawer.
- Pages: Dashboard, Recovery Queue (split table + chat), AI Conversations (filterable history incl. No Reply / RTO / Opt-out), Shipment Management (50 per page, search, reason filter, sticky detail drawer), History & Audit, Analytics & Reports, Outbound Calls (queue + history + transcript viewer), Brand Configuration, Voice Call History, Evaluation, Settings, Integrations.
- `GET /api/dashboard/analytics` powers language-wise, reason-wise, status, daily-trend and ₹ cost reporting.

**Customer portal (`/customer`)**
- AWB lookup validated against the same shipment API used by Shipment Management; unknown AWBs return a clear error — no fabricated data.
- Shipment card (AWB, order ID, customer, address, status, NDR reason, attempt info, expected delivery date when the TMS provides it) plus AI chat bound to that shipment's conversation, chronological history, loading indicator, and refresh-persistent session restore.

**Evaluation harness**
- 300 labelled sample conversations (`sample_conversations.jsonl`) across all four languages.
- Deterministic heuristic classifier (no Gemini spend, fully repeatable) compared against gold actions; outcome accuracy, per-action and per-language breakdowns, per-sample results, and run history persisted in `eval_runs`.
- Evaluation page also reports recovery economics in ₹ (see below).

**Cost-per-rescued-shipment (₹, ESTIMATED)**
- `Cost per Rescued Shipment = Total Recovery Operation Cost (₹) ÷ Successfully Rescued Shipments`, where total recovery cost = AI token cost (₹) + outbound simulated-call cost + per-conversation ops overhead.
- Panel shows total AI cost, outbound calling cost, other ops cost, total recovery cost, rescued count, cost per rescued shipment (N/A when none rescued), and average AI cost per conversation — all computed from real records, labelled ESTIMATED, using configurable pricing (`USD_TO_INR`, per-call and per-conversation assumptions documented in the endpoint).

**Demo data**
- `seed_demo.py` creates 50 complete multilingual demonstration conversations (15 English, 15 Hinglish, 10 Hindi, 10 Tamil) with full message histories, action records, outbound queue entries for no-reply cases, and demo brand configurations. It is idempotent, tags records with `DEMO-` AWBs, and never overwrites non-demo data.

## Technology stack

- **Backend:** Python 3.10+ (tested on 3.14), FastAPI, SQLAlchemy 2.0 (async) + aiosqlite (SQLite), Pydantic / pydantic-settings, httpx.
- **AI:** Google Gemini via `google-genai` (JSON-mode structured turns; model configurable, default `gemini-3.5-flash-lite`).
- **Frontend:** server-rendered static SPA — vanilla JS modules under `app/static/js` (hash router, page modules, shared `api.js` client), single stylesheet `app/static/css/main.css`, templates `app/templates/index.html` and `app/templates/customer.html`.
- **Ops dashboard (optional):** Streamlit app `dashboard.py` that reads the backend API over HTTP.
- **Testing:** pytest, pytest-asyncio, pytest-mock, respx, httpx ASGI transport.

## Prerequisites

- Python 3.10 or later
- A terminal / PowerShell window
- Two API keys: a TMS sandbox tenant key and a Google Gemini key

## Installation and setup

### 1 — Clone and enter the project

```bash
git clone <your-repo-url>
cd dellivery-ndr-agent
```

### 2 — Create a virtual environment and install dependencies

**Windows (PowerShell):**
```powershell
python -m venv venv
.\venv\Scripts\pip install -r requirements.txt
```

**macOS / Linux:**
```bash
python -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### 3 — Get your credentials

#### TMS sandbox key (free, one-time)

```powershell
.\venv\Scripts\python scripts\create_tenant.py --name "your-name"
```

This prints a key — copy it.

#### Google Gemini API key

Create one at https://aistudio.google.com/app/apikey (free tier available).

### 4 — Configure the environment

```powershell
copy .env.example .env
notepad .env
```

Fill in:
```
TMS_API_KEY=<paste your TMS key here>
GEMINI_API_KEY=<paste your Gemini key here>
```

The `.env` file is git-ignored; keys are read server-side only and are never sent to the browser or embedded in frontend code.

### 5 — (Optional) Seed demonstration data

```powershell
.\venv\Scripts\python seed_demo.py
```

Safe to re-run: it inserts only missing `DEMO-` records and sanitises legacy brand rows without deleting anything.

## Running the application

### Backend (required)

```powershell
.\venv\Scripts\python -m uvicorn app.main:app --reload
```

Startup validates that both keys are present (`config.validate_required_for_runtime`) and initialises all SQLite tables.

### Optional Streamlit dashboard (separate terminal)

```powershell
.\venv\Scripts\streamlit run dashboard.py
```

### Access URLs

| Surface | URL |
|---|---|
| Organization Dashboard (SPA) | http://localhost:8000/ |
| Customer Portal (AWB tracking + AI chat) | http://localhost:8000/customer |
| API documentation (OpenAPI/Swagger) | http://localhost:8000/docs |
| Health check | http://localhost:8000/health |
| Streamlit ops dashboard (if started) | http://localhost:8501 |

SPA hash routes such as `/#queue`, `/#shipments`, `/#outbound`, `/#analytics`, `/#eval` are served by the same catch-all route.

## Testing

```powershell
.\venv\Scripts\python -m pytest tests/ -v
```

Expected: **191 passed** (async mode is auto-enabled via `pytest.ini`). Coverage includes the conversation agent, TMS client retry/idempotency, payment-scope rules, the 12-hour outbound timer, simulated-call pipeline, dashboard message proxy, customer portal workflow (valid AWB detail reuse, invalid-AWB 404 with no fabricated conversation), analytics/₹ cost formulas, and brand configuration serialization.

Focused runs, e.g.:
```powershell
.\venv\Scripts\python -m pytest tests/test_customer_portal.py tests/test_12h_timer.py -v
```

## Environment variables

| Variable | Required | Description |
|---|---|---|
| `TMS_API_KEY` | Yes | TMS sandbox tenant key (server-side only) |
| `GEMINI_API_KEY` | Yes | Google Gemini API key (server-side only) |
| `EVAL_MODE` | Yes | `true` enables the `/api/eval/*` evaluation endpoints |
| `TMS_BASE_URL` | No | Defaults to `https://d2fx6o52qv8n2b.cloudfront.net` |
| `GEMINI_MODEL` | No | Defaults to `gemini-3.5-flash-lite` |
| `DATABASE_URL` | No | Async DB URL. Defaults to `sqlite+aiosqlite:///./dellivery.db`; accepts `postgres://`, `postgresql://` or `postgresql+asyncpg://…` (Neon/Render — keep `sslmode=require`) and auto-selects the async driver |
| `USD_TO_INR` | No | FX rate for ₹ cost conversion (default `84.0`) |
| `LOG_LEVEL` | No | `INFO` / `DEBUG` / `WARNING` |
| `HOST` | No | `0.0.0.0` |
| `PORT` | No | `8000` |

## Evaluation API (for automated evaluators)

Active only when `EVAL_MODE=true`.

### Start a conversation

```
POST /api/eval/conversations
Content-Type: application/json

{"awb": "DLVXXX123", "tms_api_key": "your-tenant-key"}
```

Response:
```json
{
  "conversation_id": "abc123...",
  "messages": [{"text": "Hi! Our courier couldn't reach you..."}]
}
```

### Send a customer message

```
POST /api/eval/conversations/{conversation_id}/messages
Content-Type: application/json
X-TMS-Api-Key: your-tenant-key

{"text": "Please come tomorrow morning"}
```

Response:
```json
{
  "messages": [{"text": "Great, I've rescheduled your delivery for tomorrow morning."}]
}
```

The agent executes and **verifies** the TMS action before returning.

### Run the outcome-accuracy harness

```
POST /api/eval/run-harness          → 202, evaluation runs as a background task
GET  /api/eval/results              → all past runs
GET  /api/eval/results/latest       → most recent run
```

Each run scores the 300-sample dataset with the deterministic classifier and persists accuracy plus per-action/per-language breakdowns; the Evaluation page renders these alongside the ₹ cost panel described above.

## Deployment

### Production (simple)

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Serve the Streamlit dashboard as a second process (or under a process manager such as `supervisord`). The FastAPI app serves the SPA and Customer Portal itself, so only the API port needs exposing.

### Docker (optional)

```dockerfile
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

Mount or volume the SQLite file (`dellivery.db`) if persistence across container restarts is required, and inject `TMS_API_KEY` / `GEMINI_API_KEY` through the orchestrator's secret store — never through the image.

**Render free Web Service + external Neon PostgreSQL:** set `DATABASE_URL` in the service's environment to the Neon connection string (`postgresql://…?sslmode=require`); the app normalizes it to `postgresql+asyncpg://…` automatically, adds connection liveness checks, and creates all tables at startup. Local development continues on SQLite with no configuration change. Do not commit the Neon string.

## Demo procedure

1. Start the backend, then (optionally) the Streamlit dashboard.
2. Seed demo data: `python seed_demo.py`.
3. Open http://localhost:8000/ and walk the sidebar: Recovery Queue → Shipment Management → Outbound Calls → Analytics & Reports → Evaluation.
4. Open http://localhost:8000/customer, enter any AWB visible in Shipment Management, click **Find**, and chat with the agent (try Hindi or Tamil).
5. Trigger the evaluation from the Evaluation page (`▶ Run Evaluation`) and review accuracy plus ₹ cost-per-rescued-shipment.

## Project structure

```
app/
  main.py               FastAPI application entry point (routes /, /customer, /health, catch-all SPA)
  core/
    config.py           Settings loaded from .env + startup validation
    database.py         Async SQLite engine / session factory / init_db
  models/
    db_models.py        SQLAlchemy ORM tables
    schemas.py          Pydantic request/response schemas (incl. eval + shipment + brand)
  api/
    eval_routes.py      POST /api/eval/conversations + /messages (EVAL_MODE gated)
    dashboard_routes.py /api/dashboard: metrics, analytics(₹), conversations,
                         shipments, start/messages proxies
    brand_routes.py     /api/brands, /api/voice/sessions, /api/eval/run-harness,
                         /api/outbound queue + simulated calls
  services/
    tms_client.py       TMS HTTP client (rate-limit, retry, idempotency)
    llm_service.py      Gemini wrapper (PII stripped, JSON-mode turns, cost estimate)
    agent.py            Conversation orchestrator (+ 12-hour timer enrolment)
    rules.py            Deterministic business rules (validate_turn, sanitise_reply, guards)
    outbound_voice.py   12-hour eligibility, reminders, queue refresh, simulated calls
  static/
    css/main.css        Design system (white sidebar, split layouts, chat styles)
    js/api.js           Centralised browser API client
    js/app.js           Hash router + shared utilities
    js/components/      sidebar.js, topnav.js, chat.js
    js/pages/           dashboard, queue, conversations, shipments, history,
                        analytics, outbound, brands, voice_history, eval, settings,
                        integrations
  templates/
    index.html          Organization dashboard SPA shell
    customer.html       Customer portal (lookup + chat + voice + history)
dashboard.py            Streamlit operations dashboard
scripts/create_tenant.py  One-time TMS sandbox key creator
seed_demo.py            Idempotent 50-conversation demo seeder + brand sanitizer
sample_conversations.jsonl  300 labelled evaluation samples
ndr_events.jsonl       Local NDR event capture file
tests/                 191 tests (agent, TMS, rules, timers, portal, analytics, brands)
docs/
  requirements.md       Full requirements analysis
  api.md                API documentation with sample requests
  checklist.md          Implementation checklist
client_brief.md / kickoff_transcript.md   Project briefing material
ARCHITECTURE.md         System architecture (see companion document)
```

## Known limitations

1. **Sunday validation** uses the server clock in IST; a wrong server clock can misbehave near midnight.
2. **LLM cost tracking** uses Gemini `usage_metadata` token counts — an estimate, not an invoice; all ₹ figures are labelled ESTIMATED.
3. **No real outbound messaging channel** — reply text is produced, but WhatsApp/SMS delivery requires an external integration outside this pilot's scope.
4. **Outbound calls are simulations only**; the UI states this everywhere and no telephone call is ever placed.
5. **Abusive-message detection** is keyword-based; production should use a content-moderation API.
6. The Streamlit dashboard requires the FastAPI backend to be running simultaneously.
