const fs = require('fs');
const vm = require('vm');
const assert = require('assert/strict');
const context = vm.createContext({SpreadsheetApp: {flush() {}}});
vm.runInContext(fs.readFileSync('integrations/google-sheets/Code.gs', 'utf8'), context);
const headers = vm.runInContext('HEADERS', context);
let rows = [Array.from(headers)];
const sheet = {
  getLastRow: () => rows.length,
  getRange(r,c,h=1,w=1) {return {
    getValues: () => rows.slice(r-1,r-1+h).map(x => x.slice(c-1,c-1+w)),
    getValue: () => rows[r-1][c-1],
    setValues(values) { values.forEach((v,i) => { rows[r-1+i] = Array.from(v); }); }
  };}
};
const saved = {};
const props = {getProperty: k => saved[k], setProperty: (k,v) => saved[k]=v};
function row(id) { return ['co2-monitor',id,'2026-12-09T00:00:00+00:00','2026-12-09T08:00:00+08:00',800,700,'','','','','','',0,'','Mass estimated; see calibration log']; }
function request(action, values) {return context.processRequest({source:'co2-monitor',action,rows:values},sheet,props);}
assert.equal(request('status').last_id,0);
assert.equal(request('append',[row(1),row(2)]).appended,2);
assert.match(rows[1][13],/E2-F2/);
assert.equal(request('append',[row(1),row(2)]).appended,0);
assert.equal(request('append',[row(2),row(3)]).appended,1);
assert.equal(rows.length,4);
const invalid = row(4); invalid[12] = '=IMPORTDATA("example")';
assert.throws(() => request('append',[invalid]));
assert.throws(() => request('append',[row(5),row(4)]));
assert.equal(rows.length,4);
assert.throws(() => context.processRequest({source:'other',action:'status'},sheet,props));
console.log('Apps Script checks passed: checkpoints, retries, formulas, validation, source binding');
