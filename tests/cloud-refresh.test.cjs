const {test} = require('node:test');
const assert = require('node:assert/strict');
const {apiURL, readState, createController, mount, restorePage} = require('../dashboard/cloud-refresh.js');

const oldVersion = '2026-12-31 08:30:00';
const newVersion = '2027-01-01 08:30:00';
const state = (extra = {}) => ({updating:false, job:null, last_job:null, outcome:null,
  fresh:0, total:9, published_at:oldVersion, ...extra});
const response = (value, status = 200, extra = {}) => ({ok:status >= 200 && status < 300,
  status, headers:{get:() => 'application/json'}, json:async () => value, ...extra});
const deferred = () => {
  let resolve;
  const promise = new Promise(done => {resolve = done;});
  return {promise, resolve};
};
const flush = async () => { for (let i=0; i<15; i++) await Promise.resolve(); };
function harness(queue) {
  const calls = [], statuses = [], published = [], timers = new Map();
  let sequence = 0;
  const fetch = async (url, init) => {
    calls.push({url, init});
    if (!queue.length) throw new Error('No queued response');
    const next = queue.shift();
    if (next instanceof Error) throw next;
    return await next;
  };
  const controller = createController({href:'https://quota.example/nested/monitor/history.html?x=1#day',
    current:oldVersion, fetch,
    onStatus:value => statuses.push(value),
    onPublished:(version, result) => {published.push({version, result});},
    setTimeout:(callback, ms) => {const id=++sequence; timers.set(id, {callback, ms}); return id;},
    clearTimeout:id => timers.delete(id)});
  const tick = async () => {
    const entry = [...timers].find(([, value]) => value.ms === 2000);
    assert.ok(entry, 'a bounded status poll is scheduled');
    timers.delete(entry[0]);
    entry[1].callback();
    await flush();
  };
  return {controller, calls, statuses, published, timers, tick};
}

test('API paths stay in the deployment directory on all three pages and directory URLs', () => {
  for (const page of ['', 'index.html', 'history.html', 'subscriptions.html']) {
    assert.equal(apiURL('https://quota.example/a/b/' + page + '?x=1#section', 'refresh'),
      'https://quota.example/a/b/api/refresh');
  }
});

test('manual trigger is immediate, duplicates merge, and POST carries only the required public contract', async () => {
  const pending = deferred();
  const h = harness([pending.promise, response(state({updating:true, job:'one'}))]);
  const first = h.controller.refresh();
  assert.equal(h.calls.length, 1);
  assert.equal(h.calls[0].init.method, 'POST');
  assert.deepEqual(h.calls[0].init.headers, {'X-Quota-Refresh':'1', 'Content-Type':'application/json'});
  assert.equal(h.calls[0].init.body, '{}');
  assert.equal(h.calls[0].init.credentials, 'same-origin');
  assert.equal(h.calls[0].init.redirect, 'manual');
  assert.equal(h.statuses.at(-1).busy, true);
  await h.controller.refresh();
  assert.equal(h.calls.length, 1);
  pending.resolve(response({busy:true, job:'one'}, 202));
  await first;
  assert.match(h.statuses.at(-1).text, /已有刷新任务/);
  assert.equal(h.calls.length, 2);
  assert.equal(h.calls[1].init.cache, 'no-store');
  await h.controller.refresh();
  assert.equal(h.calls.length, 2);
  h.controller.stop();
});

test('opening checks use only GET, coalesce requests, and detect server publication without local time calculations', async () => {
  const pending = deferred();
  const h = harness([pending.promise]);
  const first = h.controller.check();
  const second = h.controller.check();
  assert.equal(h.calls.length, 1);
  assert.equal(h.calls[0].init.method, undefined);
  pending.resolve(response(state({published_at:newVersion})));
  await Promise.all([first, second]);
  assert.deepEqual(h.published, [{version:newVersion, result:null}]);
  assert.equal(h.timers.size, 0);
});

test('a pre-POST GET cannot consume a stale completed job or publication', async () => {
  const pending = deferred();
  const h = harness([pending.promise, response({busy:false,job:'new'},202),
    response(state({updating:true,job:'new'}))]);
  const opening = h.controller.check();
  const manual = h.controller.refresh();
  await flush();
  pending.resolve(response(state({last_job:'old',outcome:'failed',published_at:newVersion})));
  await Promise.all([opening, manual]);
  assert.deepEqual(h.published, []);
  assert.equal(h.controller.isBusy(), true);
  assert.equal(h.calls.length, 3);
  h.controller.stop();
});

