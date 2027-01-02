(() => {
  'use strict';
  const names = {month:'月窗口', week:'周窗口', unmarked:'窗口待核对'};
  // One bucket per calendar day. Never pool percentages from different accounts.
  function series(days, range, source, kind) {
    if (!days.length) return [];
    const end = Date.parse(days[0].date + 'T00:00:00Z');
    if (!Number.isFinite(end)) return [];
    const calendar = new Map(days.map(day => [day.date,day]));
    return Array.from({length:range}, (_,i) => {
      const date = new Date(end - (range-i-1)*86400000).toISOString().slice(0,10);
      const day = calendar.get(date);
      const rows = (day?.rows || []).filter(r => !source || (r.name === source && r.kind === kind));
      const active = new Set(rows.filter(r => r.value > 0).map(r => r.name));
      const value = source ? (rows.length === 1 ? rows[0].value : null) : day ? active.size : null;
      const note = !day ? '缺少快照' : source && rows.length > 1 ? '同名多条，见明细'
        : !rows.length && source ? '没有列出消耗' : source ? rows[0].note : '';
      return {date, value, note};
    });
  }
  if (typeof module !== 'undefined' && module.exports) module.exports = {series};
  if (typeof document === 'undefined') return;
  const byId = id => document.getElementById(id);
  const source = byId('sourceFilter');
  let pending = '';
  const manual = !byId('history') && location.hash === '#choose';
  if (!byId('history') && location.hash === '#account') {
    try {
      pending = sessionStorage.getItem('quota:once') || '';
      sessionStorage.removeItem('quota:once');
    } catch { /* Manual filtering is always available. */ }
    history.replaceState(null,'',location.href.split('#')[0]);
  }
  if (!source) return;
  const tools = source.closest('.history-tools');
  const emptyBox = byId('historyEmpty');
  const ranges = [...tools.querySelectorAll('[data-days]')];
  const days = [...(byId('history') || document).querySelectorAll('.hday[data-day-index]')].map(day => ({
    day, date:day.dataset.date, index:Number(day.dataset.dayIndex),
    rows:[...day.querySelectorAll('.hrow[data-source]')].map(row => {
      const text = row.querySelector('.hval')?.textContent || '';
      const amount = text.match(/\+([\d.]+)%/);
      const reset = row.textContent.includes('↺');
      return {row, name:row.dataset.source, kind:row.dataset.kind || 'unmarked',
        value:amount ? Number(amount[1]) : null,
        note:[text.includes('*') ? '部分记录' : '',reset ? '周期重置' : ''].filter(Boolean).join(' · ')};
    })
  }));
  if (!days.length) return;
  const kindLabel = document.createElement('label');
  kindLabel.className = 'source-filter';
  kindLabel.textContent = '窗口';
  const period = document.createElement('select');
  period.id = 'historyPeriod';
  kindLabel.append(period);
  tools.append(kindLabel);
  const panel = document.createElement('section');
  panel.className = 'trend';
  panel.innerHTML = '<div class="trend-top"><h3></h3><output></output></div>' +
    '<div class="trend-bars" role="group" aria-label="按日期查看明细"></div>' +
    '<div class="trend-axis"></div><div class="trend-note"></div>';
  const hint = document.createElement('p');
  hint.className = 'history-hint';
  hint.setAttribute('role','status');
  hint.hidden = true;
  tools.after(hint,panel);
  const bars = panel.querySelector('.trend-bars');
  const caption = panel.querySelector('output');
  let range = 7;
  let dayFocus = '';
  function chooseAccount() {
    const kinds = new Set(days.flatMap(day => day.rows.filter(r => r.name === source.value).map(r => r.kind)));
    period.replaceChildren(...[...kinds].map(kind => new Option(names[kind] || '未标窗口',kind)));
    kindLabel.hidden = kinds.size <= 1;
    dayFocus = '';
    render();
  }
  function render() {
    const selected = source.value;
    const kind = period.value;
    const points = series(days,range,selected,kind);
    const max = Math.max(1,...points.map(p => p.value || 0));
    const label = point => {
      if (!point) return '';
      const value = point.value == null ? '—' : point.value + (selected ? ' 个百分点' : ' 个账号');
      return [point.date.slice(5).replace('-','/'),value,point.note].filter(Boolean).join(' · ');
    };
    const current = points.find(p => p.date === dayFocus) || points[points.length-1];
    caption.textContent = label(current);
    panel.querySelector('h3').textContent = selected ? '每日消耗 · ' + names[kind] : '每日有消耗的账号数';
    panel.querySelector('.trend-note').textContent =
      (kind === 'unmarked' ? '历史快照缺少明确窗口，仅列原记录。' : selected ? '仅显示该窗口的用量变化，空缺不填零。' : '仅统计当日列有正消耗的账号，选择账号可看用量变化。') +
      (dayFocus ? '再次点击选中日期可恢复全部。' : '点击柱形查看当天明细。');
    bars.replaceChildren(...points.map((point,index) => {
      const button = document.createElement('button');
      button.type = 'button';
      button.dataset.date = point.date;
      button.title = label(point);
      button.setAttribute('aria-label',button.title);
      button.setAttribute('aria-pressed', String(point.date === dayFocus));
      button.classList.toggle('gap',point.value == null);
      button.classList.toggle('zero',point.value === 0);
      button.tabIndex = point === current ? 0 : -1;
      const fill = document.createElement('span');
      fill.style.height = (point.value || 0)*100/max + '%';
      button.append(fill);
      button.onfocus = button.onmouseenter = () => {caption.textContent = label(point);};
      button.onblur = button.onmouseleave = () => {caption.textContent = label(current);};
      button.onkeydown = event => {
        if (!['ArrowLeft','ArrowRight'].includes(event.key)) return;
        event.preventDefault();
        bars.children[index + (event.key === 'ArrowLeft' ? -1 : 1)]?.focus();
      };
      button.onclick = () => {
        dayFocus = dayFocus === point.date ? '' : point.date;
        render();
        bars.children[index]?.focus({preventScroll:true});
      };
      return button;
    }));
    panel.querySelector('.trend-axis').replaceChildren(...points.filter((_,i) =>
      range === 7 || [0,7,14,21,29].includes(i)).map(point => {
        const tick = document.createElement('span');
        tick.textContent = point.date.slice(5).replace('-','/');
        return tick;
      }));
    let visibleDays = 0;
    for (const item of days) {
      let any = false;
      for (const r of item.rows) {
        r.row.hidden = !!selected && (r.name !== selected || r.kind !== kind);
        if (!r.row.hidden) any = true;
      }
      const meta = item.day.querySelector('.hdate-meta');
      if (meta) meta.hidden = !!selected;
      item.day.hidden = item.index >= range || (!!selected && !any) || (!!dayFocus && dayFocus !== item.date);
      if (!item.day.hidden) visibleDays++;
    }
    if (emptyBox) emptyBox.hidden=visibleDays>0;
    ranges.forEach(button => {
      const active = Number(button.dataset.days) === range;
      button.classList.toggle('active',active);
      button.setAttribute('aria-pressed',String(active));
    });
  }
  ranges.forEach(button => button.onclick = () => {
    range = Number(button.dataset.days);
    dayFocus = '';
    render();
  });
  period.onchange = () => {dayFocus='';render();};
  function selectAccount(label) {
    const options = [...source.options].filter(opt => opt.value);
    const exact = options.find(opt => opt.value === label);
    const base = text => text.split('（')[0].trim();
    const similar = options.filter(opt => base(opt.value) === base(label));
    const found = exact || (similar.length === 1 ? similar[0] : null);
    source.value = found?.value || '';
    hint.hidden = Boolean(found);
    hint.textContent = found ? '' : '未找到该账号的独立记录。下方显示全部账号，可手动筛选。';
    chooseAccount();
  }
  source.onchange = () => { hint.hidden = true; chooseAccount(); };
  document.addEventListener('quota:account', event => selectAccount(event.detail));
  if (pending) selectAccount(pending);
  else {
    chooseAccount();
    if (manual) {
      hint.textContent = '浏览器限制了跨页选择，请在上方手动选择账号。';
      hint.hidden = false;
      history.replaceState(null,'',location.href.split('#')[0]);
    }
  }
})();
