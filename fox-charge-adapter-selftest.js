'use strict';
const assert=require('node:assert/strict');
const adapter=require('./fox-charge-adapter.js');
const scheduler=require('./fox-schedule-core.js');
const start='2026-10-27T12:00:00Z';
const end='2026-10-27T12:30:00Z';
const base={
 utc:start,clock:12,solar:0,house:.15,
 price:30,importP:28,allowExport:true,checkpoint:true
};
const cfg={
 mode:'smart',confirmed:true,cheapP:7,peakP:28,
 gridKW:8.3,evMaxKW:11,smartWindows:[{start,end}],
 evSchedule:[{start,end,kw:7}]
};
let slot=adapter.apply(base,cfg);
assert.equal(slot.cheap,true);
assert.equal(slot.flexCharge,true);
assert.equal(slot.ev,3.5);
assert.equal(slot.allowExport,false);
assert.ok(Math.abs(slot.gridHeadroomKWh-.5)<1e-9);

slot=adapter.apply(base,{
 ...cfg,mode:'max',confirmed:false,smartWindows:[],
 evSchedule:[{
  start:'2026-10-27T12:10:00Z',
  end:'2026-10-27T12:20:00Z',kw:9
 }]
});
assert.equal(slot.importP,28);
assert.equal(slot.ev,1.5);
assert.equal(slot.gridConflict,true);
assert.equal(slot.hold,true);
assert.equal(slot.partialEVApproximation,true);

const c={
 capacity:10,initial:5,eff:.9,min:.5,target:2,
 forcedFloor:2,chargeKW:5,dischargeKW:5,exportKW:3.5,
 refillP:7,wearP:0
};
slot=adapter.apply({...base,solar:1.15},{
 ...cfg,mode:'max',confirmed:false,smartWindows:[],
 evSchedule:[{start,end,kw:2}]
});
const r=scheduler.replay(c,[slot]);
assert.ok(Math.abs(r.grid)<1e-9);
assert.ok(Math.abs(r.steps[0].naturalExport)<1e-9);
assert.ok(Math.abs(r.end-5)<1e-9);
assert.equal(r.steps[0].batteryHome,0);
console.log('CHARGE ADAPTER PASS: tariff, fixed EV energy, conservative partial-slot protection, conflicts and solar-to-EV accounting');

const now=Date.parse(start), stamp=new Date(now).toISOString();
const reading=(value,unit)=>({value,unit,last_reported:stamp});
const live=(status,power,mode)=>({connected:true,fetched_at:now/1000,readings:{
 ev_status:reading(status),ev_power:reading(power,'kW'),ev_charge_mode:reading(mode)
}});
assert.equal(adapter.liveGuard(live('unplugged',0,null),now).hold,false);
assert.equal(adapter.liveGuard(live('charging',7,'dynamic'),now).hold,true);
assert.equal(adapter.liveGuard(live('charging',7,'max charge'),now).hold,true);
assert.equal(adapter.liveGuard(live('plugged',0,null),now).hold,true);
assert.equal(adapter.liveGuard(live('unplugged',0,null),now+300000).hold,true);
assert.equal(adapter.liveGuard(null,now).hold,true);
slot=adapter.apply(base,{...cfg,smartWindows:[],evSchedule:[],liveEvGuard:true});
assert.equal(slot.hold,true);
assert.equal(slot.allowExport,false);
assert.equal(scheduler.replay(c,[slot]).steps[0].batteryHome,0);
console.log('OHME LIVE GUARD PASS');

// Actual daytime observation is not an approved dated tariff window.
const observed=live('charging',6.519,'smart_charge');
observed.readings.ev_charge_slots={...reading('15:14-15:30, 21:30-23:00, 23:30-03:47'),status:'available'};
let advice=adapter.liveAdvice(observed,now);
assert.equal(advice.activeSmart,true);
assert.equal(advice.extraCheapVerified,false);
assert.equal(advice.regularCheap,false);
assert.match(advice.title,/6\.52 kW/);
assert.match(advice.detail,/not confirmed/);
assert.match(advice.recommendation,/preserve battery SOC/);
assert.equal(advice.schedule,observed.readings.ev_charge_slots.value);
assert.equal(adapter.liveAdvice(observed,now+300000).schedule,null);
assert.equal(adapter.liveAdvice(live('charging',7,'max charge'),now).activeSmart,false);
assert.equal(adapter.liveAdvice(live('plugged_in',0,'smart_charge'),now).activeSmart,false);
assert.equal(adapter.liveAdvice(live('charging',7,'smart_charge'),now+300000).activeSmart,false);
assert.equal(adapter.liveAdvice(null,now).hold,true);

// A verified simulated daytime cheap slot uses solar/mains, not battery.
slot=adapter.apply(base,cfg);
const held=scheduler.replay(c,[slot],[3],[0]);
assert.equal(held.steps[0].batteryHome,0);
assert.equal(held.steps[0].forced,0);
assert.equal(held.steps[0].chargeGrid,0);
assert.equal(held.steps[0].ending,5);
assert.ok(Math.abs(held.grid-(base.house+3.5))<1e-9);
const topup=scheduler.replay(c,[slot],[3],[.5]);
assert.ok(Math.abs(topup.steps[0].chargeGrid-.5)<1e-9);
assert.ok(Math.abs(topup.end-5.45)<1e-9);

