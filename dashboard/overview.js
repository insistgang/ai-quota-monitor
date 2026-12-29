(() => {
  'use strict';
  const byId = id => document.getElementById(id);
  const defaults = {accountOrder:'asc', accountStatus:'all'};
  const filters = {...defaults};
  const original = new WeakMap();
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

  // Small vector marks are local to the report, including the offline copy.
  const drawings = {
    codex:'<path transform="translate(1 1) scale(1.25)" fill="currentColor" fill-rule="evenodd" d="M9.205 8.658v-2.26c0-.19.072-.333.238-.428l4.543-2.616c.619-.357 1.356-.523 2.117-.523 2.854 0 4.662 2.212 4.662 4.566 0 .167 0 .357-.024.547l-4.71-2.759a.797.797 0 00-.856 0l-5.97 3.473zm10.609 8.8V12.06c0-.333-.143-.57-.429-.737l-5.97-3.473 1.95-1.118a.433.433 0 01.476 0l4.543 2.617c1.309.76 2.189 2.378 2.189 3.948 0 1.808-1.07 3.473-2.76 4.163zM7.802 12.703l-1.95-1.142c-.167-.095-.239-.238-.239-.428V5.899c0-2.545 1.95-4.472 4.591-4.472 1 0 1.927.333 2.712.928L8.23 5.067c-.285.166-.428.404-.428.737v6.898zM12 15.128l-2.795-1.57v-3.33L12 8.658l2.795 1.57v3.33L12 15.128zm1.796 7.23c-1 0-1.927-.332-2.712-.927l4.686-2.712c.285-.166.428-.404.428-.737v-6.898l1.974 1.142c.167.095.238.238.238.428v5.233c0 2.545-1.974 4.472-4.614 4.472zm-5.637-5.303l-4.544-2.617c-1.308-.761-2.188-2.378-2.188-3.948A4.482 4.482 0 014.21 6.327v5.423c0 .333.143.571.428.738l5.947 3.449-1.95 1.118a.432.432 0 01-.476 0zm-.262 3.9c-2.688 0-4.662-2.021-4.662-4.519 0-.19.024-.38.047-.57l4.686 2.71c.286.167.571.167.856 0l5.97-3.448v2.26c0 .19-.07.333-.237.428l-4.543 2.616c-.619.357-1.356.523-2.117.523zm5.899 2.83a5.947 5.947 0 005.827-4.756C22.287 18.339 24 15.84 24 13.296c0-1.665-.713-3.282-1.998-4.448.119-.5.19-.999.19-1.498 0-3.401-2.759-5.947-5.946-5.947-.642 0-1.26.095-1.88.31A5.962 5.962 0 0010.205 0a5.947 5.947 0 00-5.827 4.757C1.713 5.447 0 7.945 0 10.49c0 1.666.713 3.283 1.998 4.448-.119.5-.19 1-.19 1.499 0 3.401 2.759 5.946 5.946 5.946.642 0 1.26-.095 1.88-.309a5.96 5.96 0 004.162 1.713z"/>',
    kimi:'<path d="M6 6h5.5v8.9L19.7 6h6.6L17 16l9.8 10h-7l-8.3-8.7V26H6Z"/><circle cx="24" cy="5" r="2" fill="#47e6ce"/>',
    gemini:'<path d="M16 1C17 10 22 15 31 16 22 17 17 22 16 31 15 22 10 17 1 16 10 15 15 10 16 1Z"/><path fill="#a2eeff" d="M16 1v15H1C10 15 15 10 16 1Z"/>',
    minimax:'<path d="M4 18v-4m6 8V9m6 17V6m6 16V10m6 8v-4" fill="none" stroke="currentColor" stroke-width="3.5" stroke-linecap="round"/>',
    other:'<path d="M5 23V12m7 11V6m7 17V9m7 14v-5" fill="none" stroke="currentColor" stroke-width="3" stroke-linecap="round"/>'
  };
  function part(tag, style, text) {
    const node = document.createElement(tag);
    node.className = style;
    if (text) node.textContent = text;
    return node;
  }
  function wireAccount(card) {
    if (card.querySelector('.account-link')) return;
    const title = card.querySelector('.title-wrap');
    const name = title.querySelector('.name');
    const badge = title.querySelector('.pbadge').textContent;
    const raw = name.textContent;
    const button = part('button','account-link');
    button.type = 'button';
    button.title = badge + ' · 查看每日消耗';
    button.setAttribute('aria-label','查看每日消耗 · ' + raw);
    const icon = part('span','provider-icon');
    icon.innerHTML = '<svg aria-hidden="true" viewBox="0 0 32 32">' +
      (drawings[card.dataset.provider] || drawings.other) + '</svg>';
    const labels = part('span','title-wrap');
    const split = raw.lastIndexOf(' · ');
    if (split > 0) {
      name.replaceChildren(part('span','product',raw.slice(0,split)),part('span','separator',' · '),
        part('span','alias',raw.slice(split+3)));
    } else {
      name.classList.add('product');
    }
    labels.append(name);
    if (split < 0) labels.append(part('span','alias',badge.split(' · ').at(-1)));
    button.append(icon,labels);
    title.replaceWith(button);

    const percentText = card.querySelector('.pct');
    if (!percentText) return;
    const win = card.querySelector('.win-label');
    const main = card.querySelector(':scope > .bar');
    const reset = card.querySelector('.main-meta');
    const remainder = card.querySelector('.remain');
    const ring = part('div','dial');
    const rawLabel = win.textContent;
    const label = rawLabel.includes('月窗口') ? '本月' : rawLabel.includes('周窗口') ? '本周' : '5h';
    win.title = rawLabel;
    win.textContent = label + '已用';
    const used = main.querySelector('.fill').style.width;
    ring.style.setProperty('--used',used);
    ring.append(percentText, win);
    const side = part('div','windows');
    const primary = part('div','primary-line');
    remainder.textContent = remainder.textContent.replace(/^剩 */, '') || '—';
    primary.append(part('span','window-title',label + '剩余'),remainder);
    side.append(primary,reset);
    let explanation;
    const secondary = card.querySelector('.sub-box');
    if (secondary) {
      const caption = secondary.querySelector('.sub');
      if (caption && !secondary.classList.contains('single-win')) {
        caption.title = caption.textContent;
        caption.textContent = caption.textContent === '⚡ 5h 限流窗' ? '5h 已用' : caption.textContent.replace(/^⚡ /,'');
      }
      if (secondary.classList.contains('single-win') && card.querySelector(':scope > .meta.dim')) {
        explanation = secondary.querySelector('.meta');
        if (caption) caption.textContent = caption.textContent.replace('♾️ ', '').replace('Pro 套餐 · 独立周配额池','Pro · 独立周配额');
      }
      side.append(secondary);
    } else {
      side.append(part('p','unknown-window','5h 窗口暂无有效数据'));
    }
    const body = part('div','usage');
    body.append(ring,side);
    card.querySelector('.stat-row').replaceWith(body);
    main.remove();
    const note = card.querySelector(':scope > .meta.dim');
    if (note) {
      const details = part('details','source-note');
      const summary = part('summary','source-toggle');
      const stamp = note.textContent.match(/数据\s+\d\d-\d\d\s+\d\d:\d\d/);
      summary.append(part('span','source-name',note.textContent.split(' · ')[0]),
        part('span','source-date',stamp ? stamp[0] : '详情'));
      note.replaceWith(details);
      details.append(summary,note);
      if (explanation) details.append(explanation);
    }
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
      button.setAttribute('aria-pressed',String(platform === 'all' &&
        filters.accountStatus === key));
    }
  }

  // Reapply live filters after the hourly snapshot replaces the dashboard.
  function apply() {
    const grid = document.querySelector('.account-grid');
    if (!grid || !byId('accountStatus')) return;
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
    const order = filters.accountOrder;
    const cards = [...grid.querySelectorAll('.card[data-provider]')];
    let count = 0;
    for (const [i, card] of cards.entries()) {
      wireAccount(card);
      if (!original.has(card)) original.set(card,i);
      const provider = card.dataset.provider === 'argon' ? 'gemini' : card.dataset.provider;
      const match = platform === 'all' || (platform === 'attn' ? card.dataset.state === 'attn' : provider === platform);
      card.hidden = !(match && matchesStatus(card.dataset.health,filters.accountStatus));
      if (!card.hidden) count++;
    }
    const key = card => {
      if (card.dataset.health === 'unknown') return null;
      if (order === 'short') {
        return percent(card,'.sub-pct') ??
          (card.querySelector('.win-label')?.title.includes('周期配额') ? percent(card,'.pct') : null);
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
      filters.accountStatus = summary.getAttribute('aria-pressed') === 'true' ? 'all' : summary.dataset.summary;
    } else if (pill) platform = pill.dataset.filter;
    else if (event.target.closest('#accountReset')) {
      platform = 'all';
      Object.assign(filters, defaults);
    } else return;
    apply();
    if (summary) {
      document.querySelector('.toolbar').scrollIntoView({block:'start'});
      byId('accountStatus').focus({preventScroll:true});
    }
  });
  document.addEventListener('input', event => {
    if (!Object.hasOwn(filters,event.target.id)) return;
    filters[event.target.id] = event.target.value;
    apply();
  });
  window.__applyOverviewFilter = apply;
  apply();
})();