for (const [outcome, fresh, message] of [['ok',9,/额度已更新/], ['partial',6,/部分更新成功.*6\/9/], ['failed',0,/刷新失败/]]) {
  test(outcome + ' completion is associated with last_job and permits retry', async () => {
    const h = harness([response({busy:false,job:'one'},202),
      response(state({updating:true,job:'one'})),
      response(state({last_job:'one',outcome,fresh,published_at:outcome === 'failed' ? oldVersion : newVersion}))]);
    await h.controller.refresh();
    await h.tick();
    assert.equal(h.controller.isBusy(), false);
    assert.match(h.statuses.at(-1).text, message);
    assert.equal(h.statuses.at(-1).busy, false);
    assert.equal(h.published.length, outcome === 'failed' ? 0 : 1);
    if (h.published.length) assert.equal(h.published[0].result.outcome, outcome);
    assert.equal(h.timers.size, 0);
  });
}

test('last_job completion is recognized even while the next job runs', async () => {
  const h = harness([response({busy:false,job:'one'},202),
    response(state({updating:true,job:'two',last_job:'one',outcome:'partial',fresh:4,published_at:newVersion}))]);
  await h.controller.refresh();
  assert.equal(h.controller.isBusy(), false);
  assert.match(h.statuses.at(-1).text, /部分更新成功/);
  assert.equal(h.published[0].version, newVersion);
});

for (const [label, failure, message] of [
  ['401', response(null,401), /登录已失效/],
  ['403', response(null,403), /登录已失效/],
  ['429', response(null,429), /请求过于频繁/],
  ['authentication redirect', response(null,302), /登录已失效/],
  ['opaque authentication redirect', response(null,0,{type:'opaqueredirect'}), /登录已失效/],
  ['HTML login page', response(null,200,{headers:{get:() => 'text/html'}}), /登录已失效/],
  ['offline', new Error('private upstream diagnostic'), /检查网络/],
  ['malformed JSON', response(null,202,{json:async () => {throw new Error('sensitive text');}}), /服务响应异常/],
  ['invalid acknowledgment', response({busy:false,job:''},202), /服务响应异常/]
]) {
  test(label + ' yields a fixed safe error and allows retry', async () => {
    const h = harness([failure, response({busy:false,job:'retry'},202),
      response(state({last_job:'retry',outcome:'ok',fresh:9}))]);
    await h.controller.refresh();
    assert.equal(h.controller.isBusy(), false);
    assert.equal(h.statuses.at(-1).busy, false);
    assert.match(h.statuses.at(-1).text, message);
    assert.doesNotMatch(h.statuses.at(-1).text, /private|sensitive/);
    await h.controller.refresh();
    assert.match(h.statuses.at(-1).text, /额度已更新/);
    assert.equal(h.timers.size, 0);
  });
}

test('invalid state is rejected instead of displaying arbitrary service values', async () => {
  assert.throws(() => readState(state({fresh:10})));
  assert.throws(() => readState(state({updating:true})));
  assert.throws(() => readState(state({published_at:'private response'})));
  const h = harness([response(state({outcome:'sensitive response'}))]);
  await h.controller.check();
  assert.match(h.statuses.at(-1).text, /服务响应异常/);
  assert.equal(h.published.length, 0);
});

test('polling has a hard bound, suppresses the same ongoing job, and manual retry can reattach', async () => {
  const ongoing = () => response(state({updating:true,job:'long'}));
  const queue = [response({busy:false,job:'long'},202), ...Array.from({length:90},ongoing)];
  const h = harness(queue);
  await h.controller.refresh();
  for (let i=1; i<90; i++) await h.tick();
  assert.equal(h.controller.isBusy(), false);
  assert.match(h.statuses.at(-1).text, /已暂停等待/);
  assert.equal(h.timers.size, 0);
  queue.push(ongoing());
  await h.controller.check();
  assert.equal(h.timers.size, 0);
  queue.push(response({busy:true,job:'long'},202), ongoing());
  await h.controller.refresh();
  assert.equal(h.controller.isBusy(), true);
  h.controller.stop();
  assert.equal(h.timers.size, 0);
});

