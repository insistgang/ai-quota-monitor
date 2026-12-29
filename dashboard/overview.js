(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const defaults = {accountQuery:'', accountOrder:'asc', accountStatus:'all'};
  const filters = {...defaults};
  const original = new WeakMap();
  const norm = value => value.normalize('NFKC').toLowerCase().replace(/[\s·]+/g,' ').trim();
  let platform = 'all';

  function percent(card, selector) {
    const match = card.querySelector(selector)?.textContent.match(/(\d+(?:\.\d+)?)%/);
    return match ? Number(match[1]) : null;
  }

  function matchesStatus(level, status) {
    if (status === 'watch') return ['unknown','low','soon'].includes(level);
    return status === 'all' || level === status;
  }

  // The public handoff carries only the already-displayed label. The local
  // single-file report keeps that label entirely inside this document.
  function showHistory(button) {
    const label = button.querySelector('.name').textContent.trim();
    if (byId('history')) {
      location.hash = 'history';
      document.dispatchEvent(new CustomEvent('quota:account', {detail:label}));
      return;
    }
    try {
      sessionStorage.setItem('quota:once', label);
    } catch {
      location.assign('history.html#choose');
      return;
    }
    location.assign('history.html#account');
  }

  function wireAccount(card) {
    if (card.querySelector('.account-link')) return;
    const title = card.querySelector('.title-wrap');
    const labels = document.createElement('span');
    labels.className = 'title-wrap';
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'account-link';
    button.title = '查看这个账号的每日消耗';
    button.setAttribute('aria-label', '查看每日消耗 · ' + title.querySelector('.name').textContent);
    button.innerHTML = '<span class="person" aria-hidden="true"><svg viewBox="0 0 24 24">' +
      '<circle cx="12" cy="8" r="3.6"/><path d="M4.8 20c.4-3.8 3.1-6 7.2-6s6.8 2.2 7.2 6"/>' +
      '</svg></span>';
    labels.append(...title.childNodes);
    title.replaceWith(button);
    button.append(labels);
  }

  function wireSummary(grid) {
    const status = byId('accountStatus');
    if (!status.querySelector('[value="watch"]')) {
      status.add(new Option('快刷新 / 关注','watch'), 2);
    }
    const strip = grid.parentElement.querySelector('.summary-strip:not(.subs-kpi)');
    if (!strip) return;
    for (const item of strip.querySelectorAll('.kpi:not(.accent)')) {
      const key = item.classList.contains('ok') ? 'ok' : item.classList.contains('warn') ? 'watch'
        : item.classList.contains('bad') ? 'limited' : 'all';
      let button = item;
      if (item.tagName !== 'BUTTON') {
        button = document.createElement('button');
        button.type = 'button';
        button.className = item.className;
        button.dataset.summary = key;
        button.title = key === 'all' ? '显示所有账号' : '筛选这组账号，再次点击可取消';
        button.append(...item.childNodes);
        item.replaceWith(button);
      }
      button.setAttribute('aria-pressed',String(platform === 'all' && !filters.accountQuery &&
        filters.accountStatus === key));
    }
  }

  // The renderer can replace the whole overview while the user is typing.
  function apply() {
    const grid = document.querySelector('.account-grid');
    if (!grid || !byId('accountQuery')) return;
    const pills = [...document.querySelectorAll('.filter-bar [data-filter]')];
    if (!pills.some(button => button.dataset.filter === platform)) platform = 'all';
    wireSummary(grid);
    for (const [id, value] of Object.entries(filters)) {
      if (byId(id).value !== value) byId(id).value = value;
    }
    for (const button of pills) {
      const active = button.dataset.filter === platform;
      button.classList.toggle('active', active);
      button.setAttribute('aria-pressed', String(active));
    }
    const query = norm(filters.accountQuery);
    const order = filters.accountOrder;
    const cards = [...grid.querySelectorAll('.card[data-provider]')];
    let count = 0;
    for (const [i, card] of cards.entries()) {
      wireAccount(card);
      if (!original.has(card)) original.set(card,i);
      const provider = card.dataset.provider === 'argon' ? 'gemini' : card.dataset.provider;
      const source = norm(card.querySelector('.name').textContent + ' ' + card.querySelector('.pbadge').textContent + ' ' + provider);
      const match = platform === 'all' || (platform === 'attn' ? card.dataset.state === 'attn' : provider === platform);
      card.hidden = !(match && source.includes(query) && matchesStatus(card.dataset.health,filters.accountStatus));
      if (!card.hidden) count++;
    }
    const key = card => {
      if (card.dataset.health === 'unknown') return null;
      if (order === 'short') {
        return percent(card,'.sub-pct') ??
          (card.querySelector('.win-label')?.textContent.includes('周期配额') ? percent(card,'.pct') : null);
      }
      return percent(card,'.remain');
    };
    cards.sort((a,b) => {
      if (order === 'name') {
        return a.querySelector('.name').textContent.localeCompare(b.querySelector('.name').textContent,'zh-CN');
      }
      const x = key(a), y = key(b);
      if ((x == null) !== (y == null)) return x == null ? 1 : -1;
      return (x-y)*(order === 'asc' ? 1 : -1) || original.get(a) - original.get(b);
    });
    if (cards.some((card, i) => grid.children[i] !== card)) grid.replaceChildren(...cards);
    const info = byId('matchInfo');
    info.textContent = count ? '显示 ' + count + ' / ' + cards.length + ' 个账号' : '没有符合条件的账号，请调整条件或重置。';
    info.classList.toggle('empty',!count);
    info.hidden = count === cards.length;
  }

  document.addEventListener('click', event => {
    const account = event.target.closest('.account-link');
    if (account) return showHistory(account);
    const summary = event.target.closest('[data-summary]');
    const pill = event.target.closest('.filter-bar [data-filter]');
    if (summary) {
      platform = 'all';
      filters.accountQuery = '';
      filters.accountStatus = summary.getAttribute('aria-pressed') === 'true' ? 'all' : summary.dataset.summary;
    } else if (pill) platform = pill.dataset.filter;
    else if (event.target.id === 'accountReset') {
      platform = 'all';
      Object.assign(filters, defaults);
    } else return;
    apply();
  });
  document.addEventListener('input', event => {
    if (!Object.hasOwn(filters,event.target.id)) return;
    filters[event.target.id] = event.target.value;
    apply();
  });
  document.addEventListener('keydown', event => {
    const input = byId('accountQuery');
    if (!input?.getClientRects().length || event.isComposing || event.ctrlKey || event.metaKey || event.altKey) return;
    if (event.key === '/' && !event.target.matches('input,select,textarea,[contenteditable]')) {
      event.preventDefault();
      input.focus();
      input.select();
    }
  });
  window.__applyOverviewFilter = apply;
  apply();
})();
