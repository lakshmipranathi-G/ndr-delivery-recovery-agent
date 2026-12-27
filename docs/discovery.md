# Discovery — NDR Delivery Recovery Agent

## 1. Users

| Persona | Role |
|---|---|
| **Logistics / Operations teams** | Monitor the NDR queue, review AI-managed conversations, approve escalations, trigger outbound follow-ups and read analytics. |
| **Customer support agents** | Take over conversations flagged for human handling; view full message history and TMS action timeline. |
| **E-commerce customers** | Look up their own shipment by AWB, see delivery status and NDR reason, and chat with the AI recovery agent to reschedule, correct an address or switch payment mode. |

---

## 2. Today's process (manual)

1. **NDR detection** — a courier attempts delivery and marks the shipment as a Non-Delivery Report (NDR) in the TMS with a reason code (address issue, customer not reachable, COD not ready, refused, etc.).
2. **Manual review** — an ops agent opens the TMS dashboard, reads the NDR, and decides which customers to contact and in what order.
3. **Customer contact** — the agent calls or messages the customer (WhatsApp, SMS or phone), often in a different language.
4. **Response collection** — the agent waits for the customer to reply, manually records the outcome (new slot, address correction, refusal) and re-enters it into the TMS.
5. **Rescheduling** — the agent books a re-attempt slot in the TMS and confirms it with the customer.
6. **Follow-up** — if the customer does not respond, the shipment becomes an RTO after the carrier's holding period, increasing reverse-logistics costs.

This process is slow, language-dependent, error-prone and does not scale with shipment volume.

---

## 3. Success metrics

| Metric | Definition |
|---|---|
| **RTO rate** | Percentage of NDR shipments that become Return-to-Origin. Lower is better. |
| **Re-attempt success rate** | Percentage of re-attempts that result in a successful delivery. |
| **Customer contact rate** | Percentage of customers who reply to the recovery message within 12 hours. |
| **Recovery / rescue percentage** | Conversations marked RESOLVED / total conversations (displayed as rescue rate in the dashboard). |
| **Average time to resolve an NDR** | Time from first agent message to conversation status changing to RESOLVED or RTO. (Tracked via message timestamps; not currently displayed as a standalone metric.) |

---

## 4. Scope (implemented)

- **Automated NDR detection** — `GET /api/dashboard/shipments` pulls live NDR records from the TMS sandbox and enriches them with conversation recovery status.
- **AI-powered customer conversations** — Gemini (JSON-mode, temperature 0.2) generates structured recovery turns for each customer message via `app/services/agent.py`.
- **Multilingual communication** — English, Hindi (Devanagari), Hinglish (Roman script) and Tamil; language auto-detected per conversation.
- **Structured recovery outcomes** — reattempt (date + slot), address update, COD→prepaid switch, RTO, opt-out; each validated by deterministic rules before execution.
- **TMS write-backs** — idempotency-keyed writes with retry, backoff, reconciliation and `TMSUncertainError` escalation; the agent never claims success before TMS confirmation.
- **Shipment timelines** — `GET /api/dashboard/shipments/{awb}` merges TMS NDR + shipment endpoints and returns the event timeline.
- **Operations dashboard** — Recovery Queue, Shipment Management, AI Conversations, History & Audit, Outbound Calls, Analytics & Reports, Brand Configuration, Evaluation, Integrations (single-page app served by FastAPI).
- **Human takeover** — conversations can be escalated; the UI shows a 👤 Human badge and the ops team can view the full history.
- **12-hour outbound follow-up** — if no customer reply within 12 hours, a pending outbound queue entry is created; a one-time reminder is sent at 6 hours; a **simulated** AI voice call can be run for demonstration purposes. No real telephone calls are placed.
- **Evaluation harness** — 300-sample labelled dataset; deterministic heuristic classifier (no Gemini spend); outcome accuracy, per-action and per-language breakdowns, run history.
- **Cost metrics in ₹ (ESTIMATED)** — total AI token cost, outbound sim cost, ops overhead, cost per rescued shipment, average AI cost per conversation; computed from recorded token usage, clearly labelled ESTIMATED.
- **Customer portal** (`/customer`) — AWB lookup validated against the same TMS source as Shipment Management; shipment card; AI chat; refresh-persistent history.

---

## 5. Non-scope (not implemented)

| Feature | Status |
|---|---|
| Automatic refunds or discount issuance | Not implemented; requires payment gateway integration outside this project's scope. |
| Real outbound telephone calls | Not implemented; all calls are labelled SIMULATED and no telephony provider is integrated. |
| Webhook receiver for TMS push events | Not implemented; NDR data is fetched on-demand via poll. |
| Multi-courier / multi-TMS support | Not implemented; the app connects to a single TMS sandbox. |
| WhatsApp / SMS delivery channel | Not implemented; reply text is produced but channel send requires external integration. |
| Automatic returns / RTO logistics orchestration | Not implemented beyond setting the TMS RTO flag. |
| Revenue tracking / recovered revenue calculation | Not implemented; "Recovered Revenue" stat in the dashboard is explicitly marked unavailable. |
| Subscription / loyalty programme actions | Not implemented. |

---

## 6. Risks

| Risk | Mitigation in place |
|---|---|
| **Incorrect AI interpretation** (wrong intent, e.g. marking refusal as reattempt) | Deterministic validator (`rules.validate_turn`) blocks bad dates, missing address fields and non-COD prepaid; sanitiser strips unsolicited COD content; payment-scope guard prevents off-topic suggestions. |
| **TMS API downtime** | Up to 5 retries with exponential backoff; `TMSUncertainError` escalates to human instead of claiming false success; `pool_pre_ping=True` on the Neon connection. |
| **Duplicate TMS write-backs** (double-click, retry storms) | Idempotency keys on every write; per-conversation asyncio lock prevents concurrent duplicate actions. |
| **Customer PII exposure** (phone numbers) | Phone numbers are stripped from NDR snapshots at conversation creation (`_scrub_pii`) and from all API responses (`_scrub_ndr`); PII never reaches the browser. |
| **Incorrect address updates** (missing fields) | `validate_turn` requires line1 + city/landmark + pincode; pincode serviceability is checked against TMS before writing. |
| **Language misunderstandings** | LLM is instructed to detect and reply in the customer's script; Devanagari, Tamil and Roman Hinglish are all supported; opt-out keywords are checked in all four language variants. |
| **Customer opt-outs ignored** | `contains_opt_out` is enforced before every reply; `opted_out=True` permanently blocks further agent messages. |
| **TMS auth failure producing HTTP 500** | `_fetch_tms_ndr_page` now maps 401/403 → 503 with a safe log message; 500 is no longer a possible outcome for TMS-layer failures. |
