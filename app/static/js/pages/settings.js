const PageSettings = (() => {
  function render(container) {
    container.innerHTML = `
      <div class="breadcrumb"><span>Dashboard</span><span class="breadcrumb-sep">/</span><span>Settings</span></div>
      <div class="page-header"><div class="page-title">⚙️ Settings</div></div>

      <div style="max-width:640px;display:flex;flex-direction:column;gap:16px">

        <div class="card">
          <div class="card-header"><span class="card-title">🤖 AI Agent Configuration</span></div>
          <div class="card-body" style="display:flex;flex-direction:column;gap:14px">
            <div class="detail-row"><span class="detail-key">LLM Provider</span><span class="detail-val">Google Gemini</span></div>
            <div class="detail-row"><span class="detail-key">Model</span><span class="detail-val" id="model-name">Loading…</span></div>
            <div class="detail-row"><span class="detail-key">Eval Mode</span><span class="detail-val" id="eval-mode">Loading…</span></div>
            <div class="detail-row"><span class="detail-key">Supported Languages</span><span class="detail-val">English, Hindi, Hinglish, Tamil</span></div>
            <div class="detail-row"><span class="detail-key">PII in Prompts</span><span class="detail-val"><span class="badge badge-green">✅ Phone numbers excluded</span></span></div>
            <div class="detail-row"><span class="detail-key">Payment Scope Guard</span><span class="detail-val"><span class="badge badge-green">✅ Active</span></span></div>
          </div>
        </div>

        <div class="card">
          <div class="card-header"><span class="card-title">📦 TMS Configuration</span></div>
          <div class="card-body" style="display:flex;flex-direction:column;gap:14px">
            <div class="detail-row"><span class="detail-key">TMS Base URL</span><span class="detail-val">d2fx6o52qv8n2b.cloudfront.net</span></div>
            <div class="detail-row"><span class="detail-key">Rate Limit</span><span class="detail-val">30 requests / minute</span></div>
            <div class="detail-row"><span class="detail-key">Idempotency</span><span class="detail-val"><span class="badge badge-green">✅ Enabled on all writes</span></span></div>
            <div class="detail-row"><span class="detail-key">Write Reconciliation</span><span class="detail-val"><span class="badge badge-green">✅ Enabled</span></span></div>
            <div class="detail-row"><span class="detail-key">API Key</span><span class="detail-val"><span class="badge badge-grey">🔒 Server-side only</span></span></div>
          </div>
        </div>

        <div class="card">
          <div class="card-header"><span class="card-title">🗄️ Database</span></div>
          <div class="card-body" style="display:flex;flex-direction:column;gap:14px">
            <div class="detail-row"><span class="detail-key">Engine</span><span class="detail-val">SQLite (async via aiosqlite)</span></div>
            <div class="detail-row"><span class="detail-key">File</span><span class="detail-val"><code>dellivery.db</code></span></div>
            <div class="detail-row"><span class="detail-key">Persistence</span><span class="detail-val"><span class="badge badge-green">✅ Survives restart</span></span></div>
            <div class="detail-row"><span class="detail-key">Tables</span><span class="detail-val">conversations, messages, action_records</span></div>
          </div>
        </div>

        <div class="card">
          <div class="card-header"><span class="card-title">🔁 Recovery Rules</span></div>
          <div class="card-body" style="display:flex;flex-direction:column;gap:14px">
            <div class="detail-row"><span class="detail-key">Re-attempt window</span><span class="detail-val">Today + 3 days (IST), no Sundays</span></div>
            <div class="detail-row"><span class="detail-key">Valid slots</span><span class="detail-val">Morning · Afternoon · Evening</span></div>
            <div class="detail-row"><span class="detail-key">Double-booking prevention</span><span class="detail-val"><span class="badge badge-green">✅ Idempotency-Key enforced</span></span></div>
            <div class="detail-row"><span class="detail-key">STOP / opt-out</span><span class="detail-val"><span class="badge badge-green">✅ Permanent, enforced before every reply</span></span></div>
          </div>
        </div>

        <div class="alert alert-info">
          ℹ️ Configuration values are managed through the <code>.env</code> file on the server. No secrets are exposed here.
        </div>
      </div>`;

    _loadHealth();
  }

  async function _loadHealth() {
    try {
      const h = await API.health();
      const mn = document.getElementById('model-name');
      const em = document.getElementById('eval-mode');
      if (mn) mn.textContent = 'gemini-3.5-flash-lite';
      if (em) em.innerHTML = h.eval_mode
        ? '<span class="badge badge-green">✅ Enabled</span>'
        : '<span class="badge badge-yellow">⚠️ Disabled</span>';
    } catch {}
  }

  return { render };
})();
