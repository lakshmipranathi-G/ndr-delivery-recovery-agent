/**
 * api.js — centralised API client
 * All fetch calls go through here. Never exposes API keys.
 * The backend holds TMS_API_KEY and GEMINI_API_KEY in environment.
 */

const API = (() => {
  const BASE = '';   // same origin; FastAPI serves both

  async function _request(method, path, body, headers = {}) {
    const opts = {
      method,
      headers: { 'Content-Type': 'application/json', ...headers },
    };
    if (body !== undefined) opts.body = JSON.stringify(body);
    let res;
    try {
      res = await fetch(BASE + path, opts);
    } catch (err) {
      throw new Error(`Network error: ${err.message}`);
    }
    if (!res.ok) {
      let detail = `HTTP ${res.status}`;
      try { const j = await res.json(); detail = j.detail || detail; } catch {}
      throw new Error(detail);
    }
    return res.json();
  }

  return {
    // ── Health ──────────────────────────────────────
    health:       () => _request('GET', '/health'),
    healthDetail: () => _request('GET', '/api/dashboard/health-detail'),

    // ── Metrics ─────────────────────────────────────
    metrics: () => _request('GET', '/api/dashboard/metrics'),

    // ── Conversations (dashboard) ────────────────────
    listConversations: (params = {}) => {
      const q = new URLSearchParams();
      if (params.limit)  q.set('limit',  params.limit);
      if (params.offset) q.set('offset', params.offset);
      if (params.search) q.set('search', params.search);
      if (params.status) q.set('status', params.status);
      return _request('GET', `/api/dashboard/conversations?${q}`);
    },
    getConversation:    (id) => _request('GET', `/api/dashboard/conversations/${id}`),
    escalateConversation: (id) => _request('POST', `/api/dashboard/conversations/${id}/escalate`, {}),

    // ── Eval (AI chat) — called via server-side proxy ──
    // startConversationForAwb: browser sends only the AWB.
    // TMS_API_KEY stays on the server; never reaches the browser.
    startConversationForAwb: (awb) =>
      _request('POST', '/api/dashboard/conversations/start', { awb }),

    // Direct eval start (requires caller to supply tms_api_key — used by evaluator harness)
    startConversation: (awb, tmsApiKey) =>
      _request('POST', '/api/eval/conversations', { awb, tms_api_key: tmsApiKey }),

    sendMessage: (conversationId, text) =>
      _request('POST', `/api/eval/conversations/${conversationId}/messages`, { text }),

    // ── Shipment management (Phase 3) ────────────────
    // Server-side TMS key is used; none of these calls expose the key.
    listShipments: (params = {}) => {
      const q = new URLSearchParams();
      if (params.page)       q.set('page',       params.page);
      if (params.per_page)   q.set('per_page',   params.per_page);
      if (params.ndr_status) q.set('ndr_status', params.ndr_status);
      if (params.search)     q.set('search',     params.search);
      if (params.reason)     q.set('reason',     params.reason);
      return _request('GET', `/api/dashboard/shipments?${q}`);
    },

    getShipment: (awb) =>
      _request('GET', `/api/dashboard/shipments/${encodeURIComponent(awb)}`),
  };
})();
