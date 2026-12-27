const {test}=require('node:test');
const assert=require('node:assert/strict');
const {series}=require('../dashboard/history.js');
const cost=require('../dashboard/cost.js');
const days=[
  {date:'2026-12-27',rows:[
    {name:'A',kind:'month',value:4,note:'部分记录'},
    {name:'A',kind:'week',value:20,note:''},
    {name:'B',kind:'week',value:10,note:'周期重置'}]},
  {date:'2026-12-25',rows:[]}
];
test('calendar gaps stay unknown and a source counts at most once per day',()=>{
  assert.deepEqual(series(days,3,'','').map(item=>item.value),[0,null,2]);
  assert.deepEqual(series(days,3,'A','month').map(item=>item.value),[null,null,4]);
  assert.equal(series(days,1,'A','week')[0].value,20);
  assert.equal(series(days,1,'B','week')[0].note,'周期重置');
  assert.equal(series(days,1,'A','month')[0].note,'部分记录');
});
test('ambiguous public aliases do not get combined',()=>{
  const day=days[0];
  const ambiguous={...day,rows:[...day.rows,day.rows[0]]};
  assert.equal(series([ambiguous],1,'A','month')[0].value,null);
});
test('compare posted amounts only for adjacent months with unambiguous currency',()=>{
  const entries=cost.parseLedgerRows([
    {date:'2025-12-10',amount:'500 元'},
    {date:'2026-01-10',amount:'80 元'},
    {date:'2026-01-11',amount:'-30 元'},
    {date:'2026-02-01',amount:'12 USD'},
    {date:'2026-04-01',amount:'200 元'},
  ]);
  assert.deepEqual(cost.comparePrevious(entries,cost.summarizeMonth(entries,'2026-01')),
    {month:'2025-12',net:500,diff:-450});
  for(const month of ['2026-02','2026-04'])assert.equal(cost.comparePrevious(entries,cost.summarizeMonth(entries,month)),null);
  for(const amount of ['¥500 JPY','1,2 元','1500 元获赠额度'])assert.equal(cost.parseCnyAmount(amount).kind,'unknown');
  assert.equal(cost.parseCnyAmount('10 元','Credit card').kind,'debit');
});