test('request deadline aborts stalled transport, and stop prevents future polls', async () => {
  const statuses = [], timers = new Map();
  let id = 0;
  const controller = createController({href:'https://quota.example/', current:oldVersion,
    fetch:(_url, init) => new Promise((_resolve,reject) => init.signal.addEventListener('abort', () => reject(new Error('abort')))),
    onStatus:s => statuses.push(s), onPublished:() => assert.fail('unexpected publication'),
    setTimeout:(callback,ms) => {timers.set(++id,{callback,ms});return id;}, clearTimeout:key => timers.delete(key)});
  const pending = controller.refresh();
  assert.equal([...timers.values()][0].ms,15000);
  [...timers.values()][0].callback();
  await pending;
  assert.equal(controller.isBusy(), false);
  assert.match(statuses.at(-1).text, /检查网络/);
  controller.stop();
  await controller.check();
  assert.equal(timers.size, 0);
});

class Element {
  constructor() {this.attributes={};this.listeners={};this.dataset={};this.children=[];this.classList={contains:() => false};}
  setAttribute(key,value) {this.attributes[key]=value;}
  getAttribute(key) {return this.attributes[key] ?? null;}
  addEventListener(event,fn) {this.listeners[event]=fn;}
  querySelector() {return null;}
  append(child) {this.children.push(child);}
  insertBefore(child) {this.children.push(child);}
  click() {return this.listeners.click?.();}
}
function browserFixture(queue) {
  const links = new Element(), mast = new Element(), events = {}, intervals = [], storage = new Map();
  const meta = {content:oldVersion};
  const doc = {hidden:false, activeElement:null,
    createElement:() => new Element(),
    getElementById:id => links.children.find(node => node.id===id) || mast.children.find(node => node.id===id) || null,
    querySelector:selector => ({'.mast .links':links,'.mast-bg':mast,'meta[name="quota-generated-at"]':meta}[selector] || null),
    querySelectorAll:() => [], addEventListener:(type,fn) => {events[type]=fn;}, removeEventListener:() => {}};
  const requests = [], replacements = [];
  const win = {location:{href:'https://quota.example/site/subscriptions.html?existing=yes#ledger',pathname:'/site/subscriptions.html',
    replace:url => replacements.push(url)}, scrollX:0,scrollY:240,
    sessionStorage:{getItem:key => storage.get(key),removeItem:key => storage.delete(key),setItem:(key,value) => storage.set(key,value)},
    fetch:async (url,init) => {requests.push({url,init});return queue.shift();},
    addEventListener:(type,fn) => {events[type]=fn;},removeEventListener:() => {},
    setInterval:(fn,ms) => {intervals.push({fn,ms});return 1;},clearInterval:() => {},
    requestAnimationFrame:fn => fn(),scrollTo:() => {}};
  return {doc,win,requests,replacements,links,mast,events,intervals,storage};
}

test('mounted control is accessible; open, focus, visibility and minute checks issue no POST', async () => {
  const f = browserFixture(Array.from({length:5}, () => response(state())));
  const controller = mount(f.doc,f.win);
  await flush();
  const button = f.doc.getElementById('quotaRefresh');
  assert.equal(button.textContent,'刷新额度');
  assert.equal(button.getAttribute('aria-describedby'),'quotaRefreshStatus');
  assert.equal(f.doc.getElementById('quotaRefreshStatus').getAttribute('role'),'status');
  assert.equal(f.requests.length,1);
  f.events.focus(); await flush();
  f.events.visibilitychange(); await flush();
  assert.equal(f.intervals[0].ms,60000);
  f.intervals[0].fn(); await flush();
  assert.equal(f.requests.length,4);
  f.doc.hidden=true;
  f.events.visibilitychange();f.intervals[0].fn(); await flush();
  assert.equal(f.requests.length,4);
  assert.ok(f.requests.every(call => !call.init.method));
  f.events.pagehide();
  assert.equal(controller.isBusy(),false);
});

test('published page reload retains its pathname, query and hash and saves reading position', async () => {
  const f = browserFixture([response(state({published_at:newVersion}))]);
  mount(f.doc,f.win);
  await flush();
  assert.equal(f.replacements.length,1);
  const target = new URL(f.replacements[0]);
  assert.equal(target.pathname,'/site/subscriptions.html');
  assert.equal(target.searchParams.get('existing'),'yes');
  assert.equal(target.searchParams.get('_quota_publish'),newVersion);
  assert.equal(target.hash,'#ledger');
  const saved = JSON.parse([...f.storage.values()][0]);
  assert.equal(saved.y,240);
  assert.equal(saved.path,'/site/subscriptions.html');
  assert.equal(saved.version,newVersion);
  assert.equal(saved.job,undefined);
  f.events.pagehide();
});

