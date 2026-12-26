# Dellivery NDR Recovery Agent

An AI-powered conversational agent that contacts customers after a failed delivery attempt (NDR), understands their situation in English / Hindi / Hinglish / Tamil, and resolves the issue by updating the TMS — all within 30 minutes of the failed attempt.

---

## Quick start (beginner-friendly)

### 1 — Prerequisites

- Python 3.10 or later (tested on 3.14.2)
- A terminal / PowerShell window

### 2 — Clone and enter the project

```bash
git clone <your-repo-url>
cd dellivery-ndr-agent
```

### 3 — Create a virtual environment and install dependencies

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

### 4 — Get your credentials

You need two API keys.

#### 4a — TMS sandbox key (free, one-time)

```powershell
.\venv\Scripts\python scripts\create_tenant.py --name "your-name"
```

This prints a key. Copy it — you will need it in the next step.

#### 4b — Google Gemini API key (free tier available)

Go to https://aistudio.google.com/app/apikey, sign in with a Google account, and create a key.

### 5 — Configure the environment

Copy the example file and fill in your keys:

```powershell
copy .env.example .env
notepad .env
```

Set these two lines (replace the placeholders):
```
TMS_API_KEY=<paste your TMS key here>
GEMINI_API_KEY=<paste your Gemini key here>
```

Save and close. The `.env` file is in `.gitignore` and will never be committed.

### 6 — Run the backend

```powershell
.\venv\Scripts\python -m uvicorn app.main:app --reload
```

The API is now at http://localhost:8000. You can browse the auto-generated docs at http://localhost:8000/docs.

### 7 — Run the dashboard (separate terminal)

```powershell
.\venv\Scripts\streamlit run dashboard.py
```

Opens at http://localhost:8501 in your browser.

### 8 — Run the tests

```powershell
.\venv\Scripts\python -m pytest tests/ -v
```

Expected: **39 passed**.

---

## Project structure

```
app/
  main.py               FastAPI application entry point
  core/
    config.py           All settings loaded from .env
    database.py         Async SQLite setup
  models/
    db_models.py        SQLAlchemy ORM tables
    schemas.py          Pydantic request/response schemas
  api/
    eval_routes.py      POST /api/eval/conversations + /messages
    dashboard_routes.py Internal dashboard API
  services/
    tms_client.py       TMS HTTP client (rate-limit, retry, idempotency)
    llm_service.py      Gemini wrapper (PII stripped)
    agent.py            Conversation orchestrator
    rules.py            Deterministic business rules
dashboard.py            Streamlit operations dashboard
scripts/
  create_tenant.py      One-time TMS sandbox key creator
tests/
  conftest.py           Shared fixtures
  test_agent.py         Agent scenario tests (19 tests)
  test_eval_routes.py   Eval API endpoint tests (5 tests)
  test_tms_client.py    TMS client tests (15 tests)
docs/
  requirements.md       Full requirements analysis
  api.md                API documentation with sample requests
```

---

## Evaluation API

> These endpoints are what the automated evaluator calls. They are only active when `EVAL_MODE=true` (default in `.env.example`).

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

The agent executes and **verifies** the TMS action before returning. It never claims success before the write is confirmed.

---

## Deployment

### Environment variables

| Variable | Required | Description |
|---|---|---|
| `TMS_API_KEY` | Yes | Your TMS sandbox tenant key |
| `GEMINI_API_KEY` | Yes | Google Gemini API key |
| `EVAL_MODE` | Yes | Set `true` to enable eval endpoints |
| `TMS_BASE_URL` | No | Defaults to `https://d2fx6o52qv8n2b.cloudfront.net` |
| `GEMINI_MODEL` | No | Defaults to `gemini-1.5-flash` |
| `DATABASE_URL` | No | Defaults to `sqlite+aiosqlite:///./dellivery.db` |
| `LOG_LEVEL` | No | `INFO` / `DEBUG` / `WARNING` |
| `HOST` | No | `0.0.0.0` |
| `PORT` | No | `8000` |

### Production (simple)

```bash
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

For the dashboard alongside the API, run them as two separate processes (or use a process manager like `supervisord`).

### Docker (optional)

```dockerfile
FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt
COPY . .
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
```

---

## Demo procedure

1. Start the backend: `uvicorn app.main:app --reload`
2. Start the dashboard: `streamlit run dashboard.py`
3. Create a conversation via curl or the `/docs` UI:
   ```
   POST /api/eval/conversations
   {"awb": "<any AWB from your tenant>", "tms_api_key": "<your key>"}
   ```
4. Send a customer message, e.g. `{"text": "Come tomorrow morning"}`
5. Watch the dashboard update with the conversation, TMS action, and outcome.

---

## Known limitations

1. **Sunday validation** is based on the server's local date in IST. If the server clock is wrong, edge-case dates near midnight may misbehave.
2. **LLM cost tracking** uses token counts from Gemini's `usage_metadata` field, which is an estimate — not a billing invoice.
3. **No real outbound messaging** — the agent produces reply text, but sending it to WhatsApp / SMS requires an external channel integration not in scope for this pilot.
4. **Webhook receiver** is optional (per requirements) and not implemented in this version.
5. **Abusive message detection** uses a keyword list; a production system should use a content moderation API.
6. The Streamlit dashboard calls the backend over HTTP — both must be running simultaneously.
