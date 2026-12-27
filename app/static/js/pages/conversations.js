/**
 * conversations.js — AI Conversations page
 * Full history, persistent across refresh, browseable.
 */
const PageConversations = (() => {

  const PAGE_SIZE = 15;
  let _state = { page: 0, search: '', status: '', selectedId: null };

  function render(container) {
    container.innerHTML = `
      <div class="breadcrumb"><span>Dashboard</span><span class="breadcrumb-sep">/</span><span>AI Conversations</span></div>
      <div class="page-header">
        <div>
          <div class="page-title">💬 AI Conversations</div>
          <div class="page-subtitle">Complete history of all AI-driven recovery conversations, persisted in the database</div>
        </div>
      </div>

      <div style="display:grid;grid-template-columns:320px 1fr;gap:16px;height:calc(100vh - 220px);overflow:hidden">
        <!-- Conversation list -->
        <div class="card" style="display:flex;flex-direction:column;overflow:hidden">
          <div class="card-header" style="flex-shrink:0">
            <span class="card-title">All Conversations</span>
          </div>
          <div style="padding:10px;border-bottom:1px solid var(--border);flex-shrink:0">
            <div class="search-bar">
              <span style="color:var(--text-faint)">🔍</span>
              <input type="text" id="conv-search" placeholder="Search AWB or brand…"/>
            </div>
            <div class="filter-tabs" style="margin-top:8px" id="conv-status-tabs">
              <div class="filter-tab active" data-status="">All</div>
              <div class="filter-tab" data-status="open">Open</div>
              <div class="filter-tab" data-status="resolved">Resolved</div>
              <div class="filter-tab" data-status="no_reply">No Reply</div>
              <div class="filter-tab" data-status="escalated">Escalated</div>
              <div class="filter-tab" data-status="rto">RTO</div>
              <div class="filter-tab" data-status="opt_out">Opt-out</div>
            </div>
          </div>
          <div id="conv-list" style="flex:1;overflow-y:auto"></div>
          <div class="pagination" id="conv-pagination" style="flex-shrink:0"></div>
        </div>

        <!-- Conversation detail -->
        <div class="card" style="display:flex;flex-direction:column;overflow:hidden" id="conv-detail-card">
          <div class="chat-no-selection" style="height:100%">
            <div class="icon">💬</div>
            <div class="empty-title">Select a conversation</div>
            <div class="empty-desc">Pick a conversation from the list to view the full message history.</div>
          </div>
        </div>
      </div>`;

    // Filter tabs
    document.getElementById('conv-status-tabs').addEventListener('click', e => {
      const tab = e.target.closest('[data-status]');
      if (!tab) return;
      document.querySelectorAll('#conv-status-tabs .filter-tab').forEach(t => t.classList.remove('active'));
      tab.classList.add('active');
      _state.status = tab.dataset.status;
      _state.page = 0;
      _loadList();
    });

    let timer;
    document.getElementById('conv-search').addEventListener('input', e => {
      clearTimeout(timer);
      timer = setTimeout(() => {
        _state.search = e.target.value.trim();
        _state.page = 0;
        _loadList();
      }, 300);
    });

    _loadList();
  }

  async function _loadList() {
    const list = document.getElementById('conv-list');
    list.innerHTML = `<div style="display:flex;align-items:center;justify-content:center;padding:24px"><div class="spinner"></div></div>`;

    let rows;
    try {
      rows = await API.listConversations({
        limit: PAGE_SIZE,
        offset: _state.page * PAGE_SIZE,
        search: _state.search || undefined,
        status: _state.status || undefined,
      });
    } catch (e) {
      list.innerHTML = `<div class="alert alert-error" style="margin:12px">${e.message}</div>`;
      return;
    }

    if (!rows.length) {
      list.innerHTML = `<div class="empty-state" style="padding:24px">
        <div class="empty-icon">📭</div>
        <div class="empty-title">No conversations</div>
      </div>`;
      _renderPagination(0);
      return;
    }

    list.innerHTML = rows.map(c => `
      <div class="conv-list-item" data-id="${c.id}" style="
        padding:11px 14px; cursor:pointer; border-bottom:1px solid var(--border);
        transition:background .15s;
        ${c.id === _state.selectedId ? 'background:var(--purple-light);' : ''}
      ">
        <div style="display:flex;align-items:flex-start;justify-content:space-between;gap:6px">
          <div>
            <div style="font-size:12px;font-weight:600;font-family:monospace">${c.awb}</div>
            <div style="font-size:11px;color:var(--text-muted)">${c.brand || '—'} · ${Util.fmt.timeAgo(c.updated_at)}</div>
          </div>
          ${Util.statusBadge(c.status)}
        </div>
        <div style="margin-top:4px;display:flex;gap:4px;align-items:center">
          ${Util.reasonChip(c.reason_code)}
          <span style="font-size:10px;color:var(--text-faint)">${c.message_count} msg${c.message_count!==1?'s':''}</span>
        </div>
      </div>`).join('');

    list.querySelectorAll('.conv-list-item').forEach(el => {
      el.addEventListener('mouseenter', () => { if (el.dataset.id !== _state.selectedId) el.style.background = 'var(--bg)'; });
      el.addEventListener('mouseleave', () => { if (el.dataset.id !== _state.selectedId) el.style.background = ''; });
      el.addEventListener('click', () => {
        _state.selectedId = el.dataset.id;
        list.querySelectorAll('.conv-list-item').forEach(i => {
          i.style.background = i.dataset.id === _state.selectedId ? 'var(--purple-light)' : '';
        });
        _loadDetail(_state.selectedId);
      });
    });

    _renderPagination(rows.length);
  }

  function _renderPagination(rowCount) {
    const pg = document.getElementById('conv-pagination');
    if (!pg) return;
    if (rowCount < PAGE_SIZE && _state.page === 0) { pg.innerHTML=''; return; }
    pg.innerHTML = `
      <span class="pagination-info">Page ${_state.page+1}</span>
      <button class="page-btn" id="cpg-prev" ${_state.page===0?'disabled':''}>‹</button>
      <button class="page-btn active">${_state.page+1}</button>
      <button class="page-btn" id="cpg-next" ${rowCount<PAGE_SIZE?'disabled':''}>›</button>`;
    pg.querySelector('#cpg-prev')?.addEventListener('click', () => { _state.page--; _loadList(); });
    pg.querySelector('#cpg-next')?.addEventListener('click', () => { _state.page++; _loadList(); });
  }

  async function _loadDetail(id) {
    const card = document.getElementById('conv-detail-card');
    card.innerHTML = `<div style="display:flex;align-items:center;justify-content:center;height:100%"><div class="spinner"></div></div>`;

    let detail;
    try { detail = await API.getConversation(id); }
    catch (e) { card.innerHTML = `<div class="alert alert-error" style="margin:16px">${e.message}</div>`; return; }

    const snap = detail.ndr_snapshot || {};
    const customerName = snap.customer?.name || 'Customer';

    card.innerHTML = `
      <div style="display:flex;flex-direction:column;height:100%;overflow:hidden">
        <!-- Header -->
        <div class="card-header" style="flex-shrink:0">
          <div>
            <div style="font-weight:700;font-size:14px">${customerName} · <code style="font-size:12px">${detail.awb}</code></div>
            <div style="display:flex;gap:6px;margin-top:4px;flex-wrap:wrap">
              ${Util.statusBadge(detail.status)}
              ${Util.reasonChip(detail.reason_code)}
              <span class="badge badge-grey">${detail.brand || '—'}</span>
              ${detail.escalated ? '<span class="badge badge-red">👤 Human Control</span>' : ''}
            </div>
          </div>
          <button class="btn btn-sm btn-outline" onclick="App.navigate('queue')">Open in Queue →</button>
        </div>

        <!-- Messages -->
        <div style="flex:1;overflow-y:auto;padding:14px;display:flex;flex-direction:column;gap:10px" id="cv-messages">
        </div>

        <!-- Actions timeline -->
        ${detail.actions.length ? `
        <div style="border-top:1px solid var(--border);padding:14px;flex-shrink:0;max-height:160px;overflow-y:auto">
          <div style="font-size:11px;font-weight:700;color:var(--text-muted);text-transform:uppercase;margin-bottom:8px">TMS Actions</div>
          <div class="timeline">
            ${detail.actions.map(a => `
              <div class="timeline-item">
                <div class="timeline-dot ${a.status}"></div>
                <div class="timeline-time">${Util.fmt.dt(a.created_at)}</div>
                <div class="timeline-title">${a.action_type}</div>
                <div class="timeline-desc">${a.status}${a.notes ? ' · ' + a.notes : ''}</div>
              </div>`).join('')}
          </div>
        </div>` : ''}
      </div>`;

    // Populate messages
    const msgBox = document.getElementById('cv-messages');
    if (!detail.messages.length) {
      msgBox.innerHTML = `<div class="empty-state" style="padding:16px"><div class="empty-icon">💬</div><div class="empty-desc">No messages.</div></div>`;
    } else {
      detail.messages.forEach(m => {
        const isAgent = m.role === 'agent';
        const wrap = document.createElement('div');
        wrap.className = `chat-bubble-wrap ${isAgent ? 'agent' : 'customer'}`;
        wrap.innerHTML = `
          <div class="chat-avatar ${isAgent ? 'agent-av' : 'customer-av'}">${isAgent ? 'AI' : 'C'}</div>
          <div>
            <div class="chat-bubble">
              <div class="chat-bubble-role">${isAgent ? 'AI AGENT' : 'CUSTOMER'}</div>
              <div>${m.text.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/\n/g,'<br>')}</div>
            </div>
            <div class="chat-ts">${Util.fmt.dt(m.created_at)}</div>
          </div>`;
        msgBox.appendChild(wrap);
      });
      msgBox.scrollTop = msgBox.scrollHeight;
    }
  }

  return { render };
})();
