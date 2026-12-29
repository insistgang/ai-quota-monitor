// Optional end-to-end test: no accounts, network access or live usage needed.
const {test} = require('node:test');
const assert = require('node:assert/strict');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const {chromium} = require('playwright');

for (const width of [320,390,768,1360]) {
  test('offline demo at ' + width + 'px', async t => {
    const browser = await chromium.launch({channel:process.env.BROWSER_CHANNEL || undefined});
    t.after(() => browser.close());
    const page = await browser.newPage({viewport:{width,height:910},offline:true});
    const errors=[], requests=[];
    page.on('pageerror',e=>errors.push(e.message));
    page.on('request',r=>{if(r.url().startsWith('http'))requests.push(r.url());});
    page.setDefaultTimeout(5000);
    const fit = async () => assert.ok(await page.evaluate(() =>
      document.documentElement.scrollWidth <= innerWidth &&
      [...document.querySelectorAll('.cost-view__table-wrap, .card, .summary-strip, .trend')]
        .every(el=>el.scrollWidth <= el.clientWidth+1)));
    await page.goto(pathToFileURL(path.resolve(__dirname,'../docs/demo.html')).href);
    const theme = () => page.getAttribute('html', 'data-theme');
    assert.equal(await theme(), 'dark');
    assert.equal(await page.locator('.links a[href="demo.html"]').count(), 0);
    await page.click('.theme-button');
    assert.equal(await theme(), 'light');
    await page.reload();
    assert.equal(await theme(), 'light');
    await page.click('.theme-button');
    assert.equal(await theme(), 'dark');
    const count = () => page.locator('.account-grid .card:visible').count();
    assert.equal(await count(),6);
    await fit();
    assert.equal(await page.locator('.leo-mark').evaluate(img=>img.naturalWidth),180);
    assert.equal(await page.locator('.provider-icon').count(),6);
    assert.ok((await page.getAttribute('link[rel=icon]','href')).startsWith('data:image/png;base64,'));
    for (const [key, expected] of [['ok',2],['watch',3],['limited',1],['all',6]]) {
      const shortcut = page.locator('[data-summary="' + key + '"]');
      await shortcut.click();
      assert.equal(await count(),expected);
      assert.equal(await shortcut.getAttribute('aria-pressed'),'true');
    }
    await page.keyboard.press('/');
    assert.equal(await page.locator('input[type=search],#accountQuery').count(),0);
    assert.equal(await page.locator('.dial').count(),5);
    assert.ok(await page.evaluate(() => document.querySelector('.account-grid').getBoundingClientRect().bottom <= document.querySelector('.summary-strip').getBoundingClientRect().top));
    await page.click('[data-filter="codex"]');
    assert.equal(await count(),2);
    await page.selectOption('#accountOrder','desc');
    assert.match(await page.locator('.card:visible .name').first().innerText(),/Demo B/);
    await page.selectOption('#accountStatus','low');
    assert.equal(await count(),1);
    await page.locator('.card:visible .provider-icon').click();
    await page.waitForSelector('#history:visible');
    assert.equal(await page.inputValue('#sourceFilter'),'Codex · Demo A');
    assert.match(await page.innerText('h1'),/每日消耗/);
    await page.click('.brand');
    await page.waitForSelector('#overview:visible');
    assert.equal(await count(),1);
    await page.selectOption('#accountStatus','unknown');
    assert.equal(await count(),0);
    await page.click('#accountReset');
    await page.locator('[data-health=unknown] .account-link').click();
    await page.waitForSelector('.history-hint:visible');
    assert.equal(await page.inputValue('#sourceFilter'),'');
    await page.click('.brand');
    await page.waitForSelector('#overview:visible');
    await page.selectOption('#accountStatus','limited');
    assert.equal(await count(),1);
    assert.match(await page.locator('.card:visible .pill').innerText(),/5h 已满/);
    await page.click('a[href="#history"]');
    await page.waitForSelector('#history:visible');
    await fit();
    assert.equal(await page.locator('.trend-bars button').count(),7);
    await page.selectOption('#sourceFilter','Codex · Demo A');
    await page.click('[data-days="30"]');
    assert.equal(await page.locator('.trend-bars button').count(),30);
    const missing=page.locator('.trend-bars button.gap').first();
    await missing.click();
    assert.ok(await page.isVisible('#historyEmpty'));
    await missing.click();
    assert.ok(await page.isHidden('#historyEmpty'));
    await page.click('a[href="#subscriptions"]');
    await page.waitForSelector('#costViewMonth:visible');
    await fit();
    const net=page.locator('.cost-view__total--net strong');
    assert.equal(await net.innerText(),'110.00 元');
    await page.selectOption('#costViewMonth','2026-11');
    assert.equal(await net.innerText(),'140.00 元');
    await page.click('#ledgerToggle');
    assert.equal(await page.locator('table.ledger tbody tr:visible').count(),10);
    await page.goBack();
    await page.waitForSelector('#history:visible');
    assert.equal(await page.inputValue('#sourceFilter'),'Codex · Demo A');
    assert.deepEqual(errors,[]);assert.deepEqual(requests,[]);
  });
}
