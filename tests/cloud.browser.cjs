// Optional browser regression with synthetic cards, subscriptions and quota responses.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {execFileSync} = require('node:child_process');
const path = require('node:path');
const {chromium} = require('playwright');

const base = 'https://dashboard.example.invalid/ai-quota-monitor/';
const first = '2027-01-01 08:30:05';
const pages = JSON.parse(execFileSync('python3', ['-B', '-c', `import json,sys
sys.path.insert(0, 'tests')
from test_cloud import rows
from unittest.mock import patch
import quota_demo as demo,quota_report as qr
with (patch.object(qr, '_load_finance_config', return_value={}),
      patch.object(qr, '_load_finance', return_value=demo.subscriptions()),
      patch.object(qr, '_daily_deltas', return_value=demo.days()),
      patch.object(qr, '_public_hidden_codex_names', return_value=set())):
    print(json.dumps({name+'.html':qr.render_html(rows(), public=True, page=page, cloud_stamp='2027-01-01 08:30:05')
                      for name,page in [('index','overview'),('history','history'),('subscriptions','subscriptions')]}))
`], {
  cwd:path.resolve(__dirname, '..'), encoding:'utf8', maxBuffer:2*1024*1024
}));

test('cloud pages keep their filters and only the button requests collection', async t => {
  const browser = await chromium.launch({channel:process.env.BROWSER_CHANNEL || undefined});
  t.after(() => browser.close());
  const page = await browser.newPage({viewport:{width:1360,height:900}, timezoneId:'America/Los_Angeles'});
  const errors = [], posts = [];
  let stamp = first;
  let last = null;
  let pending = null;
  let unauthorized = false;
  page.on('pageerror', e => errors.push(e.message));
  page.setDefaultTimeout(12000);
  await page.route('**/*', async route => {
    const req = route.request(), url = new URL(req.url());
    if (!req.url().startsWith(base)) return route.abort();
    const pathname = url.pathname.slice(new URL(base).pathname.length) || 'index.html';
    if (pathname === 'api/refresh') {
      posts.push([req.method(), req.headers()['x-quota-refresh'], req.headers().origin, req.postData()]);
      if (unauthorized) return route.fulfill({status:401, body:'private response'});
      pending = 'job-' + posts.length;
      return route.fulfill({status:202,json:{busy:false,job:pending}});
    }
    if (pathname === 'api/state') {
      if (pending) {
        last = pending;
        pending = null;
        stamp = '2027-01-01 08:31:0' + posts.length;
      }
      return route.fulfill({json:{updating:false,job:null,last_job:last,outcome:'ok',
        total:9,fresh:9,published_at:stamp,collected_at:stamp}});
    }
    if (!Object.hasOwn(pages, pathname)) return route.fulfill({status:404,body:''});
    return route.fulfill({contentType:'text/html; charset=utf-8',body:pages[pathname].replaceAll(first,stamp)});
  });
  const doRefresh = async () => {
    const completed = page.waitForURL(url => url.searchParams.get('_quota_publish') === stamp && stamp !== first);
    await page.click('#quotaRefresh');
    await completed;
    await page.waitForSelector('#quotaRefreshStatus[data-state="ok"]');
    assert.match(await page.innerText('#quotaRefreshStatus'),/9\/9/);
    assert.equal(await page.getAttribute('meta[name="quota-generated-at"]','content'),stamp);
  };
  for (const name of Object.keys(pages)) {
    await page.goto(base + name);
    await page.waitForSelector('#quotaRefresh');
    for (const width of [320,390,768,871,1024,1360]) {
      await page.setViewportSize({width,height:880});
      assert.equal(await page.evaluate(() => {
        const r = document.querySelector('#quotaRefresh').getBoundingClientRect();
        const theme = document.querySelector('.theme-button').getBoundingClientRect();
        const brand = document.querySelector('.brand').getBoundingClientRect();
        return document.documentElement.scrollWidth <= innerWidth && r.left >= brand.right &&
          r.right <= theme.left && r.width > 40 && r.top < 45;
      }),true, name + ' fits ' + width);
    }
  }
  assert.equal(posts.length,0);
  await page.goto(base);
  await page.click('[data-filter="kimi"]');
  await page.selectOption('#accountOrder','desc');
  await page.click('.theme-button');
  assert.equal(await page.locator('.card:visible').count(),2);
  await doRefresh();
  assert.equal(await page.locator('.card:visible').count(),2);
  assert.equal(await page.inputValue('#accountOrder'),'desc');
  assert.equal(await page.getAttribute('html','data-theme'),'light');
  await page.click('a[href="history.html"]');
  await page.selectOption('#sourceFilter','Codex · Demo A');
  await page.click('[data-days="30"]');
  await page.locator('.trend-bars button').nth(9).click();
  const chosen = await page.getAttribute('.trend-bars [aria-pressed="true"]','aria-label');
  await doRefresh();
  assert.equal(await page.inputValue('#sourceFilter'),'Codex · Demo A');
  assert.equal(await page.locator('.trend-bars button').count(),30);
  assert.equal(await page.getAttribute('.trend-bars [aria-pressed="true"]','aria-label'),chosen);
  await page.click('a[href="subscriptions.html"]');
  await page.selectOption('#costViewMonth','2026-11');
  await page.click('#ledgerToggle');
  await doRefresh();
  assert.equal(await page.inputValue('#costViewMonth'),'2026-11');
  assert.equal(await page.getAttribute('#ledgerToggle','aria-expanded'),'true');
  unauthorized = true;
  await page.click('#quotaRefresh');
  await page.waitForSelector('#quotaRefreshStatus[data-state="error"]');
  assert.match(await page.innerText('#quotaRefreshStatus'),/登录/);
  assert.equal(await page.isEnabled('#quotaRefresh'),true);
  assert.ok(posts.length === 4 && posts.every(p => JSON.stringify(p) === JSON.stringify(['POST','1',new URL(base).origin,'{}'])));
  assert.deepEqual(errors,[]);
});
