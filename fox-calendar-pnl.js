/* Calendar: investment recovery from HomeClaw; actual bill day reports remain independent. */
(function(root){
'use strict';
const node=typeof module!=='undefined'&&module.exports;
function dayResult(report){
 const balance=report?.gridBalance;
 if(!balance?.available||!Number.isFinite(balance.value))return null;
 return balance.value===0?0:-balance.value;
}
function monthSummary(reports,year,month){
 const days=new Date(Date.UTC(year,month+1,0)).getUTCDate();
 let net=0,imports=0,exports=0,count=0;
 for(let day=1;day<=days;day++){
  const key=year+'-'+String(month+1).padStart(2,'0')+'-'+String(day).padStart(2,'0');
  const report=reports.get(key),value=dayResult(report);
  if(value===null)continue;
  net+=value;imports+=report.gridImport.cost;exports+=report.gridExport.cost;count++;
 }
 return {net:count?net:null,imports:count?imports:null,exports:count?exports:null,count,days,complete:count===days};
}
function monthBenefits(reports,year,month){
 const days=new Date(Date.UTC(year,month+1,0)).getUTCDate();
 const result={savings:null,savingsDays:0,forced:null,forcedDays:0,solarGain:null,solarDays:0,days};
 let saved=0,forced=0,solar=0;
 for(let day=1;day<=days;day++){
  const key=year+'-'+String(month+1).padStart(2,'0')+'-'+String(day).padStart(2,'0');
  const r=reports.get(key);
  if(r?.savings?.available&&Number.isFinite(r.savings.value)){
   saved+=r.savings.value;result.savingsDays++;
  }
  if(r?.forceExport?.available&&Number.isFinite(r.forceExport.value)){
   forced+=r.forceExport.value;result.forcedDays++;
  }
  if(r?.solarStorage?.available&&Number.isFinite(r.solarStorage.value)){
   solar+=r.solarStorage.value;result.solarDays++;
  }
 }
 if(result.savingsDays)result.savings=saved;
 if(result.forcedDays)result.forced=forced;
 if(result.solarDays)result.solarGain=solar;
 return result;
}
function recoverySummary(reports,year,month){
 const days=new Date(Date.UTC(year,month+1,0)).getUTCDate();
 let net=0,house=0,solar=0,exports=0,charge=0,rewards=0,points=0,happy=0,pending=0,pendingPack=0,pendingPoints=0,count=0,complete=0;
 for(let day=1;day<=days;day++){
  const key=year+'-'+String(month+1).padStart(2,'0')+'-'+String(day).padStart(2,'0');
  const r=reports.get(key);if(!r)continue;
  pending+=r.pendingCreditGbp??0;pendingPack+=r.pendingChargePackGbp??0;pendingPoints+=r.pendingOctopointsGbp??0;
  if(!Number.isFinite(r.recoveryGbp))continue;
  net+=r.recoveryGbp;house+=r.batteryHouseGrossGbp;solar+=r.solarHouseGrossGbp;
  exports+=r.exportGbp;charge+=r.gridChargeCostGbp;rewards+=r.chargePackRewardGbp??0;happy+=r.weekendHappyHourCreditGbp??0;points+=r.octopointsCreditGbp??0;count++;if(r.complete)complete++;
 }
 return {net:count?net:null,house,solar,exports,charge,rewards,points,happy,pending,pendingPack,pendingPoints,count,complete,days};
}
const api={dayResult,monthSummary,monthBenefits,recoverySummary};
if(node){module.exports=api;return;}
const reports=new Map(),recovery=new Map();
const cash=n=>(n<0?'−£':'£')+Math.abs(n).toFixed(2);
const state=n=>n===null?'missing':n>0?'profit':n<0?'loss':'even';
function render(){
 const grid=document.getElementById('v4CalendarGrid'),summary=document.getElementById('foxCalendarMonthPnl');
 if(!grid||!summary||typeof v4CalendarMonth==='undefined')return;
 const year=v4CalendarMonth.getFullYear(),month=v4CalendarMonth.getMonth();
 const s=recoverySummary(recovery,year,month);
 summary.className='fox-month-pnl '+state(s.net);
 const expanded=summary.children[2]?.open;
 summary.replaceChildren();
 const title=document.createElement('strong');
 title.textContent=s.net===null?'Recorded investment recovery · awaiting readings':'Recorded investment recovery · '+cash(s.net);
 summary.append(title);
 const detail=document.createElement('p');
 detail.textContent=s.count===0?'No matched battery, meter, tariff or reward records yet.':
  s.count+' of '+s.days+' days · '+s.complete+' fully matched'+(s.complete<s.count?' · Partial total':'')+'';
 summary.append(detail);
 if(s.count||s.pending){
  const extra=document.createElement('p');extra.className='fox-month-benefits';
  extra.textContent=s.count?'Battery household avoided cost '+cash(s.house)+' · Separate solar household estimate (not in recovery) '+cash(s.solar)+
   ' · Export earnings '+cash(s.exports)+' · Less grid battery charging '+cash(s.charge)+' · Posted Charge Pack rewards '+cash(s.rewards)+' · Weekend Happy Hour '+cash(s.happy)+' · Posted redeemed Octopoints '+cash(s.points)+'.':'';
  if(s.pending)extra.textContent+=' Awaiting issue (not counted): '+cash(s.pending)+' · Charge Pack '+cash(s.pendingPack)+' · Octopoints '+cash(s.pendingPoints)+'.';
  extra.textContent=extra.textContent.split(' · ').join('\n');
  const details=document.createElement('details'),label=document.createElement('summary');
  label.textContent='Monthly breakdown'+(s.pending?' · pending credits':'');
  details.open=!!expanded;
  details.append(label,extra);
  summary.append(details);
 }
 const offset=(new Date(year,month,1).getDay()+6)%7;
 for(let day=1;day<=s.days;day++){
  const cell=grid.children[7+offset+day-1];if(!cell)continue;
  const key=year+'-'+String(month+1).padStart(2,'0')+'-'+String(day).padStart(2,'0');
  const amount=cell.children[1];if(!amount)continue;
  const row=recovery.get(key),value=Number.isFinite(row?.recoveryGbp)?row.recoveryGbp:null;
  cell.dataset.pnl=state(value);amount.className='fox-day-pnl';
  amount.textContent=value===null?(row?.pendingCreditGbp?'Credits awaiting issue':'Awaiting readings'):(row.complete?'':'~')+(value>0?'+':'')+cash(value);
  const label=(value===null?'Investment recovery unavailable':(row.complete?'Recorded recovery ':'Partial recorded recovery ')+cash(value))+(row?.creditOnly?' · Credits only; energy day unfinished':'')+(row?.pendingCreditGbp?' · '+cash(row.pendingCreditGbp)+' awaiting issue (not counted)':'');
  cell.title=key+' · '+label+' · Open Happy Hour / Octopus sessions';
  cell.setAttribute('aria-label',key+', '+label+'. Open Happy Hour and Octopus sessions');
 }
}
function setup(){
 const calendar=document.getElementById('v4Calendar');if(!calendar)return;
 calendar.querySelector('h3').textContent='Investment recovery & Happy Hours';
 for(const p of Array.from(calendar.children).filter(x=>x.tagName==='P'))p.remove();
 const intro=document.createElement('p');intro.id='foxCalendarExplanation';intro.className='note';intro.textContent='Tap a day for savings and Octopus sessions.';
 calendar.querySelector('h3').after(intro);
 const summary=document.createElement('div');summary.id='foxCalendarMonthPnl';summary.setAttribute('aria-live','polite');
 const grid=document.getElementById('v4CalendarGrid');grid.before(summary);
 const legend=document.createElement('p');legend.id='foxCalendarLegend';legend.className='note';legend.textContent='Green = gain · Red = loss · ~ = partial';grid.after(legend);
 const actual=document.getElementById('foxActualCosts');if(actual&&actual.parentElement===calendar.parentElement)actual.before(calendar);
 const original=v4RenderCalendar;
 v4RenderCalendar=function(...args){original(...args);render();};
 render();
}
// For future authenticated adapters only; calculates from validated recorded streams.
root.FoxCalendarPnl={...api,
 getReport(endDay){return reports.get(endDay)||null;},
 getRecovery(endDay){return recovery.get(endDay)||null;},
 getRecoveryHistory(){return Array.from(recovery.values());},
 setRecovery(payload){
  recovery.clear();
  if(payload?.quality==='recorded_system_recovery'&&Array.isArray(payload.days)){
   for(const r of payload.days){
    if(!/^\d{4}-\d{2}-\d{2}$/.test(r?.day))continue;
    const usable=(r.matchedIntervals>0||r.exportIntervals>0||r.rewardCount>0)&&
      ['recoveryGbp','batteryHouseGrossGbp','solarHouseGrossGbp','exportGbp','gridChargeCostGbp'].every(k=>Number.isFinite(r[k]));
    const pendingOnly=r.recoveryGbp===null&&r.pendingCreditCount>0&&Number.isFinite(r.pendingCreditGbp);
    if(usable||pendingOnly)recovery.set(r.day,r);
   }
  }
  render();
  if(typeof CustomEvent==='function'&&typeof document.dispatchEvent==='function')
   document.dispatchEvent(new CustomEvent('fox:investment-recovery-updated'));
 },
 // Verified in-memory accounting days only. Does not include demos or guessed readings.
 getVerifiedPaybackHistory(){return Array.from(reports,(entry)=>({day:entry[0],savings:entry[1].savings,forceNet:entry[1].forceNet,solarStorage:entry[1].solarStorage,directSolarUplift:entry[1].directSolarUplift}));},
 recordDay(endDay,input,now=Date.now()){
 const report=root.FoxActualReport.build(endDay,input,now);
 reports.set(endDay,report);render();
 if(typeof CustomEvent==='function'&&typeof document.dispatchEvent==='function')
  document.dispatchEvent(new CustomEvent('fox:recorded-day-updated',{detail:{day:endDay}}));
 return report;
}};
if(document.readyState!=='complete')document.addEventListener('DOMContentLoaded',setup);else setup();
})(typeof window!=='undefined'?window:globalThis);
