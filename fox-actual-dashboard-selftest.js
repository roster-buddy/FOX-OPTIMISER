'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
function element(){return {children:[],style:{},value:'',textContent:'',append(x){this.children.push(x);},prepend(x){this.children.unshift(x);},replaceChildren(){this.children=[];},addEventListener(name,fn){this[name]=fn;}};}
const host=element(),panel=element(),input=element(),period=element(),rows=element();
panel.querySelector=selector=>({'#foxActualEnd':input,'#foxActualPeriod':period,'#foxActualRows':rows})[selector];
let start;const listeners={};
const ctx={Intl,Date,Set,window:{FoxActualReport:require('./fox-actual-report.js')},document:{readyState:'interactive',addEventListener(event,fn){if(event==='DOMContentLoaded')start=fn;else listeners[event]=fn;},querySelector:()=>host,createElement:tag=>tag==='section'?panel:element()}};
vm.createContext(ctx);vm.runInContext(fs.readFileSync('fox-actual-costs.js','utf8'),ctx);
assert.equal(host.children.length,0,'Wait until report dependency has loaded');start();
assert.equal(host.children.length,1);assert.equal(rows.children.length,10);
assert(rows.children.every(row=>row.children[1].textContent==='Data unavailable'));
assert(rows.children.every(row=>row.children[2].textContent==='Data unavailable'));
assert(rows.children.some(row=>row.children[3].textContent==='No recorded readings'));
input.value='2026-10-25';input.change();
assert.match(period.textContent,/25 hours/);
assert.equal(rows.children.length,10,'Changing date replaces rows');
console.log('ACTUAL DASHBOARD PASS: dependency startup, unavailable costs, reasons and DST date changes');


input.value='2026-02-30';input.change();
assert.equal(rows.children.length,0,'Invalid date clears the previous report');
assert.match(period.textContent,/valid end date/);
input.value='2026-10-25';input.change();
assert.equal(rows.children.length,10,'Valid date restores report rows');

// A local authenticated adapter refreshes the same selected date without forecasts.
const window=ctx.window.FoxActualCosts.windowFor(input.value);
const measured=[{start:window.start,end:window.end,value:5,measured:true,source:'octopus'}];
ctx.window.FoxLocalAccounting={input:{streams:{gridImport:measured,gridExport:measured},tariffs:{import:[{...window,pence:20,confirmed:true}],export:[{...window,pence:12,confirmed:true}]}}};
listeners['fox:local-accounting-updated']();
assert.equal(rows.children[0].children[2].textContent,'£1.00');
assert.equal(rows.children[1].children[2].textContent,'£0.60');
assert.equal(rows.children[8].children[2].textContent,'£0.40');
assert.equal(rows.children[2].children[2].textContent,'Data unavailable','No invented battery charging costs');
console.log('LOCAL ACCOUNTING DASHBOARD PASS: selected-date refresh, recorded pricing and missing battery data');

