/**
 * history.js — History & Audit page
 * Shows all action_records surfaced through conversation detail API.
 */
const PageHistory = (() => {

  const PAGE_SIZE = 20;
  let _state = { page: 0, search: '', allConvs: [] };

  function render(container) {
    container.innerHTML = `
      <div class="breadcrumb"><span>Dashboard</span><span class="breadcrumb-sep">/</span><span>History &amp; Audit</span></div>
      <div class="page-header">
        <div>
          <div class="page-title">🕓 History &amp; Audit</div>
          <div class="page-subtitle">Complete audit trail of all recovery actions executed via TMS</div>
        </div>
        <button class="btn btn-sm btn-outline" id="hist-refresh">🔄 Refresh</button>
      </div>

      <div class="card">
        <div class="card-header">
          <span class="card-title">Recovery Action Log</span>
          <div class="search-bar" style="max-width:280px">
            <span style="color:var(--text-faint)">🔍</span>
            <input type="text" id="hist-search" placeholder="Search AWB or action type…"/>
          </div>
        </div>
        <div class="table-wrap">
          <table>
            <thead><tr>
              <th>Timestamp</th>
              <th>AWB</th>
              <th>Action</th>
              <th>Operator</th>
              <th>TMS Status</th>
              <th>Details</th>
            </tr></thead>
            <tbody id="hist-tbody">${Util.loadingTable(6)}</tbody>
          </table>
        </div>
        <div class="pagination" id="hist-pagination"></div>
      </div>`;

    document.getElementById('hist-refresh').addEventListener('click', () => { _state.page=0; _load(); });
    let timer;
    document.getElementById('hist-search').addEventListener('input', e => {
      clearTimeout(timer);
      timer = setTimeout(() => { _state.search = e.target.value.trim(); _render(); }, 250);
    });

    _load();
  }

  async function _load() {
    document.getElementById('hist-tbody').innerHTML = Util.loadingTable(6);
    // We fetch all conversations then expand their actions
    let convs;
    try { convs = await API.listConversations({ limit: 200 }); }
    catch (e) {
      document.getElementById('hist-tbody').innerHTML = `<tr><td colspan="6"><div class="alert alert-error" style="margin:12px">${e.message}</div></td></tr>`;
      return;
    }

    // For conversations with actions, we need detail — but we only have summaries here.
    // Build audit rows from summaries first; enrich on click.
    // A lightweight approach: fetch detail for all convs that have actions in bulk.
    // We parallelize with a small concurrency limit to avoid rate-spamming the API.
    const withActions = convs.filter(c => c.message_count > 1);
    const details = [];
    const CHUNK = 8;
    for (let i = 0; i < withActions.length; i += CHUNK) {
      const chunk = withActions.slice(i, i + CHUNK);
      const results = await Promise.allSettled(chunk.map(c => API.getConversation(c.id)));
      results.forEach((r, idx) => {
        if (r.status === 'fulfilled') details.push({ conv: chunk[idx], detail: r.value });
      });
    }

    // Flatten action records
    const rows = [];
    details.forEach(({ conv, detail }) => {
      (detail.actions || []).forEach(a => {
        rows.push({
          ts: a.created_at,
          awb: detail.awb,
          conv_id: detail.id,
          brand: detail.brand,
          action_type: a.action_type,
          status: a.status,
          payload: a.payload,
          notes: a.notes,
          escalated: detail.escalated,
        });
      });
    });

    // Sort newest first
    rows.sort((a,b) => (b.ts || '').localeCompare(a.ts || ''));
    _state.allConvs = rows;
    _state.page = 0;
    _render();
  }

  function _render() {
    const q = _state.search.toLowerCase();
    const filtered = q
      ? _state.allConvs.filter(r => r.awb.toLowerCase().includes(q) || r.action_type.toLowerCase().includes(q))
      : _state.allConvs;

    const start = _state.page * PAGE_SIZE;
    const page = filtered.slice(start, start + PAGE_SIZE);
    const tbody = document.getElementById('hist-tbody');

    if (!filtered.length) {
      tbody.innerHTML = Util.emptyTable(6, 'No audit records found.');
      document.getElementById('hist-pagination').innerHTML = '';
      return;
    }

    tbody.innerHTML = page.map(r => {
      const actionMap = {
        reattempt:'✅ Reattempt', address_update:'📍 Address Update',
        prepaid:'💳 Switch Prepaid', rto:'🔄 RTO', opt_out:'🚫 Opt-out',
      };
      const pStr = r.payload ? Object.entries(r.payload).filter(([,v])=>v).map(([k,v])=>`${k}: ${v}`).join(', ') : '—';
      return `
        <tr class="hist-row" data-id="${r.conv_id}" style="cursor:pointer">
          <td class="td-muted">${Util.fmt.dt(r.ts)}</td>
          <td><code style="font-size:11px">${r.awb}</code></td>
          <td>${actionMap[r.action_type] || r.action_type}</td>
          <td>${r.escalated ? '<span class="badge badge-red">👤 Human</span>' : '<span class="badge badge-purple">🤖 AI</span>'}</td>
          <td>
            <span class="badge ${r.status==='success'?'badge-green':r.status==='failed'?'badge-red':r.status==='uncertain'?'badge-yellow':'badge-grey'}">
              ${r.status}
            </span>
          </td>
          <td class="td-muted" style="max-width:200px;overflow:hidden;text-overflow:ellipsis;white-space:nowrap" title="${pStr}">${pStr}</td>
        </tr>
        ${r.notes ? `<tr><td colspan="6" style="padding:0 14px 8px;font-size:11px;color:var(--red)">⚠️ ${r.notes}</td></tr>` : ''}`;
    }).join('');

    // Click → open conversation in queue
    tbody.querySelectorAll('.hist-row').forEach(row => {
      row.addEventListener('click', () => {
        AppState.selectedConvId = row.dataset.id;
        App.navigate('queue');
      });
    });

    // Pagination
    const pg = document.getElementById('hist-pagination');
    const totalPages = Math.ceil(filtered.length / PAGE_SIZE);
    if (totalPages <= 1) { pg.innerHTML=''; return; }
    pg.innerHTML = `
      <span class="pagination-info">${start+1}–${Math.min(start+PAGE_SIZE, filtered.length)} of ${filtered.length}</span>
      <button class="page-btn" id="hpg-prev" ${_state.page===0?'disabled':''}>‹</button>
      <span style="font-size:12px;color:var(--text-muted)">Page ${_state.page+1} / ${totalPages}</span>
      <button class="page-btn" id="hpg-next" ${_state.page>=totalPages-1?'disabled':''}>›</button>`;
    pg.querySelector('#hpg-prev')?.addEventListener('click', () => { _state.page--; _render(); });
    pg.querySelector('#hpg-next')?.addEventListener('click', () => { _state.page++; _render(); });
  }

  return { render };
})();
