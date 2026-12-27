const Sidebar = (() => {
  const STORAGE_KEY = 'ndr_sidebar_collapsed';
  let _navigate;

  // ── Collapse / expand ─────────────────────────────
  function _isCollapsed() {
    return localStorage.getItem(STORAGE_KEY) === 'true';
  }

  function _applyCollapse(collapsed, animate) {
    const sidebar = document.getElementById('sidebar');
    const btn     = document.getElementById('sidebar-collapse-btn');
    if (!sidebar) return;

    if (!animate) sidebar.style.transition = 'none';
    sidebar.classList.toggle('collapsed', collapsed);
    if (!animate) {
      // Force reflow then restore transition
      sidebar.offsetWidth; // eslint-disable-line
      sidebar.style.transition = '';
    }

    if (btn) btn.title = collapsed ? 'Expand sidebar' : 'Collapse sidebar';
  }

  function toggle() {
    const collapsed = !document.getElementById('sidebar').classList.contains('collapsed');
    localStorage.setItem(STORAGE_KEY, collapsed);
    _applyCollapse(collapsed, true);
  }

  // ── Init ──────────────────────────────────────────
  function init(navigateFn) {
    _navigate = navigateFn;

    // Apply persisted state immediately (no animation on load)
    _applyCollapse(_isCollapsed(), false);

    // Wire nav clicks
    document.getElementById('sidebar-nav').addEventListener('click', e => {
      const item = e.target.closest('[data-page]');
      if (item) _navigate(item.dataset.page);
    });

    // Wire collapse button inside the sidebar
    const collapseBtn = document.getElementById('sidebar-collapse-btn');
    if (collapseBtn) collapseBtn.addEventListener('click', toggle);

    // Mobile hamburger in the topbar (kept for narrow screens)
    const mobileToggle = document.getElementById('sidebar-toggle');
    if (mobileToggle) {
      mobileToggle.style.display = '';
      mobileToggle.addEventListener('click', () => {
        document.getElementById('sidebar').classList.toggle('open');
      });
    }
  }

  // ── Highlight active page ─────────────────────────
  function setActive(page) {
    document.querySelectorAll('.nav-item').forEach(el => {
      el.classList.toggle('active', el.dataset.page === page);
    });
  }

  return { init, setActive, toggle };
})();
