/**
 * app.js — client-side router and application bootstrap
 */

const App = (() => {
  const PAGES = {
    dashboard:     PageDashboard,
    queue:         PageQueue,
    conversations: PageConversations,
    history:       PageHistory,
    settings:      PageSettings,
    integrations:  PageIntegrations,
    shipments:     PageShipments,
    brands:        PageBrands,
    'voice-history': PageVoiceHistory,
    eval:          PageEval,
    outbound:      PageOutbound,
    analytics:     PageAnalytics,
  };

  let _currentPage = null;
  let _currentPageName = null;

  // ── Navigate ──────────────────────────────────────
  function navigate(page) {
    if (!PAGES[page]) page = 'dashboard';
    if (_currentPageName === page) return;

    _currentPageName = page;
    history.replaceState({}, '', `#${page}`);

    Sidebar.setActive(page);
    const content = document.getElementById('page-content');
    content.innerHTML = '';

    _currentPage = PAGES[page];
    _currentPage.render(content);
  }

  // ── Global search (Ctrl+K) ────────────────────────
  function _initSearch() {
    const input = document.getElementById('global-search');
    document.addEventListener('keydown', e => {
      if ((e.ctrlKey || e.metaKey) && e.key === 'k') {
        e.preventDefault();
        input.focus();
        input.select();
      }
    });
    input.addEventListener('keydown', e => {
      if (e.key === 'Enter') {
        const q = input.value.trim();
        if (q) {
          navigate('queue');
          // Let the queue page read a pending search from AppState
          AppState.pendingSearch = q;
        }
      }
    });
  }

  // ── Queue badge refresh ───────────────────────────
  async function _refreshBadge() {
    try {
      const m = await API.metrics();
      const open = m.total_conversations - m.resolved - m.rto - m.opted_out;
      const badge = document.getElementById('queue-badge');
      if (badge) badge.textContent = Math.max(0, open) || '0';
    } catch {}
  }

  // ── Boot ──────────────────────────────────────────
  function boot() {
    Sidebar.init(navigate);
    TopNav.init();
    _initSearch();

    const hash = location.hash.replace('#', '') || 'dashboard';
    navigate(hash);

    _refreshBadge();
    setInterval(_refreshBadge, 30_000);
  }

  document.addEventListener('DOMContentLoaded', boot);

  return { navigate, refreshBadge: _refreshBadge };
})();

// ── Shared application state ──────────────────────
const AppState = {
  pendingSearch: null,
  selectedConvId: null,
};

// ── Utility helpers used across pages ─────────────
const Util = {
  fmt: {
    // dt: format a UTC ISO timestamp (with Z suffix) for display in IST.
    // new Date('...Z') is unambiguously UTC; toLocaleString converts to IST.
    dt: (iso) => {
      if (!iso) return '—';
      const d = new Date(iso);
      if (isNaN(d.getTime())) return '—';
      return d.toLocaleString('en-IN', {
        timeZone: 'Asia/Kolkata',
        day:   '2-digit',
        month: 'short',
        year:  'numeric',
        hour:  '2-digit',
        minute:'2-digit',
      });
    },
    // timeAgo: relative time from now. Date.now() is always UTC ms;
    // new Date(isoWithZ) is correctly parsed as UTC — diff is accurate.
    timeAgo: (iso) => {
      if (!iso) return '';
      const d = new Date(iso);
      if (isNaN(d.getTime())) return '';
      const diff = Date.now() - d.getTime();
      const m = Math.floor(diff / 60000);
      if (m < 1) return 'just now';
      if (m < 60) return `${m}m ago`;
      const h = Math.floor(m / 60);
      if (h < 24) return `${h}h ago`;
      return `${Math.floor(h/24)}d ago`;
    },
  },

  statusBadge: (status) => {
    const map = {
      open:       ['blue',   '🔵 Open'],
      resolved:   ['green',  '✅ Resolved'],
      rto:        ['yellow', '🔄 RTO'],
      opt_out:    ['red',    '🚫 Opt-out'],
      escalated:  ['red',    '🔴 Escalated'],
      no_reply:   ['grey',   '⏳ No Reply'],
    };
    const [cls, label] = map[status] || ['grey', status];
    return `<span class="badge badge-${cls}">${label}</span>`;
  },

  reasonChip: (code) => {
    const map = {
      ADDRESS_ISSUE:              'Address Issue',
      COD_NOT_READY:              'COD Not Ready',
      CUSTOMER_NOT_REACHABLE:     'Not Reachable',
      CUSTOMER_REFUSED:           'Refused',
      FUTURE_DELIVERY_REQUESTED:  'Future Delivery',
    };
    const cls = `reason-${code || 'default'}`;
    return `<span class="reason-chip ${cls}">${map[code] || code || '—'}</span>`;
  },

  actionStatusDot: (status) => {
    const map = { success:'success', failed:'failed', uncertain:'uncertain', pending:'pending' };
    return `<span class="timeline-dot ${map[status] || ''}"></span>`;
  },

  el: (tag, cls, html) => {
    const e = document.createElement(tag);
    if (cls) e.className = cls;
    if (html !== undefined) e.innerHTML = html;
    return e;
  },

  showModal: (html) => {
    const root = document.getElementById('modal-root');
    root.innerHTML = `<div class="modal-overlay" id="modal-overlay">${html}</div>`;
    root.querySelector('#modal-overlay').addEventListener('click', (e) => {
      if (e.target.id === 'modal-overlay') Util.closeModal();
    });
  },
  closeModal: () => { document.getElementById('modal-root').innerHTML = ''; },

  confirm: (msg) => window.confirm(msg),

  loadingTable: (cols) => `<tr class="loading-row"><td colspan="${cols}">
    <div style="display:flex;align-items:center;justify-content:center;gap:10px;">
      <div class="spinner"></div><span style="color:var(--text-muted)">Loading…</span>
    </div></td></tr>`,

  emptyTable: (cols, msg = 'No records found') => `<tr><td colspan="${cols}">
    <div class="empty-state" style="padding:32px">
      <div class="empty-icon">📭</div>
      <div class="empty-title">${msg}</div>
    </div></td></tr>`,
};
