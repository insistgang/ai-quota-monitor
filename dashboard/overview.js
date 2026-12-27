(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const filters = {accountQuery:'', accountOrder:'asc', accountStatus:'all'};
  const original = new WeakMap();
  const norm = value => value.normalize('NFKC').toLowerCase().replace(/[\s·]+/g,' ').trim();
  let platform = 'all';

  function percent(card, selector) {
    const match = card.querySelector(selector)?.textContent.match(/(\d+(?:\.\d+)?)%/);
    return match ? Number(match[1]) : null;
  }

  // Keep the user's selection when the hourly update replaces the dashboard DOM.
  function apply() {
    const grid = document.querySelector('.account-grid');
    if (!grid || !byId('accountQuery')) return;
    for (const [id, value] of Object.entries(filters)) {
      if (byId(id).value !== value) byId(id).value = value;
    }
    const pills = [...document.querySelectorAll('.filter-bar [data-filter]')];
    if (!pills.some(button => button.dataset.filter === platform)) platform = 'all';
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
      if (!original.has(card)) original.set(card,i);
      const provider = card.dataset.provider === 'argon' ? 'gemini' : card.dataset.provider;
      const source = norm(card.querySelector('.name').textContent + ' ' + card.querySelector('.pbadge').textContent + ' ' + provider);
      const match = platform === 'all' || (platform === 'attn' ? card.dataset.state === 'attn' : provider === platform);
      card.hidden = !(match && source.includes(query) &&
        (filters.accountStatus === 'all' || filters.accountStatus === card.dataset.health));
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
    grid.replaceChildren(...cards);
    const info = byId('matchInfo');
    info.textContent = count ? '显示 ' + count + ' / ' + cards.length + ' 个账号' : '没有符合条件的账号，请调整条件或重置。';
    info.classList.toggle('empty',!count);
    info.hidden = count === cards.length;
  }

  document.addEventListener('click', event => {
    const pill = event.target.closest('.filter-bar [data-filter]');
    if (pill) platform = pill.dataset.filter;
    else if (event.target.id === 'accountReset') {
      platform = 'all';
      Object.assign(filters,{accountQuery:'',accountOrder:'asc',accountStatus:'all'});
    } else return;
    apply();
  });
  document.addEventListener('input', event => {
    if (!Object.hasOwn(filters,event.target.id)) return;
    filters[event.target.id] = event.target.value;
    apply();
  });
  window.__applyOverviewFilter = apply;
  apply();
})();
