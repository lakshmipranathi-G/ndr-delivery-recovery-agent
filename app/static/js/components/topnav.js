const TopNav = (() => {
  function init() {
    document.getElementById('notif-btn').addEventListener('click', () => {
      alert('No new notifications.');
    });
  }
  return { init };
})();
