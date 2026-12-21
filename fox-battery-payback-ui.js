/* Shared HomeClaw historical solar + battery investment recovery. Read-only.
   The actual bill and stricter verified battery-only core are not modified. */
(function(root){
'use strict';
const doc=root.document;
if(!doc||!root.FoxBatteryPaybackCore)return;
const target=root.FoxBatteryPaybackCore.DEFAULT_TARGET_GBP;
const money=n=>(n<0?'−£':'£')+Math.abs(n).toFixed(2);
function ukDay(){
 const f=new Intl.DateTimeFormat('en-GB',{timeZone:'Europe/London',year:'numeric',month:'2-digit',day:'2-digit'});
 const p=Object.fromEntries(f.formatToParts(new Date()).map(x=>[x.type,x.value]));
 return p.year+'-'+p.month+'-'+p.day;
}
function setup(){
 const actual=doc.getElementById('foxActualCosts');
 if(!actual||doc.getElementById('foxBatteryPayback'))return;
 const box=doc.createElement('section');box.id='foxBatteryPayback';box.className='fox-payback';
 box.innerHTML=[
 '<div class="fox-payback-title"><h3>Battery investment recovery</h3><strong class="fox-payback-target">Target £4,800</strong></div>',
 '<div class="fox-payback-headline"><div><small>Recorded total recovery</small><strong id="foxPaybackSaved">Awaiting readings</strong></div>',
 '<div><small>Remaining against recorded recovery</small><strong id="foxPaybackRemaining">£4,800.00</strong></div></div>',
 '<div class="fox-payback-track" role="progressbar" aria-label="Recorded combined investment recovery" aria-valuemin="0" aria-valuemax="4800" aria-valuenow="0" aria-valuetext="Awaiting readings"><div id="foxPaybackFill"></div></div>',
 '<p id="foxPaybackStatus" class="note" aria-live="polite">Awaiting matched historical readings.</p>',
 '<div class="fox-payback-forecast"><small>Expected break-even date</small><strong id="foxPaybackDate">Learning…</strong></div>',
 '<details class="foxDisclosure"><summary>Recovery breakdown &amp; calculation</summary>',
 '<div class="fox-payback-stats">',
 ' <div><small>Recorded recovery · latest recorded day</small><strong id="foxPaybackToday">—</strong></div>',
 ' <div><small>Recorded recovery · current month</small><strong id="foxPaybackMonth">—</strong></div>',
 ' <div><small>Battery household avoided cost · cumulative</small><strong id="foxPaybackHouse">—</strong></div>',
 ' <div><small>Export earnings · cumulative</small><strong id="foxPaybackExport">—</strong></div>',
 ' <div><small>Posted Charge Pack rewards · cumulative</small><strong id="foxPaybackRewards">—</strong></div>',
 ' <div><small>Posted redeemed Octopoints · cumulative</small><strong id="foxPaybackPoints">—</strong></div>',
 ' <div><small>Grid battery charging cost · cumulative</small><strong id="foxPaybackCharge">—</strong></div>',
 '</div>',
 '<p class="note">Combined return = battery household cost avoided + all priced actual export earnings + posted Charge Pack rewards + posted redeemed Octopoints − calculated grid battery charging costs. This is not the electricity bill or a verified battery-only return.</p>',
 '<p id="foxPaybackSeasonStatus" class="note">A future break-even forecast requires validated historical coverage and calculations.</p>',
 '<p class="note">Historical results are calculations from recorded readings, not predictions. Battery-flow allocation and supplier charging costs are calculated, not independently metered. Partial data may omit costs or benefits; missing intervals are not extrapolated. Priced export receipts are included independently. Household avoided cost uses the dated low rate only 23:30–05:30 or an active Ohme Smart charging half-hour, otherwise the dated peak rate (including Max Charge). Unconfirmed historical peak assumptions are marked. Direct solar household savings are separate. No physical EV exclusion or conversion efficiency has been verified; EV-billed or positively observed Ohme charging intervals receive no household credit. Standing charges are excluded. Posted Charge Pack and redeemed-points credits count once on their posting dates. Credits count when posted to the account, even before the next bill is issued; held and reversed credits are excluded. No future rewards are assumed. Actual bills remain separate.</p></details>'
 ].join('');
 const heading=actual.querySelector('h2');
 if(heading)heading.after(box);else actual.prepend(box);
 const get=id=>box.querySelector('#'+id);
 const progress=box.querySelector('.fox-payback-track');
 function render(){
  const all=(root.FoxCalendarPnl?.getRecoveryHistory?.()||[]).filter(r=>r.day<=ukDay());
  const rows=all.filter(r=>Number.isFinite(r.recoveryGbp)).sort((a,b)=>a.day.localeCompare(b.day));
  const sum=(list,...keys)=>list.reduce((n,r)=>n+keys.reduce((m,k)=>m+(r[k]??0),0),0);
  const total=sum(rows,'recoveryGbp'),month=rows.filter(r=>r.day.startsWith(ukDay().slice(0,7)));
  const latest=rows.at(-1), pct=Math.max(0,Math.min(100,total/target*100));
  get('foxPaybackToday').textContent=latest?money(latest.recoveryGbp)+' · '+latest.day+(latest.creditOnly?' · credits only':''):'Awaiting readings';
  get('foxPaybackMonth').textContent=month.length?money(sum(month,'recoveryGbp')):'Awaiting readings';
  get('foxPaybackSaved').textContent=rows.length?money(total):'Awaiting readings';
  get('foxPaybackHouse').textContent=rows.length?money(sum(rows,'batteryHouseGrossGbp')):'Awaiting readings';
  get('foxPaybackExport').textContent=rows.length?money(sum(rows,'exportGbp')):'Awaiting readings';
  get('foxPaybackRewards').textContent=rows.length?money(sum(rows,'chargePackRewardGbp')):'Awaiting readings';
  get('foxPaybackPoints').textContent=rows.length?money(sum(rows,'octopointsCreditGbp')):'Awaiting readings';
  get('foxPaybackCharge').textContent=rows.length?money(sum(rows,'gridChargeCostGbp')):'Awaiting readings';
  get('foxPaybackRemaining').textContent=rows.length?money(Math.max(0,target-total)):'Awaiting readings';
  get('foxPaybackFill').style.width=pct.toFixed(1)+'%';
  progress.setAttribute('aria-valuenow',String(Math.max(0,Math.min(target,total))));
  progress.setAttribute('aria-valuetext',rows.length?pct.toFixed(1)+'% recorded recovery':'Awaiting readings');
  get('foxPaybackDate').textContent='Learning…';
  const pending=sum(all,'pendingCreditGbp');
  get('foxPaybackStatus').textContent=(rows.length?
   rows.length+' recorded dates · '+rows.filter(r=>r.complete).length+' fully matched dates; missing intervals excluded. Historical calculations are subject to coverage and tariff/flow validation. ':
   'Awaiting recorded battery, priced meter exports or posted credits. ')+
   (pending>0?money(pending)+' awaiting issue (not counted in recovery). ':'')+'Forecast paused pending validation.';
 }
 doc.addEventListener('fox:investment-recovery-updated',render);
 render();
}
if(doc.readyState!=='complete')doc.addEventListener('DOMContentLoaded',setup);
else setup();
})(typeof window!=='undefined'?window:globalThis);
