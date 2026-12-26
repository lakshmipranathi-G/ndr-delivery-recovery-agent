const PageIntegrations = (() => {
  function render(container) {
    container.innerHTML = `
      <div class="breadcrumb"><span>Dashboard</span><span class="breadcrumb-sep">/</span><span>Integrations</span></div>
      <div class="page-header">
        <div class="page-title">🔌 Integrations</div>
        <button class="btn btn-sm btn-outline" id="int-refresh">🔄 Check Status</button>
      </div>

      <div style="max-width:600px">
        <div id="int-cards">
          <div style="display:flex;align-items:center;gap:10px;padding:20px">
            <div class="spinner"></div><span style="color:var(--text-muted)">Checking connections…</span>
          </div>
        </div>
      </div>`;

    document.getElementById('int-refresh').addEventListener('click', _check);
    _check();
  }

  async function _check() {
    const cards = document.getElementById('int-cards');
    cards.innerHTML = `<div style="display:flex;align-items:center;gap:10px;padding:20px"><div class="spinner"></div><span style="color:var(--text-muted)">Checking…</span></div>`;

    // 1. Backend health
    let backendOk = false, evalMode = false;
    try {
      const h = await API.health();
      backendOk = h.status === 'ok';
      evalMode = !!h.eval_mode;
    } catch {}

    // 2. Health detail (new endpoint)
    let detail = {};
    try { detail = await API.healthDetail(); } catch {}

    const integrations = [
      {
        icon: '🌐', name: 'FastAPI Backend',
        url: 'http://localhost:8000',
        ok: backendOk,
        note: backendOk ? `Running · Eval mode: ${evalMode ? 'ON' : 'OFF'}` : 'Not reachable',
      },
      {
        icon: '📦', name: 'TMS Sandbox API',
        url: 'https://d2fx6o52qv8n2b.cloudfront.net',
        ok: detail.tms ?? null,
        note: detail.tms === true ? 'Reachable' : detail.tms === false ? 'Unreachable' : 'Unknown',
      },
      {
        icon: '🤖', name: 'Google Gemini AI',
        url: 'https://generativelanguage.googleapis.com',
        ok: detail.gemini ?? null,
        note: detail.gemini === true ? 'API key valid · Model reachable' : detail.gemini === false ? 'Unreachable or invalid key' : 'Unknown',
      },
      {
        icon: '🗄️', name: 'SQLite Database',
        url: 'dellivery.db (local)',
        ok: detail.db ?? backendOk,
        note: (detail.db ?? backendOk) ? 'Connected · Tables verified' : 'Error',
      },
    ];

    cards.innerHTML = integrations.map(i => {
      const statusCls = i.ok === true ? 'ok' : i.ok === false ? 'error' : 'checking';
      const statusLabel = i.ok === true ? '● Connected' : i.ok === false ? '● Disconnected' : '● Unknown';
      return `
        <div class="integration-card">
          <div class="integration-icon">${i.icon}</div>
          <div class="integration-info">
            <div class="integration-name">${i.name}</div>
            <div class="integration-url">${i.url}</div>
            <div style="font-size:11px;color:var(--text-muted);margin-top:2px">${i.note}</div>
          </div>
          <div class="integration-status ${statusCls}">${statusLabel}</div>
        </div>`;
    }).join('');
  }

  return { render };
})();
