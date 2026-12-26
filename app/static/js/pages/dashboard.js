const PageDashboard = (() => {

  async function render(container) {
    container.innerHTML = `
      <div class="breadcrumb">
        <span>Dashboard</span>
        <span class="breadcrumb-sep">/</span>
        <span>Overview</span>
      </div>
      <div class="page-header">
        <div>
          <div class="page-title">NDR Recovery Dashboard</div>
          <div class="page-subtitle">Live overview of AI-powered delivery recovery operations</div>
        </div>
        <button class="btn btn-outline btn-sm" id="dash-refresh">🔄 Refresh</button>
      </div>

      <!-- Stats -->
      <div class="stats-grid" id="stats-grid">
        ${_loadingCards()}
      </div>

      <!-- Bottom row -->
      <div style="display:grid;grid-template-columns:1fr 320px;gap:16px">
        <!-- Recent conversations -->
        <div class="card">
          <div class="card-header">
            <span class="card-title">📋 Recent Conversations</span>
            <button class="btn btn-sm btn-ghost" id="view-all-btn">View All →</button>
          </div>
          <div class="table-wrap">
            <table>
              <thead><tr>
                <th>AWB</th><th>Brand</th><th>Reason</th><th>Status</th><th>Updated</th>
              </tr></thead>
              <tbody id="recent-tbody">
                <tr class="loading-row"><td colspan="5"><div style="display:flex;align-items:center;justify-content:center;gap:8px;padding:20px"><div class="spinner"></div></div></td></tr>
              </tbody>
            </table>
          </div>
        </div>

        <!-- Status breakdown -->
        <div class="card">
          <div class="card-header"><span class="card-title">📊 Status Breakdown</span></div>
          <div class="card-body" id="status-breakdown">
            <div style="display:flex;align-items:center;justify-content:center;padding:20px"><div class="spinner"></div></div>
          </div>
        </div>
      </div>`;

    document.getElementById('dash-refresh').addEventListener('click', () => render(container));
    document.getElementById('view-all-btn').addEventListener('click', () => App.navigate('conversations'));

    _loadData();
  }

  function _loadingCards() {
    return ['blue','purple','green','yellow'].map(c => `
      <div class="stat-card ${c}">
        <div class="stat-label"><span class="stat-icon">⏳</span> Loading…</div>
        <div class="stat-value" style="font-size:20px;color:var(--text-faint)">—</div>
      </div>`).join('');
  }

  async function _loadData() {
    let m;
    try { m = await API.metrics(); } catch (e) {
      document.getElementById('stats-grid').innerHTML = `
        <div class="alert alert-error" style="grid-column:1/-1">${e.message}</div>`;
      return;
    }

    const openCount = m.total_conversations - m.resolved - m.rto - m.opted_out;

    document.getElementById('stats-grid').innerHTML = `
      <div class="stat-card blue">
        <div class="stat-label"><span class="stat-icon">⚡</span> Active NDR Exceptions</div>
        <div class="stat-value">${Math.max(0, openCount)}</div>
        <div class="stat-sub">${m.total_conversations} total conversations</div>
      </div>
      <div class="stat-card purple">
        <div class="stat-label"><span class="stat-icon">🤖</span> AI Recovery Rate</div>
        <div class="stat-value">${m.rescue_rate_pct}%</div>
        <div class="stat-sub">${m.resolved} resolved of ${m.total_conversations}</div>
      </div>
      <div class="stat-card green">
        <div class="stat-label"><span class="stat-icon">💰</span> Recovered Revenue</div>
        ${m.resolved > 0
          ? `<div class="stat-value" style="font-size:20px">—</div>
             <div class="stat-sub stat-unavailable">Revenue data not tracked</div>`
          : `<div class="stat-unavailable">No data yet</div>`}
      </div>
      <div class="stat-card yellow">
        <div class="stat-label"><span class="stat-icon">⏱️</span> Avg Resolution Time</div>
        <div class="stat-value" style="font-size:20px">—</div>
        <div class="stat-sub stat-unavailable">Timing not tracked</div>
      </div>`;

    // Status breakdown
    const sb = document.getElementById('status-breakdown');
    const rows = [
      ['Open',     m.total_conversations - m.resolved - m.rto - m.opted_out - m.escalated - m.no_reply, 'badge-blue'],
      ['Resolved', m.resolved, 'badge-green'],
      ['Escalated',m.escalated,'badge-red'],
      ['RTO',      m.rto,      'badge-yellow'],
      ['Opted Out',m.opted_out,'badge-red'],
      ['No Reply', m.no_reply, 'badge-grey'],
    ];
    sb.innerHTML = rows.map(([label, count, cls]) => `
      <div class="detail-row">
        <span class="detail-key">${label}</span>
        <span class="badge ${cls}">${Math.max(0, count)}</span>
      </div>`).join('');

    // Recent conversations
    let convs;
    try { convs = await API.listConversations({ limit: 8 }); } catch (e) {
      document.getElementById('recent-tbody').innerHTML = Util.emptyTable(5, e.message);
      return;
    }

    const tbody = document.getElementById('recent-tbody');
    if (!convs.length) {
      tbody.innerHTML = Util.emptyTable(5, 'No conversations yet.');
      return;
    }
    tbody.innerHTML = convs.map(c => `
      <tr data-id="${c.id}" class="conv-row">
        <td><code style="font-size:11px">${c.awb}</code></td>
        <td>${c.brand || '—'}</td>
        <td>${Util.reasonChip(c.reason_code)}</td>
        <td>${Util.statusBadge(c.status)}</td>
        <td class="td-muted">${Util.fmt.timeAgo(c.updated_at)}</td>
      </tr>`).join('');

    tbody.querySelectorAll('.conv-row').forEach(row => {
      row.addEventListener('click', () => {
        AppState.selectedConvId = row.dataset.id;
        App.navigate('queue');
      });
    });
  }

  return { render };
})();
