(() => {
  'use strict';
  const STAMP = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/;
  const POLL_MS = 2000;
  const MAX_POLLS = 90;
  const RESTORE_KEY = 'quota:cloud-page';
  const SCHEDULE = '每小时采集 · 每天 08:30 更新全站';

  function apiURL(href, endpoint) {
    return new URL('api/' + endpoint, new URL('.', href)).href;
  }

  function readState(value) {
    if (!value || typeof value.updating !== 'boolean' ||
        ![value.job, value.last_job].every(job => job === null || typeof job === 'string') ||
        ![null, 'ok', 'partial', 'failed'].includes(value.outcome) ||
        !Number.isInteger(value.fresh) || value.fresh < 0 || value.total !== 9 || value.fresh > value.total ||
        !(value.published_at === null || (typeof value.published_at === 'string' && STAMP.test(value.published_at))) ||
        (value.updating && !value.job)) throw new Error('invalid');
    return value;
  }

  function resultStatus(state) {
    const count = state.fresh + '/' + state.total;
    return state.outcome === 'ok'
      ? {kind:'ok', text:'额度已更新 · ' + count}
      : state.outcome === 'partial'
        ? {kind:'partial', text:'部分更新成功 · ' + count + '，可重试'}
        : {kind:'error', text:'刷新失败，保留上次数据，请重试'};
  }

  // Kept separate from the DOM so request races and bounded polling can be tested.
  function createController(options) {
    const {fetch:request, href, onStatus, onPublished} = options;
    const later = options.setTimeout || setTimeout;
    const cancel = options.clearTimeout || clearTimeout;
    let current = options.current || '';
    let posting = false;
    let checking = null;
    let job = null;
    let suppressed = null;
    let polls = 0;
    let timer = null;
    let stopped = false;
    let navigating = false;
    let overdue = false;
    let revision = 0;
    const busy = () => posting || job !== null;
    const emit = status => { if (!stopped) onStatus({...status, busy:busy()}); };
    function clearPoll() {
      if (timer !== null) cancel(timer);
      timer = null;
    }
    function fail(error) {
      suppressed = job;
      job = null;
      clearPoll();
      const text = error.code === 'auth' ? '登录已失效，请重新登录后重试'
        : error.code === 'rate' ? '请求过于频繁，请稍后重试'
        : error.code === 'invalid' ? '服务响应异常，请稍后重试'
        : '无法连接刷新服务，请检查网络后重试';
      emit({kind:'error', text});
    }
    async function json(endpoint, init = {}) {
      const abort = new AbortController();
      const timeout = later(() => abort.abort(), 15000);
      try {
        const response = await request(apiURL(href, endpoint), {
          ...init, credentials:'same-origin', cache:'no-store', redirect:'manual', signal:abort.signal
        });
        if (response.redirected || response.type === 'opaqueredirect' || [301,302,303,307,308,401,403].includes(response.status)) {
          throw Object.assign(new Error('auth'), {code:'auth'});
        }
        if (response.status === 429) throw Object.assign(new Error('rate'), {code:'rate'});
        const type = response.headers?.get('content-type') || '';
        if (!type.toLowerCase().includes('application/json')) {
          throw Object.assign(new Error('auth'), {code:response.status === 200 ? 'auth' : 'invalid'});
        }
        if (!response.ok || (endpoint === 'refresh' && response.status !== 202)) {
          throw Object.assign(new Error('invalid'), {code:'invalid'});
        }
        try { return await response.json(); }
        catch { throw Object.assign(new Error('invalid'), {code:'invalid'}); }
      } finally { cancel(timeout); }
    }
    function poll() {
      clearPoll();
      if (!job || stopped || navigating) return;
      if (polls >= MAX_POLLS) {
        suppressed = job;
        job = null;
        emit({kind:'error', text:'刷新仍在进行，已暂停等待；可重试查看进度'});
        return;
      }
      timer = later(() => { timer = null; check(true); }, POLL_MS);
    }
    function consume(state) {
      let result = null;
      if (job && state.last_job === job && state.outcome) {
        job = null;
        suppressed = null;
        clearPoll();
        result = state;
        emit(resultStatus(state));
      } else if (job && !state.updating) {
        suppressed = job;
        job = null;
        clearPoll();
        emit({kind:'error', text:'未能确认刷新结果，请重试'});
      } else if (state.updating && !job && state.job !== suppressed) {
        job = state.job;
        polls = 0;
        emit({kind:'busy', text:'正在刷新额度，请稍候…'});
      } else if (!job && !state.updating && (state.publication_overdue || state.collection_overdue)) {
        overdue = true;
        emit({kind:'partial', text:state.publication_overdue
          ? '今天的定时更新尚未完成，仍显示上次快照' : '最近一次采集延迟，仍显示已发布的快照'});
      } else if (!job && !state.updating && overdue) {
        overdue = false;
        emit({kind:'idle', text:SCHEDULE});
      }
      if (state.published_at && (!current || state.published_at > current)) {
        const previous = current;
        current = state.published_at;
        navigating = true;
        clearPoll();
        if (onPublished(current, result) === false) {
          current = previous;
          navigating = false;
        }
      }
      poll();
    }
    function check(isPoll = false) {
      if (stopped || navigating) return Promise.resolve();
      if (checking) return checking;
      if (isPoll) polls++;
      const started = revision;
      checking = (async () => {
        try {
          const value = await json('state');
          if (stopped || started !== revision || posting) return;
          let state;
          try { state = readState(value); }
          catch { throw Object.assign(new Error('invalid'), {code:'invalid'}); }
          consume(state);
        } catch (error) {
          if (!stopped && started === revision && !posting) fail(error);
        } finally { checking = null; }
      })();
      return checking;
    }
    async function refresh() {
      if (stopped || navigating || busy()) return;
      posting = true;
      revision++;
      clearPoll();
      emit({kind:'busy', text:'正在请求刷新…'});
      try {
        const accepted = await json('refresh', {
          method:'POST', headers:{'X-Quota-Refresh':'1', 'Content-Type':'application/json'}, body:'{}'
        });
        if (stopped) return;
        if (!accepted || typeof accepted.busy !== 'boolean' || typeof accepted.job !== 'string' || !accepted.job) {
          throw Object.assign(new Error('invalid'), {code:'invalid'});
        }
        job = accepted.job;
        suppressed = null;
        polls = 0;
        posting = false;
        emit({kind:'busy', text:accepted.busy ? '已有刷新任务，正在等待结果…' : '正在刷新额度，请稍候…'});
        // An opening-page GET may predate the POST; never consume its stale response.
        if (checking) await checking;
        await check(true);
      } catch (error) {
        posting = false;
        if (!stopped) fail(error);
      } finally { posting = false; }
    }
    return {refresh, check, stop() { stopped = true; clearPoll(); }, isBusy:busy};
  }

  const SELECTS = ['accountOrder','accountStatus','sourceFilter','historyPeriod','costViewMonth'];
  function capturePage(doc, win) {
    const content = doc.getElementById('quotaContent');
    return {
      path:win.location.pathname,
      x:win.scrollX, y:win.scrollY,
      focus:doc.activeElement?.id || '',
      values:Object.fromEntries(SELECTS.map(id => [id, doc.getElementById(id)?.value])),
      platform:doc.querySelector('.filter-bar [data-filter].active')?.dataset.filter,
      days:doc.querySelector('[data-days].active')?.dataset.days,
      day:doc.querySelector('.trend-bars button[aria-pressed="true"]')?.dataset.date,
      ledger:doc.getElementById('ledgerToggle')?.getAttribute('aria-expanded') === 'true',
      details:content ? [...content.querySelectorAll('details')].map((node,index) => node.open ? index : -1).filter(index => index >= 0) : []
    };
  }
  function restorePage(doc, win, saved) {
    if (!saved || saved.path !== win.location.pathname) return;
    const clickMatching = (selector, key, value) => {
      const button = [...doc.querySelectorAll(selector)].find(node => node.dataset[key] === value);
      if (button && !button.classList.contains('active')) button.click();
    };
    clickMatching('.filter-bar [data-filter]', 'filter', saved.platform);
    for (const id of SELECTS) {
      const select = doc.getElementById(id);
      const value = saved.values?.[id];
      if (!select || typeof value !== 'string' || ![...select.options].some(option => option.value === value)) continue;
      select.value = value;
      select.dispatchEvent(new Event(id.startsWith('account') ? 'input' : 'change', {bubbles:true}));
    }
    clickMatching('[data-days]', 'days', saved.days);
    if (saved.day) {
      // A new day shifts a rolling window. Restore the selected calendar date.
      [...doc.querySelectorAll('.trend-bars button')].find(button => button.dataset.date === saved.day)?.click();
    }
    const ledger = doc.getElementById('ledgerToggle');
    if (saved.ledger && ledger?.getAttribute('aria-expanded') !== 'true') ledger?.click();
    const details = doc.getElementById('quotaContent')?.querySelectorAll('details') || [];
    if (Array.isArray(saved.details)) saved.details.forEach(index => { if (details[index]) details[index].open = true; });
    if (typeof saved.focus === 'string') doc.getElementById(saved.focus)?.focus({preventScroll:true});
    win.requestAnimationFrame(() => win.scrollTo(Number.isFinite(saved.x) ? saved.x : 0, Number.isFinite(saved.y) ? saved.y : 0));
  }

  function mount(doc, win) {
    const links = doc.querySelector('.mast .links');
    const meta = doc.querySelector('meta[name="quota-generated-at"]');
    if (!links || !meta || doc.getElementById('quotaRefresh')) return;
    const button = doc.createElement('button');
    button.id = 'quotaRefresh';
    button.className = 'cloud-refresh';
    button.type = 'button';
    button.textContent = '刷新额度';
    button.setAttribute('aria-describedby', 'quotaRefreshStatus');
    const status = doc.createElement('p');
    status.id = 'quotaRefreshStatus';
    status.className = 'cloud-refresh-status';
    status.setAttribute('role', 'status');
    status.setAttribute('aria-live', 'polite');
    status.setAttribute('aria-atomic', 'true');
    status.textContent = SCHEDULE;
    links.insertBefore(button, links.querySelector('.theme-button'));
    doc.querySelector('.mast-bg').append(status);
    let saved = null;
    try {
      saved = JSON.parse(win.sessionStorage.getItem(RESTORE_KEY) || 'null');
      win.sessionStorage.removeItem(RESTORE_KEY);
    } catch { /* Storage is optional. */ }
    restorePage(doc, win, saved);
    function show(value) {
      button.disabled = value.busy;
      button.setAttribute('aria-busy', String(value.busy));
      button.textContent = value.busy ? '刷新中…' : value.kind === 'error' || value.kind === 'partial' ? '重试刷新' : '刷新额度';
      status.textContent = value.text;
      status.dataset.state = value.kind;
    }
    if (saved?.path === win.location.pathname && saved.result) {
      const result = saved.result;
      if (['ok','partial','failed'].includes(result.outcome)) show({...resultStatus(result), busy:false});
    }
    const controller = createController({
      href:win.location.href, current:meta.content, fetch:win.fetch.bind(win), onStatus:show,
      onPublished(version, result) {
        const snapshot = capturePage(doc, win);
        if (result) {
          // Store only fixed UI status data, never service identifiers or response text.
          snapshot.result = {outcome:result.outcome, fresh:result.fresh, total:9};
        }
        try {
          const previous = JSON.parse(win.sessionStorage.getItem(RESTORE_KEY) || 'null');
          if (previous?.path === snapshot.path && previous.version === version) {
            show({kind:'error', text:'新版页面暂未就绪，请稍后重试', busy:false});
            return false;
          }
          win.sessionStorage.setItem(RESTORE_KEY, JSON.stringify({...snapshot, version}));
        } catch { /* Updating still works without storage. */ }
        const url = new URL(win.location.href);
        url.searchParams.set('_quota_publish', version);
        if (new URL(win.location.href).searchParams.get('_quota_publish') === version && meta.content < version) {
          show({kind:'error', text:'新版页面暂未就绪，请稍后重试', busy:false});
          return false;
        }
        win.location.replace(url.href);
      }
    });
    button.addEventListener('click', () => controller.refresh());
    const checkVisible = () => { if (!doc.hidden) controller.check(); };
    doc.addEventListener('visibilitychange', checkVisible);
    win.addEventListener('focus', checkVisible);
    const interval = win.setInterval(checkVisible, 60000);
    win.addEventListener('pageshow', event => { if (event.persisted) checkVisible(); });
    win.addEventListener('pagehide', event => {
      if (event?.persisted) return;
      controller.stop();
      win.clearInterval(interval);
      doc.removeEventListener('visibilitychange', checkVisible);
      win.removeEventListener('focus', checkVisible);
    });
    checkVisible();
    return controller;
  }
  if (typeof module !== 'undefined' && module.exports) module.exports = {apiURL, readState, resultStatus, createController, capturePage, restorePage, mount};
  if (typeof document !== 'undefined') {
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => mount(document, window), {once:true});
    else mount(document, window);
  }
})();
