/**
 * shipments.js — Shipment Management page (Phase 3)
 *
 * Data comes entirely from the FastAPI backend, which proxies the TMS
 * sandbox and cross-references our SQLite conversation records.
 * No TMS key, phone numbers, or other PII ever reaches this page.
 *
 * Layout:
 *   Top toolbar  — search box, reason filter, NDR status tab, refresh
 *   Main table   — sortable columns, row click opens detail drawer
 *   Detail drawer — right-side panel with full shipment info + recovery status
 *   Pagination   — page / per_page controls
 */

const PageShipments = (() => {

  // ── State ────────────────────────────────────────
  const PER_PAGE = 50;
  let _state = {
    page: 1,
    ndr_status: 'open',
    search: '',
    reason: '',
    sort_col: '',
    sort_dir: 'asc',
    rows: [],
    selectedAwb: null,
    loading: false,
  };

  // Keep a reference to the page-content container so _openDrawer /
  // _closeDrawer can toggle its overflow without querying the DOM each time.
  let _pageContainer = null;

  // ── Reason code options ──────────────────────────
  const REASON_OPTIONS = [
    ['', 'All Reasons'],
    ['CUSTOMER_NOT_REACHABLE',    'Not Reachable'],
    ['ADDRESS_ISSUE',             'Address Issue'],
    ['COD_NOT_READY',             'COD Not Ready'],
    ['CUSTOMER_REFUSED',          'Customer Refused'],
    ['FUTURE_DELIVERY_REQUESTED', 'Future Delivery'],
  ];

  // ── Render page shell ────────────────────────────
  function render(container) {
    _pageContainer = container;
    container.innerHTML = `
      <div class="breadcrumb">
        <span>Dashboard</span>
        <span class="breadcrumb-sep">/</span>
        <span>Shipment Management</span>
      </div>

      <div class="page-header">
        <div>
          <div class="page-title">🚚 Shipment Management</div>
          <div class="page-subtitle">
            Live NDR shipments from TMS · Click any row for full details and recovery status
          </div>
        </div>
        <button class="btn btn-outline btn-sm" id="ship-refresh">🔄 Refresh</button>
      </div>

      <!-- Toolbar -->
      <div class="toolbar" style="margin-bottom:14px">
        <!-- NDR status tabs -->
        <div class="filter-tabs" id="ndr-status-tabs">
          <div class="filter-tab active" data-ndr="open">Open NDRs</div>
          <div class="filter-tab" data-ndr="closed">Closed NDRs</div>
        </div>

        <!-- Reason filter -->
        <select class="form-input" id="ship-reason-filter"
                style="width:auto;min-width:160px;height:34px;padding:0 10px">
          ${REASON_OPTIONS.map(([v, l]) =>
            `<option value="${v}">${l}</option>`).join('')}
        </select>

        <!-- Search -->
        <div class="search-bar" style="max-width:300px;flex:1">
          <span style="color:var(--text-faint)">🔍</span>
          <input type="text" id="ship-search"
                 placeholder="Search AWB, brand, customer, city…"/>
        </div>

        <div class="toolbar-right">
          <span id="ship-count" style="font-size:12px;color:var(--text-muted)"></span>
        </div>
      </div>

      <!-- Split: table left, drawer right -->
      <div id="ship-layout" style="
        display:grid;
        grid-template-columns:1fr;
        gap:16px;
        transition:grid-template-columns .2s ease;
      ">
        <!-- Table card -->
        <div class="card" id="ship-table-card">
          <div class="table-wrap">
            <table id="ship-table">
              <thead>
                <tr>
                  <th class="sortable" data-col="awb">AWB / NDR ID</th>
                  <th class="sortable" data-col="brand">Brand</th>
                  <th class="sortable" data-col="reason_code">Failure Reason</th>
                  <th class="sortable" data-col="city">City</th>
                  <th>Items</th>
                  <th class="sortable" data-col="payment_mode">Payment</th>
                  <th class="sortable" data-col="attempt_no">Attempt</th>
                  <th class="sortable" data-col="attempted_at">Last Attempt</th>
                  <th>Recovery Status</th>
                </tr>
              </thead>
              <tbody id="ship-tbody">
                ${Util.loadingTable(9)}
              </tbody>
            </table>
          </div>
          <div class="pagination" id="ship-pagination"></div>
        </div>

        <!-- Detail drawer (hidden until a row is selected) -->
        <div id="ship-drawer" style="display:none"></div>
      </div>`;

    _wireToolbar();
    _load();
  }

  // ── Wire toolbar events ──────────────────────────
  function _wireToolbar() {
    document.getElementById('ship-refresh').addEventListener('click', () => {
      _state.page = 1;
      _load();
    });

    // NDR status tabs
    document.getElementById('ndr-status-tabs').addEventListener('click', e => {
      const tab = e.target.closest('[data-ndr]');
      if (!tab) return;
      document.querySelectorAll('#ndr-status-tabs .filter-tab')
              .forEach(t => t.classList.remove('active'));
      tab.classList.add('active');
      _state.ndr_status = tab.dataset.ndr;
      _state.page = 1;
      _closeDrawer();
      _load();
    });

    // Reason filter
    document.getElementById('ship-reason-filter').addEventListener('change', e => {
      _state.reason = e.target.value;
      _state.page = 1;
      _load();
    });

    // Search (debounced 300 ms)
    let _searchTimer;
    document.getElementById('ship-search').addEventListener('input', e => {
      clearTimeout(_searchTimer);
      _searchTimer = setTimeout(() => {
        _state.search = e.target.value.trim();
        _state.page = 1;
        _load();
      }, 300);
    });

    // Column sort
    document.getElementById('ship-table').addEventListener('click', e => {
      const th = e.target.closest('th.sortable');
      if (!th) return;
      const col = th.dataset.col;
      if (_state.sort_col === col) {
        _state.sort_dir = _state.sort_dir === 'asc' ? 'desc' : 'asc';
      } else {
        _state.sort_col = col;
        _state.sort_dir = 'asc';
      }
      _renderRows(_state.rows);
      _updateSortHeaders();
    });
  }

  // ── Load from API ────────────────────────────────
  async function _load() {
    if (_state.loading) return;
    _state.loading = true;
    document.getElementById('ship-tbody').innerHTML = Util.loadingTable(9);
    document.getElementById('ship-count').textContent = '';

    let rows;
    try {
      rows = await API.listShipments({
        page:       _state.page,
        per_page:   PER_PAGE,
        ndr_status: _state.ndr_status,
        search:     _state.search  || undefined,
        reason:     _state.reason  || undefined,
      });
    } catch (err) {
      document.getElementById('ship-tbody').innerHTML = `
        <tr><td colspan="9">
          <div class="alert alert-error" style="margin:12px">${_esc(err.message)}</div>
        </td></tr>`;
      _state.loading = false;
      return;
    }

    _state.rows = rows;
    _state.loading = false;
    _renderRows(rows);
    _renderPagination(rows.length);
    document.getElementById('ship-count').textContent =
      `${rows.length} shipment${rows.length !== 1 ? 's' : ''} on this page`;

    // Reselect previously selected row if it's still in the page
    if (_state.selectedAwb) {
      const tr = document.querySelector(`[data-awb="${_state.selectedAwb}"]`);
      if (tr) tr.classList.add('selected');
      else _closeDrawer();
    }
  }

  // ── Render rows ──────────────────────────────────
  function _renderRows(rows) {
    const tbody = document.getElementById('ship-tbody');
    if (!rows.length) {
      tbody.innerHTML = Util.emptyTable(9,
        _state.search || _state.reason
          ? 'No shipments match your filters.'
          : 'No NDR shipments found.');
      return;
    }

    // Apply client-side sort
    const sorted = _sortedRows(rows);

    tbody.innerHTML = sorted.map(s => `
      <tr data-awb="${_esc(s.awb)}"
          class="ship-row${s.awb === _state.selectedAwb ? ' selected' : ''}">
        <td>
          <div style="font-weight:600;font-size:12px;font-family:monospace">${_esc(s.awb)}</div>
          <div class="td-muted" style="font-size:10px">${_esc(s.ndr_id)}</div>
        </td>
        <td>${_esc(s.brand || '—')}</td>
        <td>${Util.reasonChip(s.reason_code)}</td>
        <td>${_esc(s.city || '—')}</td>
        <td style="max-width:140px">
          ${(s.items || []).map(i =>
            `<span style="font-size:11px;display:block">${_esc(i.name || '')} ×${i.qty || 1}</span>`
          ).join('') || '—'}
        </td>
        <td>${_paymentBadge(s.payment_mode)}</td>
        <td style="text-align:center">
          <span class="badge badge-grey">#${s.attempt_no ?? '—'}</span>
        </td>
        <td class="td-muted">${Util.fmt.timeAgo(s.attempted_at)}</td>
        <td>${_recoveryBadge(s)}</td>
      </tr>`).join('');

    tbody.querySelectorAll('.ship-row').forEach(row => {
      row.addEventListener('click', () => _selectRow(row.dataset.awb));
    });
  }

  // ── Sort helpers ─────────────────────────────────
  function _sortedRows(rows) {
    if (!_state.sort_col) return rows;
    return [...rows].sort((a, b) => {
      const av = (a[_state.sort_col] ?? '').toString().toLowerCase();
      const bv = (b[_state.sort_col] ?? '').toString().toLowerCase();
      const cmp = av < bv ? -1 : av > bv ? 1 : 0;
      return _state.sort_dir === 'asc' ? cmp : -cmp;
    });
  }

  function _updateSortHeaders() {
    document.querySelectorAll('#ship-table thead th.sortable').forEach(th => {
      const col = th.dataset.col;
      const icon = col === _state.sort_col
        ? (_state.sort_dir === 'asc' ? ' ↑' : ' ↓')
        : '';
      // Strip previous arrow, add new
      th.textContent = th.textContent.replace(/ [↑↓]$/, '') + icon;
    });
  }

  // ── Pagination ───────────────────────────────────
  function _renderPagination(rowCount) {
    const pg = document.getElementById('ship-pagination');
    if (rowCount < PER_PAGE && _state.page === 1) { pg.innerHTML = ''; return; }
    pg.innerHTML = `
      <span class="pagination-info">Page ${_state.page}</span>
      <button class="page-btn" id="spg-prev"
        ${_state.page === 1 ? 'disabled' : ''}>‹</button>
      <button class="page-btn active">${_state.page}</button>
      <button class="page-btn" id="spg-next"
        ${rowCount < PER_PAGE ? 'disabled' : ''}>›</button>`;
    pg.querySelector('#spg-prev')?.addEventListener('click', () => {
      _state.page--;
      _closeDrawer();
      _load();
    });
    pg.querySelector('#spg-next')?.addEventListener('click', () => {
      _state.page++;
      _closeDrawer();
      _load();
    });
  }

  // ── Row selection → detail drawer ────────────────
  function _selectRow(awb) {
    _state.selectedAwb = awb;
    // Highlight selected row
    document.querySelectorAll('.ship-row').forEach(r =>
      r.classList.toggle('selected', r.dataset.awb === awb));
    _openDrawer(awb);
  }

  function _openDrawer(awb) {
    const layout = document.getElementById('ship-layout');
    const drawer = document.getElementById('ship-drawer');

    // Mirror the queue page pattern: lock page-content so the split grid
    // fills the viewport, then each column scrolls independently.
    if (_pageContainer) {
      _pageContainer.style.overflow = 'hidden';
      _pageContainer.style.padding  = '0';
    }

    // Activate the CSS rules that give ship-layout a fixed height and make
    // the table card and drawer independent scroll containers.
    layout.classList.add('drawer-open');
    layout.style.gridTemplateColumns = '1fr 400px';
    drawer.style.display = '';

    _loadDrawer(awb);
  }

  function _closeDrawer() {
    _state.selectedAwb = null;
    const layout = document.getElementById('ship-layout');
    const drawer = document.getElementById('ship-drawer');

    // Restore normal page scroll.
    if (_pageContainer) {
      _pageContainer.style.overflow = '';
      _pageContainer.style.padding  = '';
    }

    if (layout) {
      layout.classList.remove('drawer-open');
      layout.style.gridTemplateColumns = '1fr';
    }
    if (drawer) { drawer.style.display = 'none'; drawer.innerHTML = ''; }
    document.querySelectorAll('.ship-row').forEach(r => r.classList.remove('selected'));
  }

  async function _loadDrawer(awb) {
    const drawer = document.getElementById('ship-drawer');
    drawer.innerHTML = `
      <div class="card">
        <div class="card-header">
          <span class="card-title">📦 Shipment Detail</span>
          <button class="btn btn-sm btn-ghost" id="drawer-close">✕ Close</button>
        </div>
        <div class="card-body">
          <div style="display:flex;align-items:center;gap:10px;padding:20px 0">
            <div class="spinner"></div>
            <span style="color:var(--text-muted)">Loading shipment detail…</span>
          </div>
        </div>
      </div>`;
    document.getElementById('drawer-close')
            ?.addEventListener('click', _closeDrawer);

    let detail;
    try {
      detail = await API.getShipment(awb);
    } catch (err) {
      const body = drawer.querySelector('.card-body');
      body.innerHTML = `<div class="alert alert-error">${_esc(err.message)}</div>`;
      return;
    }

    _renderDrawer(drawer, detail);
  }

  function _renderDrawer(drawer, d) {
    const itemsHtml = (d.items || []).map(i =>
      `<div class="detail-row">
         <span class="detail-key">${_esc(i.sku || '—')}</span>
         <span class="detail-val">${_esc(i.name || '—')} × ${i.qty || 1}</span>
       </div>`).join('') || '<div class="detail-row"><span class="detail-key">—</span></div>';

    const timelineHtml = (d.tms_timeline || []).length
      ? `<div class="timeline" style="margin-top:4px">
           ${(d.tms_timeline || []).map(t => `
             <div class="timeline-item">
               <div class="timeline-dot"></div>
               <div class="timeline-time">${Util.fmt.dt(t.timestamp || t.at || '')}</div>
               <div class="timeline-title">${_esc(t.status || t.event || '—')}</div>
               ${t.remark ? `<div class="timeline-desc">${_esc(t.remark)}</div>` : ''}
             </div>`).join('')}
         </div>`
      : `<div style="font-size:12px;color:var(--text-faint);padding:8px 0">
           No timeline events available.
         </div>`;

    // Recovery status section
    let recoveryHtml = '';
    if (d.conversation_id) {
      recoveryHtml = `
        <div class="detail-row">
          <span class="detail-key">Recovery Status</span>
          <span class="detail-val">${Util.statusBadge(d.conversation_status || 'open')}</span>
        </div>
        <div class="detail-row">
          <span class="detail-key">Messages</span>
          <span class="detail-val">${d.message_count}</span>
        </div>
        <div class="detail-row">
          <span class="detail-key">Escalated</span>
          <span class="detail-val">${d.escalated
            ? '<span class="badge badge-red">👤 Human</span>'
            : '<span class="badge badge-purple">🤖 AI</span>'}</span>
        </div>
        <div style="margin-top:10px;display:flex;gap:8px;flex-wrap:wrap">
          <button class="btn btn-accent btn-sm" id="btn-open-chat">
            💬 Open AI Chat
          </button>
          <button class="btn btn-outline btn-sm" id="btn-open-conv">
            ⚡ View in Recovery Queue
          </button>
        </div>`;
    } else {
      recoveryHtml = `
        <div class="alert alert-info" style="margin-top:4px;font-size:12px">
          No recovery conversation started yet for this shipment.
        </div>
        <div style="margin-top:10px">
          <button class="btn btn-accent btn-sm" id="btn-start-chat">
            🤖 Start AI Recovery Chat
          </button>
        </div>`;
    }

    drawer.innerHTML = `
      <div class="card">
        <!-- Header -->
        <div class="card-header">
          <div>
            <div class="card-title">📦 ${_esc(d.awb)}</div>
            <div style="margin-top:4px;display:flex;gap:6px;flex-wrap:wrap">
              ${Util.reasonChip(d.reason_code)}
              ${_paymentBadge(d.payment_mode)}
              ${d.tms_status
                ? `<span class="badge badge-grey">TMS: ${_esc(d.tms_status)}</span>`
                : ''}
            </div>
          </div>
          <button class="btn btn-sm btn-ghost" id="drawer-close">✕</button>
        </div>

        <div style="padding:14px 18px;display:flex;flex-direction:column;gap:16px">

          <!-- Basic info -->
          <div>
            <div style="font-size:11px;font-weight:700;color:var(--text-muted);
                        text-transform:uppercase;letter-spacing:.5px;margin-bottom:8px">
              Shipment Info
            </div>
            <div class="detail-row">
              <span class="detail-key">NDR ID</span>
              <span class="detail-val"><code>${_esc(d.ndr_id || '—')}</code></span>
            </div>
            <div class="detail-row">
              <span class="detail-key">Brand</span>
              <span class="detail-val">${_esc(d.brand || '—')}</span>
            </div>
            <div class="detail-row">
              <span class="detail-key">Attempt No.</span>
              <span class="detail-val">#${d.attempt_no ?? '—'}</span>
            </div>
            <div class="detail-row">
              <span class="detail-key">Last Attempted</span>
              <span class="detail-val">${Util.fmt.dt(d.attempted_at)}</span>
            </div>
            <div class="detail-row">
              <span class="detail-key">Courier Remark</span>
              <span class="detail-val"
                    style="font-style:italic;color:var(--text-muted)">
                ${_esc(d.courier_remark || '—')}
              </span>
            </div>
          </div>

          <!-- Delivery address -->
          <div>
            <div style="font-size:11px;font-weight:700;color:var(--text-muted);
                        text-transform:uppercase;letter-spacing:.5px;margin-bottom:8px">
              Delivery Address
            </div>
            <div class="detail-row">
              <span class="detail-key">Line 1</span>
              <span class="detail-val">${_esc(d.address_line1 || '—')}</span>
            </div>
            <div class="detail-row">
              <span class="detail-key">City</span>
              <span class="detail-val">${_esc(d.address_city || '—')}</span>
            </div>
            <div class="detail-row">
              <span class="detail-key">Pincode</span>
              <span class="detail-val">${_esc(d.address_pincode || '—')}</span>
            </div>
          </div>

          <!-- Items -->
          <div>
            <div style="font-size:11px;font-weight:700;color:var(--text-muted);
                        text-transform:uppercase;letter-spacing:.5px;margin-bottom:8px">
              Items
            </div>
            ${itemsHtml}
          </div>

          <!-- TMS Timeline -->
          <div>
            <div style="font-size:11px;font-weight:700;color:var(--text-muted);
                        text-transform:uppercase;letter-spacing:.5px;margin-bottom:4px">
              TMS Event Timeline
            </div>
            ${timelineHtml}
          </div>

          <!-- Recovery -->
          <div>
            <div style="font-size:11px;font-weight:700;color:var(--text-muted);
                        text-transform:uppercase;letter-spacing:.5px;margin-bottom:8px">
              Recovery Status
            </div>
            ${recoveryHtml}
          </div>

        </div>
      </div>`;

    document.getElementById('drawer-close')?.addEventListener('click', _closeDrawer);

    // Open in queue — navigate to recovery queue with this conversation pre-selected
    if (d.conversation_id) {
      document.getElementById('btn-open-conv')?.addEventListener('click', () => {
        AppState.selectedConvId = d.conversation_id;
        App.navigate('queue');
      });

      // Open AI Chat inline in the shipments page
      document.getElementById('btn-open-chat')?.addEventListener('click', () => {
        // Replace the drawer content with the full chat panel
        const chatContainer = document.getElementById('ship-drawer');
        Chat.renderConversation(chatContainer, d.conversation_id);
      });
    }

    // Start a brand-new AI recovery conversation
    document.getElementById('btn-start-chat')?.addEventListener('click', async () => {
      const btn = document.getElementById('btn-start-chat');
      if (btn) { btn.disabled = true; btn.textContent = '⏳ Starting…'; }
      const chatContainer = document.getElementById('ship-drawer');
      await Chat.startFromAwb(chatContainer, d.awb, {
        brand: d.brand,
        reason_code: d.reason_code,
        city: d.address_city,
      });
    });
  }

  // ── Badge helpers ────────────────────────────────
  function _paymentBadge(mode) {
    if (!mode || mode === 'unknown') return `<span class="badge badge-grey">—</span>`;
    if (mode.toUpperCase() === 'COD')
      return `<span class="badge badge-yellow">💵 COD</span>`;
    if (mode.toLowerCase() === 'prepaid')
      return `<span class="badge badge-green">💳 Prepaid</span>`;
    return `<span class="badge badge-grey">${_esc(mode)}</span>`;
  }

  function _recoveryBadge(s) {
    if (!s.conversation_id)
      return `<span class="badge badge-grey">Not Started</span>`;
    if (s.escalated)
      return `<span class="badge badge-red">👤 Escalated</span>`;
    return Util.statusBadge(s.conversation_status || 'open');
  }

  function _esc(str) {
    return String(str ?? '')
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;');
  }

  return { render };
})();
