'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const {dailySummary}=require('./fox-dashboard-layout');
assert.equal(dailySummary(null).home,null);
const day={day:'2026-12-19',expected:48,import:{intervals:48},export:{intervals:47,gbp:null},supplierEstimate:{intervals:48,homeGbp:0,evGbp:.4},netWithStandingAndCreditsGbp:null};
const missing={day:'2026-12-20',expected:48,import:{intervals:0},export:{intervals:0},supplierEstimate:{intervals:0}};
const a=dailySummary({days:[missing,day]});
assert.equal(a.day,day.day);assert.equal(a.latest,missing.day);assert.equal(a.home,0);assert.equal(a.ev,.4);assert.equal(a.exported,null);assert.equal(a.net,null);
const b=dailySummary({days:[{...day,export:{intervals:48,gbp:.9},netWithStandingAndCreditsGbp:.5,netCostContainsEstimate:true}]});
assert.equal(b.exported,.9);assert.equal(b.net,-.5);assert.equal(b.estimated,true);
const all=[];
function el(tag,id='',selectors=[]){const n={tag,id,children:[],dataset:{},attrs:{},textContent:'',hidden:false,selectors,parent:null,
 classList:{add(){}},setAttribute(k,v){this.attrs[k]=v;},
 remove(){if(this.parent){const a=this.parent.children;a.splice(a.indexOf(this),1);this.parent=null;}},
 append(...xs){for(const x of xs){x.remove();this.children.push(x);x.parent=this;}},
 prepend(x){this.insertBefore(x,this.children[0]);},
 insertBefore(x,y){if(x===y)return; x.remove();const i=this.children.indexOf(y);this.children.splice(i<0?this.children.length:i,0,x);x.parent=this;},
 after(x){this.parent.insertBefore(x,this.nextElementSibling);},
 get nextElementSibling(){return this.parent?.children[this.parent.children.indexOf(this)+1]||null;},
 replaceChildren(...xs){for(const x of [...this.children])x.remove();this.append(...xs);},
 addEventListener(k,fn){this[k]=fn;},matches(s){return this.selectors.some(x=>s.split(',').includes(x));},
 querySelector(s){if(s==='h2')return this.title;return this.selectors.some(x=>s.split(',').includes(x))?{}:null;},querySelectorAll(){return [];}};all.push(n);return n;}
const main=el('main'),actual=el('section','foxActualCosts');actual.title=el('h2');
const payback=el('section','foxBatteryPayback'),calendar=el('section','v4Calendar'),monitor=el('section','foxLocalMonitorDetails');
const learning=el('section','foxHouseholdLearning');
const chart=el('section','',['#priceChart']),metrics=el('section','',['.metrics']),settings=el('section','',['#settings']),advanced=el('section','legacy');
main.append(actual,chart,metrics,settings,advanced,calendar,monitor,learning);actual.append(payback);
let observer;const events={};
const context={window:{FoxDailyDashboardData:{finance:{days:[day]}}},document:{readyState:'complete',querySelector:s=>s==='main'?main:null,getElementById:id=>all.find(n=>n.id===id),createElement:tag=>el(tag),addEventListener:(name,fn)=>events[name]=fn},MutationObserver:class{constructor(fn){observer=fn;}observe(node,options){assert.equal(node,main);assert.equal(options.childList,true);}}};
vm.createContext(context);
vm.runInContext(fs.readFileSync('fox-dashboard-layout.js','utf8'),context);
const nav=all.find(n=>n.id==='foxDashboardNav');const daily=all.find(n=>n.id==='foxDailyCosts');
assert(nav&&daily);
assert.deepEqual(main.children.slice(2,5),[daily,calendar,payback]);
assert(actual.hidden&&!payback.hidden&&!calendar.hidden&&monitor.hidden&&chart.hidden&&settings.hidden&&advanced.hidden&&learning.hidden);
const intro=all.find(n=>n.id==='foxDashboardIntro');
assert(intro.hidden);
assert.equal(daily.children[2].children[0].children[1].textContent,'£0.00');
context.window.FoxDailyDashboardData.stale=true;events['fox:daily-costs-updated']();assert.match(daily.children[3].textContent,/stale/);
const select=label=>nav.children.find(n=>n.textContent===label).click();
select('Planning');assert(daily.hidden&&actual.hidden&&payback.hidden&&!chart.hidden&&!metrics.hidden&&!learning.hidden);
const shortcut=intro.children.find(n=>n.textContent==='View daily finances');assert(shortcut);shortcut.click();assert(!daily.hidden&&!payback.hidden);
select('Settings');assert(!settings.hidden&&chart.hidden);
select('Advanced');assert(!advanced.hidden&&!actual.hidden&&!monitor.hidden&&settings.hidden&&payback.hidden&&calendar.hidden);
const late=el('section','foxChargeScenarioPanel');main.append(late);observer();assert(late.hidden);
select('Settings');assert(!late.hidden);assert(main.children.includes(chart));
select('Daily costs');assert.equal(nav.children[0].attrs['aria-pressed'],'true');
const count=main.children.length;vm.runInContext(fs.readFileSync('fox-dashboard-layout.js','utf8'),context);assert.equal(main.children.length,count);
console.log('DASHBOARD LAYOUT PASS: measured summary, missing/stale data, three home cards, preserved report nodes and navigation');
