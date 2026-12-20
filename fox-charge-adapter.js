/* Simulation adapter. No live schedule or hardware control.
Partial EV intervals: exact supplied energy, conservative whole-slot hold
and charging headroom. Household/solar inputs remain half-hour estimates. */
(function(root){
'use strict';
const node=typeof module!=='undefined'&&module.exports;
const policy=node?require('./fox-smart-charge-core.js'):root.FoxSmartChargeCore;
// Current local status only; no time-only Ohme schedule is promoted to
// a dated tariff window. Unknown, stale or plugged-in status fails closed.
function liveGuard(data,now=Date.now()){
 const unknown={hold:true,mode:'unknown',reason:'Ohme state unavailable or stale'};
 if(!data?.connected||!Number.isFinite(data.fetched_at)||now-data.fetched_at*1000>180000||data.fetched_at*1000>now+1000)return unknown;
 const fresh=r=>{
  const t=Date.parse(r?.last_reported||r?.last_updated||'');
  return Number.isFinite(t)&&now-t>=-1000&&now-t<=1200000;
 };
 const status=data.readings?.ev_status,power=data.readings?.ev_power,mode=data.readings?.ev_charge_mode;
 if(!fresh(status)||!fresh(power)||!Number.isFinite(power.value)||power.value<0)return unknown;
 const unit=String(power.unit||'').toLowerCase(),kw=unit==='w'?power.value/1000:unit==='kw'?power.value:null;
 if(kw===null)return unknown;
 const state=String(status.value||'').toLowerCase().trim();
 const chargeMode=fresh(mode)?String(mode.value||'').toLowerCase().trim():'';
 if(state==='unplugged'&&kw<=.05)return {hold:false,mode:'unplugged',reason:'Ohme unplugged, no charging power'};
 const max=/^(max|max charge|max_charge|max-charge|max charging|max_charging)$/.test(chargeMode);
 const dynamic=/^(dynamic|dynamic charge|dynamic charging|dynamic_charge|dynamic_charging|smart|smart charge|smart charging|smart_charge|smart_charging)$/.test(chargeMode);
 if(kw>.05||/charging/.test(state))return {hold:true,mode:max?'max':dynamic?'dynamic':'unknown',reason:'Ohme charging; battery hold, tariff not inferred'};
 return {hold:true,mode:max?'max':dynamic?'dynamic':'unknown',reason:'Plugged in or unconfirmed state; no dated safe schedule'};
}

function apply(slot,c){
 const start=Date.parse(slot.utc),end=start+1800000;
 if(!Number.isFinite(start)||start%1800000||
    !Number.isFinite(slot.house)||slot.house<0)
  throw Error('Invalid charging adapter interval');
 const parts=policy.segments(start,end,{
  ...c,houseKW:slot.house*2
 });
 const cheap=parts.every(x=>x.cheap);
 const flexCharge=parts.some(x=>x.flexCharge);
 const hold=parts.some(x=>x.hold)||c.liveEvGuard===true;
 return {
  ...slot,
  importP:cheap?c.cheapP:c.peakP,
  cheap,flexCharge,hold,
  ev:parts.reduce((sum,x)=>sum+x.evKWh,0),
  gridHeadroomKWh:Math.min(...parts.map(x=>x.gridHeadroomKW))*.5,
  gridConflict:parts.some(x=>x.gridConflict),
  allowExport:!!slot.allowExport&&!hold,
  chargingSimulated:true,
  partialEVApproximation:parts.length>1,
  chargingSegments:parts
 };
}
const api={apply,liveGuard};
if(node)module.exports=api;
else root.FoxChargeAdapter=api;
})(typeof window!=='undefined'?window:globalThis);
