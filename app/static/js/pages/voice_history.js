/**
 * voice_history.js — Voice Call History page (org dashboard)
 * Shows browser-based AI voice sessions from GET /api/voice/sessions
 */
const PageVoiceHistory = (() => {

  const PAGE_SIZE = 20;
  let _state = { page: 0, sessions: [], selected: null };

  function render(container) {
    container.innerHTML = `
      <div class="breadcrumb"><span>Dashboard</span><span class="breadcrumb-sep">/</span><span>Voice Call History</span></div>
      <div class="page-header">
        <div>
          <div class="page-title">📞 Voice Call History</div>
          <div class="page-subtitle">Browser-based AI voice sessions · Not telephone calls</div>
        </div>
        <button class="btn btn-outline btn-sm" id="vcr-refresh">🔄 Refresh</button>
      </div>
      <div style="display:grid;grid-template-columns:1fr 380px;gap:16px;height:calc(100vh - 220px);overflow:hidden">
        <!-- List -->
        <div class="card" style="overflow-y:auto">
          <div class="card-header"><span class="card-title">Sessions</span></div>
          <div class="table-wrap">
            <table>
              <thead><tr>
                <th>Started</th><th>AWB</th><th>Language</th>
                <th>Duration</th><th>Status</th><th>Outcome</th>
              </tr></thead>
              <tbody id="vcr-tbody">${Util.loadingTable(6)}</tbody>
            </table>
          </div>
        </div>
        <!-- Transcript -->
        <div class="card" style="overflow-y:auto" id="vcr-detail">
          <div class="chat-no-selection">
            <div class="icon">🎙️</div>
            <div class="empty-title">Select a session</div>
            <div class="empty-desc">Click a row to view the voice transcript.</div>
          </div>
        </div>
      </div>`;

    document.getElementById('vcr-refresh').addEventListener('click', _load);
    _load();
  }

  async function _load() {
    document.getElementById('vcr-tbody').innerHTML = Util.loadingTable(6);
    let sessions;
    try {
      const r = await fetch(`/api/voice/sessions?limit=${PAGE_SIZE}&offset=${_state.page * PAGE_SIZE}`);
      sessions = await r.json();
    } catch (e) {
      document.getElementById('vcr-tbody').innerHTML = `<tr><td colspan="6">
        <div class="alert alert-error" style="margin:12px">${e.message}</div>
      </td></tr>`;
      return;
    }
    _state.sessions = sessions;
    _renderRows(sessions);
  }

  function _renderRows(sessions) {
    const tbody = document.getElementById('vcr-tbody');
    if (!sessions.length) {
      tbody.innerHTML = Util.emptyTable(6, 'No voice sessions recorded yet.');
      return;
    }
    tbody.innerHTML = sessions.map(s => `
      <tr class="vcr-row" data-id="${s.id}" style="cursor:pointer">
        <td class="td-muted">${Util.fmt.dt(s.started_at)}</td>
        <td style="font-family:monospace;font-size:12px">${s.awb || '—'}</td>
        <td>${s.language || '—'}</td>
        <td>${s.duration_seconds != null ? s.duration_seconds + 's' : '—'}</td>
        <td>${_statusBadge(s.status)}</td>
        <td>${s.outcome ? `<span class="badge badge-green">${s.outcome}</span>` : '—'}</td>
      </tr>`).join('');
    tbody.querySelectorAll('.vcr-row').forEach(row => {
      row.addEventListener('click', () => {
        tbody.querySelectorAll('.vcr-row').forEach(r => r.classList.remove('selected'));
        row.classList.add('selected');
        _showDetail(sessions.find(s => String(s.id) === row.dataset.id));
      });
    });
  }

  function _showDetail(s) {
    const card = document.getElementById('vcr-detail');
    if (!s) return;
    const transcript = s.transcript || [];
    card.innerHTML = `
      <div class="card-header">
        <div>
          <div class="card-title">🎙️ Session #${s.id}</div>
          <div style="font-size:12px;color:var(--text-muted);margin-top:4px">
            ${Util.fmt.dt(s.started_at)} · ${s.language || '—'} · ${_statusBadge(s.status)}
          </div>
        </div>
      </div>
      <div style="padding:14px">
        ${transcript.length
          ? transcript.map(e => `
            <div class="chat-bubble-wrap ${e.role==='AI'?'agent':'customer'}">
              <div class="chat-avatar ${e.role==='AI'?'agent-av':'customer-av'}">${e.role==='AI'?'AI':'C'}</div>
              <div>
                <div class="chat-bubble">
                  <div class="chat-bubble-role">${e.role==='AI'?'AI AGENT':'CUSTOMER'}</div>
                  <div>${String(e.text||'').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/\n/g,'<br>')}</div>
                </div>
                <div class="chat-ts">${Util.fmt.timeAgo(e.ts)}</div>
              </div>
            </div>`).join('')
          : `<div class="empty-state" style="padding:20px"><div class="empty-icon">🎙️</div><div class="empty-desc">No transcript available.</div></div>`}
      </div>`;
  }

  function _statusBadge(s) {
    const m = {in_progress:'badge-blue',completed:'badge-green',failed:'badge-red',abandoned:'badge-grey'};
    return `<span class="badge ${m[s]||'badge-grey'}">${s}</span>`;
  }

  return { render };
})();
