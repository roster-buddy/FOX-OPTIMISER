'use strict';
const assert=require('node:assert/strict'),fs=require('node:fs'),vm=require('node:vm');
const dates=require('./fox-actual-costs.js');
const nodes={};
function el(tag){return {tagName:tag.toUpperCase(),children:[],dataset:{},attrs:{},textContent:'',className:'',append(...x){this.children.push(...x);},replaceChildren(...x){this.children=x;},setAttribute(k,v){this.attrs[k]=v;},before(x){if(x.id)nodes[x.id]=x;},after(){},remove(){}};}
const heading=el('h3'),calendar=el('section'),grid=el('div');
calendar.querySelector=()=>heading;calendar.children=[];
nodes.v4Calendar=calendar;nodes.v4CalendarGrid=grid;
let opened=0;
for(let i=0;i<42;i++){const cell=el('div');cell.children=[el('div'),el('div')];cell.onclick=()=>opened++;grid.children.push(cell);}
let baseRenders=0;
const ctx={Date,Map,Number,Array,String,document:{readyState:'complete',getElementById:id=>nodes[id],createElement:el},v4CalendarMonth:new Date('2026-10-01T12:00Z'),v4RenderCalendar(){baseRenders++;},window:{FoxActualReport:require('./fox-actual-report.js')}};
vm.createContext(ctx);vm.runInContext(fs.readFileSync('fox-calendar-pnl.js','utf8'),ctx);
const offset=3,index=7+offset+25-1,cell=grid.children[index],handler=cell.onclick;
assert.equal(cell.dataset.pnl,'missing');
const w=dates.windowFor('2026-10-25');
const stream=value=>Array.from({length:(w.end-w.start)/1800000},(_,i)=>({start:w.start+i*1800000,end:w.start+(i+1)*1800000,source:'octopus',measured:true,value}));
const input={streams:{gridImport:stream(.1),gridExport:stream(.5)},tariffs:{import:[{...w,pence:10,confirmed:true}],export:[{...w,pence:20,confirmed:true}]}};
ctx.window.FoxCalendarPnl.recordDay('2026-10-25',input,w.end);
assert.equal(cell.dataset.pnl,'missing','Actual bill is not investment recovery');
const setRecovery=(value,complete=true)=>ctx.window.FoxCalendarPnl.setRecovery({quality:'recorded_system_recovery',days:[{
 day:'2026-10-25',matchedIntervals:48,complete,recoveryGbp:value,
 batteryHouseGrossGbp:1.1095,solarHouseGrossGbp:0,exportGbp:0,gridChargeCostGbp:.165
}]});
setRecovery(.9445);
assert.equal(cell.dataset.pnl,'profit');assert.equal(cell.children[1].textContent,'+£0.94');
assert.equal(cell.onclick,handler);cell.onclick();assert.equal(opened,1,'Happy Hour date handler remains attached');
assert.match(nodes.foxCalendarMonthPnl.children[0].textContent,/Recorded investment recovery/);
assert.match(nodes.foxCalendarMonthPnl.children[1].textContent,/1 of 31 days/);
setRecovery(-.30,false);
assert.equal(cell.dataset.pnl,'loss');assert.equal(cell.children[1].textContent,'~−£0.30');
assert.equal(ctx.window.FoxCalendarPnl.getRecoveryHistory().length,1);
ctx.window.FoxCalendarPnl.setRecovery({quality:'invalid',days:[]});
assert.equal(cell.dataset.pnl,'missing');
ctx.window.FoxCalendarPnl.setRecovery({quality:'recorded_system_recovery',days:[{
 day:'2026-10-25',matchedIntervals:0,exportIntervals:0,rewardCount:1,chargePackRewardGbp:1.25,
 complete:false,recoveryGbp:1.25,batteryHouseGrossGbp:0,solarHouseGrossGbp:0,exportGbp:0,gridChargeCostGbp:0
}]});
assert.equal(cell.children[1].textContent,'~+£1.25');
assert.match(nodes.foxCalendarMonthPnl.children[2].children[1].textContent,/Charge Pack rewards £1.25/);
ctx.window.FoxCalendarPnl.setRecovery({quality:'recorded_system_recovery',days:[{
 day:'2026-10-25',matchedIntervals:0,exportIntervals:0,rewardCount:0,chargePackRewardGbp:0,
 pendingCreditGbp:2.18,pendingOctopointsGbp:2.18,pendingCreditCount:1,creditOnly:true,
 complete:false,recoveryGbp:null,batteryHouseGrossGbp:null,solarHouseGrossGbp:null,exportGbp:null,gridChargeCostGbp:null
}]});
assert.equal(cell.dataset.pnl,'missing');
assert.equal(cell.children[1].textContent,'Credits awaiting issue');
assert.match(nodes.foxCalendarMonthPnl.children[2].children[1].textContent,/Awaiting issue \(not counted\): £2.18/);
assert.match(nodes.foxCalendarMonthPnl.children[0].textContent,/awaiting readings/);
ctx.window.FoxCalendarPnl.setRecovery({quality:'estimated_system_recovery',days:[{
 day:'2026-10-25',rewardCount:1,recoveryGbp:2.18,batteryHouseGrossGbp:0,solarHouseGrossGbp:0,exportGbp:0,gridChargeCostGbp:0
}]});
assert.equal(ctx.window.FoxCalendarPnl.getRecoveryHistory().length,0,'Old pending-included responses rejected');
setRecovery(.9445);
ctx.v4CalendarMonth=new Date('2026-11-01T12:00Z');ctx.v4RenderCalendar();
assert.equal(baseRenders,1);assert.match(nodes.foxCalendarMonthPnl.children[0].textContent,/awaiting/);
console.log('CALENDAR UI PASS: green/red results, partial month, month navigation and preserved booking handler');
