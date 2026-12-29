(() => {
  'use strict';
  const root = document.documentElement;
  const themeKey = 'quota:theme';
  // Resolve the theme before the first paint, even in a standalone file.
  let initial = true;
  try { initial = localStorage.getItem(themeKey) !== 'light'; } catch { /* dark fallback */ }
  function setTheme(dark) {
    const toggle = document.querySelector('.theme-button');
    root.dataset.theme = dark ? 'dark' : 'light';
    document.querySelector('meta[name="theme-color"]').content = dark ? '#101521' : '#f5f7fb';
    if (!toggle) return;
    toggle.title = dark ? '切换到浅色' : '切换到深色';
    toggle.setAttribute('aria-label',toggle.title);
    toggle.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true">' + (dark
      ? '<circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M2 12h2m16 0h2M5 5l1.5 1.5M17.5 17.5 19 19M5 19l1.5-1.5M17.5 6.5 19 5"/>'
      : '<path d="M20.7 13A9 9 0 0 1 11 3.3 8.8 8.8 0 1 0 20.7 13Z"/>') + '</svg>';
  }
  setTheme(initial);
  document.addEventListener('DOMContentLoaded', () => {
    setTheme(initial);
    document.querySelector('.theme-button').addEventListener('click', () => {
      setTheme(root.dataset.theme !== 'dark');
      try { localStorage.setItem(themeKey,root.dataset.theme); } catch { /* keep this page usable */ }
    });
  }, {once:true});
})();
