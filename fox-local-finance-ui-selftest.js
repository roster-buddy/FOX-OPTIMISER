'use strict';
const assert=require('node:assert/strict'),vm=require('node:vm'),fs=require('node:fs');
function node(tag='div'){
 return {tagName:tag,children:[],dataset:{},style:{},events:{},textContent:'',value:'',
  append(...items){this.children.push(...items);},
  prepend(...items){this.children.unshift(...items);},
  replaceChildren(...items){this.children=items;},
  setAttribute(){},addEventListener(name,fn){this.events[name]=fn;},
  createTHead(){const e=node('thead');this.append(e);return e;},
  createTBody(){const e=node('tbody');this.append(e);return e;},
  insertRow(){const e=node('tr');this.append(e);return e;},
  insertCell(){const e=node('td');this.append(e);return e;}
 };
}
const panel=node('section'),slots={};
panel.querySelector=key=>slots[key]??(slots[key]=node());
const day={day:'2026-12-16',expected:48,
 import:{intervals:48,pricedIntervals:48,kwh:4.8,gbp:1.104},
 export:{intervals:48,pricedIntervals:48,kwh:4.8,gbp:1.4304},
 pnlGbp:.3264,exportVs12pGbp:.8544,standingGbp:null,chargePackCreditGbp:null};
const lifetime={days:73,pnlGbpDays:1,pnlGbp:.3264,exportVs12pGbpDays:1,exportVs12pGbp:.8544,
 import:{gbp:1.104,kwh:4.8,measuredDays:1,pricedDays:1},
 export:{gbp:1.4304,kwh:4.8,measuredDays:1,pricedDays:1},
 standingGbp:null,standingGbpDays:0,chargePackCreditGbp:null,chargePackCreditGbpDays:0};
const empty={days:30,pnlGbpDays:0,pnlGbp:null,exportVs12pGbpDays:0,exportVs12pGbp:null,
 import:{gbp:null,kwh:null,measuredDays:0,pricedDays:0},export:{gbp:null,kwh:null,measuredDays:0,pricedDays:0},
 standingGbp:null,standingGbpDays:0,chargePackCreditGbp:null,chargePackCreditGbpDays:0};
const data={streams:{gridImport:[],gridExport:[]},tariffs:{import:[],export:[]},
 providerDays:[],finance:{days:[day],lifetime,months:[{month:'2026-12',...lifetime},{month:'2026-11',...empty}],
 battery:{verifiedSavingsGbp:null,reason:'Verified flows unavailable'}},
 counterDiagnostics:{note:'Unverified counter changes',days:[{day:day.day,samples:10,changes:1,energy:null,evEstimatedKwh:null}]}};
const document={body:node(),readyState:'complete',querySelectorAll:()=>[],getElementById:()=>null,
 createElement:tag=>tag==='section'?panel:node(tag),addEventListener(){},dispatchEvent(){}};
const window={};
const requests=[];
const ctx={document,window,Intl,Date,Set,CustomEvent:function(){},setInterval(){},setTimeout(){},
 fetch:async(path)=>{requests.push(path);return {ok:true,json:async()=>path==='/api/live'?{connected:false,readings:{}}:data};}};
const all=e=>[e.textContent,...e.children.flatMap(all)].join(' ');
(async()=>{
 vm.runInNewContext(fs.readFileSync('monitor-ui.js','utf8'),ctx);
 await new Promise(resolve=>setImmediate(resolve));
 const finance=slots['[data-finance]'];
 assert.match(all(finance),/£0\.33/);
 assert.match(all(finance),/48\/48 priced/);
 assert.match(all(finance),/£4,800 battery recovery: Unavailable/);
 assert.match(all(finance),/all export, not battery profit/);
 assert.match(all(slots['[data-counters]']),/Unverified counter changes/);
 const selection=finance.children.find(e=>e.tagName==='select');
 selection.value='2026-11';selection.events.change();
 assert.match(all(finance),/0\/30 complete priced days/);
 assert(!all(finance).includes('£0.33'));
 assert.deepEqual(requests,['/api/live','/api/accounting']);
 console.log('LOCAL FINANCE UI PASS: monthly selection, daily table, coverage, missing data, separate estimate and read-only endpoints');
})().catch(e=>{console.error(e);process.exitCode=1;});