test('the mounted button starts the POST and reports partial completion without a new publication', async () => {
  const accepted = deferred();
  const f = browserFixture([response(state()), accepted.promise,
    response(state({last_job:'ui-job',outcome:'partial',fresh:5}))]);
  mount(f.doc,f.win);
  await flush();
  const button = f.doc.getElementById('quotaRefresh');
  button.click();
  button.click();
  assert.equal(f.requests.length,2);
  assert.equal(f.requests[1].init.method,'POST');
  assert.equal(button.disabled,true);
  assert.equal(button.getAttribute('aria-busy'),'true');
  accepted.resolve(response({busy:false,job:'ui-job'},202));
  await flush();
  assert.equal(button.disabled,false);
  assert.equal(button.textContent,'重试刷新');
  assert.match(f.doc.getElementById('quotaRefreshStatus').textContent,/部分更新成功.*5\/9/);
  assert.equal(f.replacements.length,0);
  f.events.pagehide();
});

test('back-forward cache restoration keeps the controller active and checks server publication', async () => {
  const f = browserFixture([response(state()), response(state())]);
  mount(f.doc,f.win);
  await flush();
  f.events.pagehide({persisted:true});
  f.events.pageshow({persisted:true});
  await flush();
  assert.equal(f.requests.length,2);
  f.events.pagehide({persisted:false});
  f.events.focus();
  await flush();
  assert.equal(f.requests.length,2);
});

test('reload restoration reapplies compatible filters in dependency order and retains focus and scroll', () => {
  const log = [], ids = {};
  for (const id of ['accountOrder','accountStatus','sourceFilter','historyPeriod','costViewMonth']) {
    ids[id] = {options:[{value:id}],dispatchEvent:event => log.push([id,event.type]),focus:() => log.push('focus')};
  }
  const doc = {querySelectorAll:() => [], getElementById:id => ids[id]};
  const win = {location:{pathname:'/history.html'},requestAnimationFrame:fn => fn(),scrollTo:(x,y) => log.push([x,y])};
  restorePage(doc,win,{path:'/history.html',values:Object.fromEntries(Object.keys(ids).map(id => [id,id])),
    focus:'sourceFilter',x:2,y:300,details:[]});
  assert.deepEqual(log.slice(0,5),[['accountOrder','input'],['accountStatus','input'],['sourceFilter','change'],['historyPeriod','change'],['costViewMonth','change']]);
  assert.deepEqual(log.slice(-2),['focus',[2,300]]);
  log.length=0;
  restorePage(doc,win,{path:'/index.html'});
  assert.deepEqual(log,[]);
});

test('a missed daily publication is visible and does not trigger automatic collection', async () => {
  const h = harness([response(state({publication_overdue:true, collection_overdue:true})),
    response(state({publication_overdue:false, collection_overdue:true})),response(state())]);
  await h.controller.check();
  assert.match(h.statuses.at(-1).text,/定时更新尚未完成/);
  assert.equal(h.statuses.at(-1).busy,false);
  await h.controller.check();
  assert.match(h.statuses.at(-1).text,/采集延迟/);
  await h.controller.check();
  assert.match(h.statuses.at(-1).text,/08:30/);
  assert.ok(h.calls.every(call => !call.init.method));
  assert.equal(h.published.length, 0);
});

test('an active history bar follows its date across a change of day', () => {
  const chosen = [];
  const bars = ['2027-01-01','2027-01-02','2027-01-03'].map(date =>
    ({dataset:{date},click() {chosen.push(date);}}));
  const doc = {querySelectorAll:sel => sel === '.trend-bars button' ? bars : [],getElementById:() => null};
  const win = {location:{pathname:'/history.html'},requestAnimationFrame:fn => fn(),scrollTo:() => {}};
  restorePage(doc,win,{path:'/history.html',day:'2027-01-02'});
  restorePage(doc,win,{path:'/history.html',day:'2026-12-31'});
  assert.deepEqual(chosen,['2027-01-02']);
});
