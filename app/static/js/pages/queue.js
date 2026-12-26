/**
 * queue.js — Recovery Queue page
 * Split layout: NDR table (left) + Chat panel (right)
 */
const PageQueue = (() => {

  const PAGE_SIZE = 20;
  let _state = { page: 0, search: '', status: '', total: 0, rows: [], selectedId: null };

  function render(container) {
    container.style.padding = '0';
    container.style.overflow = 'hidden';
    container.style.height = `calc(100vh - var(--topbar-h))`;

    container.innerHTML = `
      <div class="split-layout">
        <!-- LEFT: Queue table -->
        <div class="split-left">
          <div class="breadcrumb"><span>Dashboard</span><span class="breadcrumb-sep">/</span><span>Recovery Queue</span></div>
          <div class="page-header">
            <div>
              <div class="page-title">⚡ Live NDR Exceptions &amp; AI Recovery Queue</div>
              <div class="page-subtitle">Select a row to view the full AI conversation and recovery controls</div>
            </div>
          </div>

          <!-- Filter tabs -->
          <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:12px">
            <div class="filter-tabs" id="status-tabs">
              <div class="filter-tab active" data-status="">All</div>
              <div class="filter-tab" data-status="open">Open</div>
              <div class="filter-tab" data-status="escalated">Escalated</div>
              <div class="filter-tab" data-status="resolved">Recovered</div>
              <div class="filter-tab" data-status="no_reply">No Reply</div>
              <div class="filter-tab" data-status="rto">RTO</div>
            </div>
            <div class="search-bar" style="max-width:280px;flex:1">
              <span style="color:var(--text-faint)">🔍</span>
              <input type="text" id="queue-search" placeholder="Search AWB or brand…"/>
            </div>
          </div>

          <!-- Table -->
          <div class="card">
            <div class="table-wrap">
              <table>
                <thead><tr>
                  <th>AWB / Order ID</th>
                  <th>Brand</th>
                  <th class="sortable">Failure Reason</th>
                  <th>AI Agent Status</th>
                  <th>Messages</th>
                  <th>Last Update</th>
                </tr></thead>
                <tbody id="queue-tbody">
                  ${Util.loadingTable(6)}
                </tbody>
              </table>
            </div>
            <div class="pagination" id="queue-pagination"></div>
          </div>
        </div>

        <!-- RIGHT: Chat panel -->
        <div class="split-right" id="chat-container">
        </div>
      </div>`;

    // Init chat panel
    Chat.renderEmpty(document.getElementById('chat-container'));

    // Filter tabs
    document.getElementById('status-tabs').addEventListener('click', e => {
      const tab = e.target.closest('[data-status]');
      if (!tab) return;
      document.querySelectorAll('#status-tabs .filter-tab').forEach(t => t.classList.remove('active'));
      tab.classList.add('active');
      _state.status = tab.dataset.status;
      _state.page = 0;
      _load();
    });

    // Search
    let searchTimer;
    document.getElementById('queue-search').addEventListener('input', e => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => {
        _state.search = e.target.value.trim();
        _state.page = 0;
        _load();
      }, 300);
    });

    // If navigated here with a pending search
    if (AppState.pendingSearch) {
      document.getElementById('queue-search').value = AppState.pendingSearch;
      _state.search = AppState.pendingSearch;
      AppState.pendingSearch = null;
    }

    // If navigated here with a pre-selected conversation
    if (AppState.selectedConvId) {
      _state.selectedId = AppState.selectedConvId;
      AppState.selectedConvId = null;
    }

    _load();
  }

  async function _load() {
    document.getElementById('queue-tbody').innerHTML = Util.loadingTable(6);
    let rows;
    try {
      rows = await API.listConversations({
        limit: PAGE_SIZE,
        offset: _state.page * PAGE_SIZE,
        search: _state.search || undefined,
        status: _state.status || undefined,
      });
    } catch (e) {
      document.getElementById('queue-tbody').innerHTML = `<tr><td colspan="6"><div class="alert alert-error" style="margin:12px">${e.message}</div></td></tr>`;
      return;
    }
    _state.rows = rows;
    _renderRows(rows);
    _renderPagination();

    // Auto-select if one was pre-set
    if (_state.selectedId) {
      const match = rows.find(r => r.id === _state.selectedId);
      if (match) _selectRow(match.id);
      _state.selectedId = null;
    }
  }

  function _renderRows(rows) {
    const tbody = document.getElementById('queue-tbody');
    if (!rows.length) {
      tbody.innerHTML = Util.emptyTable(6, 'No NDR records match your filters.');
      return;
    }
    tbody.innerHTML = rows.map(c => {
      const snap = c.ndr_snapshot || {};   // ConversationSummary doesn't include ndr_snapshot
      return `
        <tr data-id="${c.id}" class="queue-row${c.id === _state.selectedId ? ' selected' : ''}">
          <td>
            <div style="font-size:12px;font-weight:600;font-family:monospace">${c.awb}</div>
            <div class="td-muted" style="font-size:10px">${c.id.slice(0,8)}…</div>
          </td>
          <td>${c.brand || '—'}</td>
          <td>${Util.reasonChip(c.reason_code)}</td>
          <td>${Util.statusBadge(c.status)}${c.escalated ? ' <span class="badge badge-red">👤 Human</span>' : ''}</td>
          <td style="text-align:center">${c.message_count}</td>
          <td class="td-muted">${Util.fmt.timeAgo(c.updated_at)}</td>
        </tr>`;
    }).join('');

    tbody.querySelectorAll('.queue-row').forEach(row => {
      row.addEventListener('click', () => _selectRow(row.dataset.id));
    });
  }

  function _selectRow(id) {
    _state.selectedId = id;
    document.querySelectorAll('.queue-row').forEach(r => {
      r.classList.toggle('selected', r.dataset.id === id);
    });
    Chat.renderConversation(document.getElementById('chat-container'), id);
  }

  function _renderPagination() {
    const pg = document.getElementById('queue-pagination');
    const rows = _state.rows.length;
    if (rows < PAGE_SIZE && _state.page === 0) { pg.innerHTML = ''; return; }
    pg.innerHTML = `
      <span class="pagination-info">Page ${_state.page + 1}</span>
      <button class="page-btn" id="pg-prev" ${_state.page === 0 ? 'disabled' : ''}>‹</button>
      <button class="page-btn active">${_state.page + 1}</button>
      <button class="page-btn" id="pg-next" ${rows < PAGE_SIZE ? 'disabled' : ''}>›</button>`;
    pg.querySelector('#pg-prev')?.addEventListener('click', () => { _state.page--; _load(); });
    pg.querySelector('#pg-next')?.addEventListener('click', () => { _state.page++; _load(); });
  }

  return { render };
})();