// Unverified live EV load must not be treated as zero EV load or free power.
slot=adapter.apply(base,{...cfg,smartWindows:[],evSchedule:[],liveEvGuard:true});
assert.equal(slot.cheap,false);
assert.equal(slot.gridHeadroomKWh,0);
assert.equal(scheduler.replay(c,[slot],[3],[3]).steps[0].forced,0);
slot=adapter.apply({...base,utc:'2026-10-27T00:00:00Z'},{
 ...cfg,smartWindows:[],evSchedule:[],liveEvGuard:true
});
assert.equal(slot.cheap,true);
assert.equal(scheduler.replay(c,[slot]).steps[0].chargeGrid,0);
console.log('LIVE SMART ADVICE PASS: eligibility separate, household grid hold, bounded top-up and unknown-headroom guard');

// Observed partial smart charge persists through the current half-hour only.
const latch={start:now/1000,end:now/1000+1800,observedSmart:true,observedMax:false,candidate:true,smartSeconds:120,unclassifiedSeconds:80000,supplierVerified:false};
const later=now+20*60000;
const stopped=live('unplugged',0,'smart_charge');
stopped.fetched_at=later/1000;
for(const key of ['ev_status','ev_power'])stopped.readings[key].last_reported=new Date(later).toISOString();
stopped.smartChargeWindow=latch;
advice=adapter.liveAdvice(stopped,later);
assert.equal(advice.windowHold,true);
assert.equal(advice.baseHold,false);
assert.equal(advice.hold,true);
assert.equal(advice.extraCheapVerified,false);
assert.match(advice.detail,/12:30 UK/);
slot=adapter.apply(base,{...cfg,smartWindows:[],evSchedule:[],liveEvGuard:advice.baseHold,liveWindow:advice.window});
assert.equal(slot.cheap,false);
assert.equal(slot.allowExport,false);
assert.equal(slot.gridHeadroomKWh,0);
assert.equal(scheduler.replay(c,[slot],[3],[3]).steps[0].batteryHome,0);
const nextSlot={...base,utc:end};
assert.equal(adapter.apply(nextSlot,{...cfg,smartWindows:[],evSchedule:[],liveEvGuard:false,liveWindow:advice.window}).hold,false);
const boundary=now+1800000;
stopped.fetched_at=boundary/1000;
for(const key of ['ev_status','ev_power'])stopped.readings[key].last_reported=new Date(boundary).toISOString();
assert.equal(adapter.liveGuard(stopped,boundary).hold,false);
stopped.readings.ev_status.status='unknown';
assert.equal(adapter.liveGuard(stopped,boundary).hold,true);
observed.smartChargeWindow={...latch,candidate:false,smartSeconds:21600};
assert.match(adapter.liveAdvice(observed,now).detail,/limit reached/);
observed.readings.ev_charge_slots.value='25:14-25:30';
assert.equal(adapter.liveAdvice(observed,now).schedule,null);
observed.readings.ev_charge_slots.value='15:30-16:00';
assert.equal(adapter.liveAdvice(observed,now).schedule,'15:30-16:00');
console.log('HALF-HOUR LATCH PASS: partial charge, expiry, unverified eligibility, stale and revised schedules');

// The EV allowance never consumes or cancels the household's regular window.
// Check the four UK-time boundaries in GMT and BST, with exhausted EV allowance.
for(const [utc,cheap] of [
 ['2026-12-21T23:00:00Z',false],['2026-12-21T23:30:00Z',true],
 ['2026-12-22T05:00:00Z',true],['2026-12-22T05:30:00Z',false],
 ['2026-07-21T22:00:00Z',false],['2026-07-21T22:30:00Z',true],
 ['2026-07-22T04:00:00Z',true],['2026-07-22T04:30:00Z',false]
]){
 const t=Date.parse(utc);
 const w={...latch,start:t/1000,end:t/1000+1800,candidate:false,smartSeconds:21600};
 const out=adapter.apply({...base,utc},{...cfg,smartWindows:[],evSchedule:[],liveWindow:w});
 assert.equal(out.cheap,cheap);
 assert.equal(out.importP,cheap?cfg.cheapP:cfg.peakP);
 const data={connected:true,fetched_at:t/1000,smartChargeWindow:w,readings:{}};
 const a=adapter.liveAdvice(data,t);
 assert.equal(a.regularCheap,cheap);
 assert.match(a.allowance,/EV only/);
 if(cheap){
  assert.match(a.detail,/regardless of the EV allowance/);
  assert.doesNotMatch(a.detail,/candidate withheld/);
 }
}
// After six hours of daytime EV charging, a known unplugged car does not
// prevent ordinary cheap household/battery charging later that night.
slot=adapter.apply({...base,utc:'2026-12-21T23:30:00Z'},{
 ...cfg,smartWindows:[],evSchedule:[],liveEvGuard:false
});
assert.equal(slot.cheap,true);
assert.ok(slot.gridHeadroomKWh>0);
assert.ok(scheduler.replay(c,[slot],[0],[1]).steps[0].chargeGrid>0);
console.log('EV ALLOWANCE INDEPENDENCE PASS: winter/summer boundaries and overnight battery top-up');
