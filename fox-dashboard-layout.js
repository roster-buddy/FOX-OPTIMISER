/* Presentation only: keep panels and event handlers in place. */
(function(){
'use strict';
const finite=n=>Number.isFinite(n)?n:null;
const cash=n=>n===null?'Awaiting readings':(n<0?'−£':'£')+Math.abs(n).toFixed(2);
function dailySummary(finance){
 const days=(Array.isArray(finance?.days)?finance.days:[]).filter(d=>typeof d.day==='string'&&/^\d{4}-\d{2}-\d{2}$/.test(d.day)).sort((a,b)=>a.day.localeCompare(b.day));
 const latest=days.at(-1);
 const d=days.filter(r=>r.import?.intervals>0||r.export?.intervals>0||r.supplierEstimate?.intervals>0).at(-1);
 return {day:d?.day??null,latest:latest?.day??null,home:finite(d?.supplierEstimate?.homeGbp),ev:finite(d?.supplierEstimate?.evGbp),exported:finite(d?.export?.gbp),
 net:Number.isFinite(d?.netWithStandingAndCreditsGbp)?-d.netWithStandingAndCreditsGbp:null,estimated:!!d?.netCostContainsEstimate,
 expected:d?.expected??0,imports:d?.import?.intervals??0,exports:d?.export?.intervals??0};
}
if(typeof module!=='undefined'&&module.exports){module.exports={dailySummary};return;}
function setup(){
 const main=document.querySelector('main');if(!main||document.getElementById('foxDashboardNav'))return;
 const nav=document.createElement('nav');nav.id='foxDashboardNav';nav.setAttribute('aria-label','Dashboard sections');
 const intro=document.createElement('div');intro.id='foxDashboardIntro';
 const groups={actual:['Daily costs','Your electricity finances','Actual grid import, export, battery savings and your monthly calendar. Figures stay unavailable until measured readings are connected.'],planning:['Planning','Your battery plan','Explore public Agile prices and clearly labelled forecast scenarios. These are not live battery instructions.'],settings:['Settings','Your home setup','Manage planning assumptions, solar location and charging scenarios.'],tools:['Advanced','Research and testing','Detailed electricity reports, HomeClaw diagnostics and optional simulations.']};
 let active='actual';const buttons={};
 for(const [key,[label]] of Object.entries(groups)){
  const button=document.createElement('button');button.type='button';button.textContent=label;button.className='secondary';
  button.addEventListener('click',()=>select(key));nav.append(button);buttons[key]=button;
 }
 main.prepend(intro);main.prepend(nav);
 function category(panel){
  if(['foxDailyCosts','v4Calendar','foxBatteryPayback'].includes(panel.id))return 'actual';
  if(panel.matches('.hero,.metrics')||panel.querySelector('#priceChart,#schedule')||['foxHouseholdLearning','foxSolarAwareV08Panel','foxDayTimeline','foxStressPanel'].includes(panel.id))return 'planning';
  if(panel.querySelector('#settings,#sampleBtn')||['solarV3Panel','foxChargingV06','foxChargeScenarioPanel','foxSessionsV3','exportPowerExplanation','foxSetupGuide'].includes(panel.id))return 'settings';
  return 'tools';
 }
 function refresh(){
  for(const panel of main.children){if(panel===nav||panel===intro)continue;panel.dataset.dashboardGroup=category(panel);panel.hidden=panel.dataset.dashboardGroup!==active;}
 }
 function select(key){
  active=key;
  for(const [name,button] of Object.entries(buttons)){button.setAttribute('aria-pressed',String(name===key));}
  intro.replaceChildren();intro.hidden=key==='actual';if(key==='actual'){refresh();return;}const heading=document.createElement('h2');heading.textContent=groups[key][1];
  const copy=document.createElement('p');copy.textContent=groups[key][2];intro.append(heading,copy);
  const summary=document.createElement('div');summary.id='foxDashboardSummary';summary.className='fox-summary';
  const entries=key==='planning'?
   [['Battery reserve','20% at 19:00','Scenario target, not live SOC'],
    ['Net grid export','3.5 kW maximum','Instantaneous DNO limit'],
    ['Cheap import','23:30–05:30','Account eligibility must be confirmed']]:
   key==='settings'?
   [['Fox ESS EVO10','Not connected','No inverter commands'],
    ['Octopus / Ohme','Not connected','Current Charge Pack untouched'],
    ['Home Assistant','Not connected','Hardware and access required']]:
   [['Simulation only','No live dispatch','Test results are not real earnings'],
    ['Data integrity','Missing stays missing','No unverified actuals'],
    ['Safety','Installer validation needed','No physical fail-safe in browser']];
  for(const [name,value,note] of entries){
   const tile=document.createElement('div');tile.className='fox-summary-tile';
   const label=document.createElement('small');label.textContent=name;
   const strong=document.createElement('strong');strong.textContent=value;
   const detail=document.createElement('span');detail.textContent=note;
   tile.append(label,strong,detail);summary.append(tile);
  }
  intro.append(summary);
  if(key==='planning'){
   const action=document.createElement('button');action.type='button';
   action.className='secondary fox-dashboard-shortcut';
   action.textContent='View daily finances';
   action.addEventListener('click',()=>select('actual'));
   intro.append(action);
  }
  refresh();
 }
 const actual=document.getElementById('foxActualCosts');
 if(actual){
  actual.querySelector('h2').textContent='Daily electricity report';
  // Connection instructions are available on demand, not repeated above every total.
  const heading=Array.from(actual.querySelectorAll('h3')).find(x=>x.textContent==='Connections');
  if(heading){
   const details=document.createElement('details');details.className='foxDisclosure';
   const summary=document.createElement('summary');summary.textContent='Connections & tariff details · waiting for setup';details.append(summary);
   const nodes=[];let item=heading.nextElementSibling;
   // Stop before the always-visible financial cards or technical disclosures.
   while(item&&!['DIV','SECTION','DETAILS'].includes(item.tagName)){nodes.push(item);item=item.nextElementSibling;}
   heading.before(details);heading.remove();for(const node of nodes)details.append(node);
  }
 }
 const daily=document.createElement('section');daily.id='foxDailyCosts';daily.className='panel';
 const h=document.createElement('h2');h.textContent='Daily electricity costs';
 const date=document.createElement('p');date.className='note';date.setAttribute('aria-live','polite');
 const grid=document.createElement('div');grid.className='fox-daily-cost-grid';
 const fields={};
 for(const [key,label,note] of [
  ['home','Home & battery import','Excludes EV · supplier estimate'],
  ['ev','EV import','Supplier estimate'],
  ['exported','Metered export earnings','Octopus export'],
  ['net','Net electricity cost','Includes standing charge & posted credits']
 ]){
  const item=document.createElement('div');item.className='fox-daily-cost-tile';
  const labelNode=document.createElement('small');labelNode.textContent=label;
  const strong=document.createElement('strong');strong.textContent='Awaiting readings';
  const caption=document.createElement('span');caption.textContent=note;
  item.append(labelNode,strong,caption);grid.append(item);fields[key]={strong,caption};
 }
 const status=document.createElement('p');status.className='note';
 daily.append(h,date,grid,status);
 function renderDaily(){
  const source=window.FoxDailyDashboardData;
  const data=dailySummary(source?.finance);
  const pretty=day=>new Intl.DateTimeFormat('en-GB',{day:'numeric',month:'long',year:'numeric',timeZone:'UTC'}).format(new Date(day+'T12:00:00Z'));
  date.textContent=data.day?'Most recent day with readings · '+pretty(data.day):'Awaiting dated meter readings';
  for(const key of Object.keys(fields))fields[key].strong.textContent=cash(data[key]);
  fields.net.caption.textContent=(data.estimated?'Supplier estimate · ':'')+'Includes standing charge & posted credits; negative means credit';
  grid.hidden=Object.keys(fields).every(key=>data[key]===null);
  const messages=[];
  if(source?.issue)messages.push(source.issue+'. Retrying automatically.');
  else if(grid.hidden)messages.push('Waiting for Octopus costs.');
  if(source?.stale)messages.push('Refresh failed; displayed readings may be stale.');
  if(data.day&&data.latest!==data.day)messages.push('Latest completed date '+pretty(data.latest)+' awaiting readings.');
  if(data.day)messages.push('Meter coverage: import '+data.imports+'/'+data.expected+' · export '+data.exports+'/'+data.expected+' half-hours.');
  
  status.textContent=messages.join(' ');
 }
 // Move the live nodes, not copies: preserve their IDs, listeners and data.
 main.insertBefore(daily,intro.nextElementSibling);
 const calendar=document.getElementById('v4Calendar');
 if(calendar)daily.after(calendar);
 const payback=document.getElementById('foxBatteryPayback');
 if(payback){payback.classList.add('panel');(calendar||daily).after(payback);}
 const learning=document.getElementById('foxHouseholdLearning');
 if(learning)(payback||calendar||daily).after(learning);
 const monitor=document.getElementById('foxLocalMonitorDetails');
 if(monitor)(payback||calendar||daily).after(monitor);
 if(actual)(monitor||payback||calendar||daily).after(actual);
 document.addEventListener('fox:daily-costs-updated',renderDaily);
 renderDaily();
 const brand=document.querySelector('.brand p');if(brand)brand.textContent='Energy costs & planning';
 select(active);
 // Only direct panel additions need regrouping; table updates do not trigger this observer.
 new MutationObserver(refresh).observe(main,{childList:true});
}
if(document.readyState==='loading')document.addEventListener('DOMContentLoaded',setup);else if(document.readyState==='interactive')document.addEventListener('DOMContentLoaded',setup);else setup();
})();
