const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const cost = require('../dashboard/cost.js');

function fixtureRows() {
  return [
    { date: '2026-11-02', item: '年费工具充值', amount: '948 元' },
    { date: '2026-11-04', item: 'GPT 分摊结清', amount: '-240.00 元（回款冲抵）' },
    { date: '2026-11-07', item: 'DeepSeek API 获赠算力额度', amount: '0 元（获赠 1,100 元额度）' },
    { date: '2026-11-08', item: '不明外币充值', amount: '12.00 USD' },
    { date: '2026-11-09', item: '卡片实际扣款', amount: '100 美元/月（实扣 667 元）' },
    { date: '2026-11-10', item: '现金退款冲抵', amount: '5 元（退款冲抵）' },
    { date: '2026-12-02', item: '另一月充值', amount: '50 元' },
    { date: '2026-11-31', item: '无效日期', amount: '999 元' },
  ];
}

function testAmountClassification() {
  assert.deepEqual(cost.parseCnyAmount('948 元'), { kind: 'debit', amount: 948, note: '' });
  assert.equal(cost.parseCnyAmount('-240.00 元（回款冲抵）').kind, 'offset');
  assert.equal(cost.parseCnyAmount('-240.00 元（回款冲抵）').amount, 240);
  assert.equal(cost.parseCnyAmount('0 元（获赠 1,100 元额度）', 'API 获赠额度').kind, 'gift');
  assert.equal(cost.parseCnyAmount('0 元').kind, 'zero');
  assert.equal(cost.parseCnyAmount('5 元（退款冲抵）', '卡退款').kind, 'offset');
  assert.equal(cost.parseCnyAmount('100 美元/月（实扣 667 元）').amount, 667);
  assert.equal(cost.parseCnyAmount('100 美元/月（实扣 667 元）').kind, 'debit');
  assert.equal(cost.parseCnyAmount('12.00 USD').kind, 'unknown');
  assert.equal(cost.parseCnyAmount('1,100 TRY').kind, 'unknown');
}

function testMonthlyTotals() {
  const entries = cost.parseLedgerRows(fixtureRows());
  assert.deepEqual(cost.availableMonths(entries), ['2026-12', '2026-11']);
  const november = cost.summarizeMonth(entries, '2026-11');
  assert.equal(november.count, 6);
  assert.equal(november.debits, 1615);
  assert.equal(november.offsets, 245);
  assert.equal(november.net, 1370);
  assert.equal(november.unknownCount, 1);
  assert.equal(november.giftCount, 1);
  assert.equal(cost.summarizeMonth(entries, '2026-12').net, 50);
  assert.equal(entries.some((entry) => entry.date === '2026-11-31'), false);
}

class Element {
  constructor(tag, className = '', textContent = '') {
    this.tagName = tag.toUpperCase();
    this.className = className;
    this.textContent = textContent;
    this.children = [];
    this.attributes = {};
    this.listeners = {};
    this.value = '';
    this.id = '';
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes; }
  setAttribute(name, value) { this.attributes[name] = String(value); }
  addEventListener(name, callback) { this.listeners[name] = callback; }
  insertAdjacentElement(position, node) { this.inserted = { position, node }; }
  querySelector(selector) {
    if (selector === '.ldate') return this.cells?.[0] || null;
    if (selector === '.litem') return this.cells?.[1] || null;
    if (selector === '.amt') return this.cells?.[2] || null;
    return null;
  }
  querySelectorAll(selector) {
    if (selector === 'td') return this.cells || [];
    if (selector === 'tbody tr' && this.tagName === 'TABLE') return this.rows || [];
    return [];
  }
}

function syntheticReportDocument() {
  const summary = new Element('div', 'summary-strip subs-kpi');
  const table = new Element('table', 'ledger');
  table.rows = fixtureRows().slice(0, 7).map((row, idx) => {
    const tr = new Element('tr', idx >= 5 ? 'ledger-extra' : '');
    tr.hidden = idx >= 5; // Same collapsed-row state used by the Python report renderer.
    tr.cells = [
      new Element('td', 'ldate', row.date),
      new Element('td', 'litem', row.item),
      new Element('td', 'amt', row.amount),
    ];
    return tr;
  });
  return {
    readyState: 'complete',
    summary,
    table,
    querySelector(selector) {
      if (selector === '.summary-strip.subs-kpi') return this.summary;
      if (selector === 'table.ledger') return this.table;
      return null;
    },
    getElementById(id) { return id === 'costViewPanel' ? this.panel || null : null; },
    createElement(tag) { return new Element(tag); },
    rememberPanel(panel) { this.panel = panel; },
  };
}

function walk(node, result = []) {
  if (!node || typeof node !== 'object') return result;
  result.push(node);
  for (const child of node.children || []) walk(child, result);
  return result;
}

function testReportDomIntegration() {
  const doc = syntheticReportDocument();
  assert.equal(cost.mount(doc), true);
  const panel = doc.summary.inserted.node;
  doc.rememberPanel(panel);
  assert.equal(doc.summary.inserted.position, 'afterend');
  const nodes = walk(panel);
  let labels = nodes.map((node) => node.textContent);
  assert.ok(labels.includes('2026-11'));
  const picker = nodes.find((node) => node.id === 'costViewMonth');
  assert.ok(picker);
  picker.value = '2026-11';
  picker.listeners.change();
  labels = walk(panel).map((node) => node.textContent);
  assert.ok(labels.includes('1,615.00 元'));
  assert.ok(labels.includes('245.00 元'));
  assert.ok(labels.includes('1,370.00 元'));
  assert.ok(labels.includes('1 笔'));
  assert.ok(labels.includes('0 元（获赠 1,100 元额度）'));
  assert.ok(labels.includes('金额 / 说明'));
  picker.value = '2026-12';
  picker.listeners.change();
  const updated = walk(panel).map((node) => node.textContent);
  assert.ok(updated.includes('50.00 元'));
  assert.equal(cost.mount(doc), false); // one panel per report page

  const source = fs.readFileSync(path.join(__dirname, '..', 'quota_report.py'), 'utf8');
  assert.match(source, /class="summary-strip subs-kpi"/);
  assert.match(source, /<table class="ledger">/);
  assert.match(source, /class="ledger-extra" hidden/);
}

testAmountClassification();
testMonthlyTotals();
testReportDomIntegration();
process.stdout.write('cost view tests passed\n');
