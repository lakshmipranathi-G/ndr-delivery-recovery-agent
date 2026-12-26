const Sidebar = (() => {
  let _navigate;

  function init(navigateFn) {
    _navigate = navigateFn;
    document.getElementById('sidebar-nav').addEventListener('click', e => {
      const item = e.target.closest('[data-page]');
      if (item) _navigate(item.dataset.page);
    });
    // Mobile toggle
    const toggle = document.getElementById('sidebar-toggle');
    toggle.style.display = '';
    toggle.addEventListener('click', () => {
      document.getElementById('sidebar').classList.toggle('open');
    });
  }

  function setActive(page) {
    document.querySelectorAll('.nav-item').forEach(el => {
      el.classList.toggle('active', el.dataset.page === page);
    });
  }

  return { init, setActive };
})();
