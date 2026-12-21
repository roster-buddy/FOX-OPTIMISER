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
 pnlGbp:.3264,exportVs12pGbp:.8544,standingGbp:.49,chargePackCreditGbp:.81,
 supplierEstimate:{gbp:.24,intervals:48,homeGbp:.16,evGbp:.08},
 standingUsedGbp:.49,netEnergyWithKnownCreditsGbp:2.0004,
 netWithStandingAndCreditsGbp:1.5104,netCostContainsEstimate:true};
const lifetime={days:73,pnlGbpDays:1,pnlGbp:.3264,exportVs12pGbpDays:1,exportVs12pGbp:.8544,
 import:{gbp:1.104,kwh:4.8,measuredDays:1,pricedDays:1},
 export:{gbp:1.4304,kwh:4.8,measuredDays:1,pricedDays:1},
 standingGbp:.49,standingGbpDays:1,chargePackCreditGbp:.81,chargePackCreditGbpDays:1,
 supplierEstimate:{gbp:.24,days:1,homeGbp:.16,evGbp:.08,homeKwh:3.2,evKwh:1.6},
 netEnergyWithKnownCreditsGbp:2.0004,netEnergyWithKnownCreditsGbpDays:1,
 netWithStandingAndCreditsGbp:1.5104,netWithStandingAndCreditsGbpDays:1,
 creditsIncludedInNetWithStandingGbp:.81,creditsOutsideNetWithStandingGbp:0};
const empty={days:30,pnlGbpDays:0,pnlGbp:null,exportVs12pGbpDays:0,exportVs12pGbp:null,
 import:{gbp:null,kwh:null,measuredDays:0,pricedDays:0},export:{gbp:null,kwh:null,measuredDays:0,pricedDays:0},
 standingGbp:null,standingGbpDays:0,chargePackCreditGbp:null,chargePackCreditGbpDays:0};
const data={streams:{gridImport:[],gridExport:[]},tariffs:{import:[],export:[]},
 providerDays:[],syncStatus:{state:'success',mode:'recent',lastAttempt:1797360000,lastSuccess:1797360300,lastFailure:null},finance:{days:[day],lifetime,months:[{month:'2026-12',...lifetime},{month:'2026-11',...empty}],
 battery:{verifiedSavingsGbp:null,knownChargePackRewardsGbp:.81,reason:'Verified flows unavailable'},
 statements:[{startDay:'2026-12-16',endDay:'2026-12-17',importGbp:.24,exportGbp:1.43,standingGbp:.49,
 estimated:{importGbp:.24,exportGbp:1.43,standingGbp:.49},
 supplierIntervals:48,expectedIntervals:48,aggregateMatches:true}]},
 counterDiagnostics:{note:'Unverified counter changes',days:[{day:day.day,samples:10,changes:1,energy:null,evEstimatedKwh:null}]}};
const energy={charge:{kwh:7,days:1},discharge:{kwh:5,days:1},load:{kwh:8,days:1},pv:{kwh:0,days:1},generation:{kwh:6,days:1}};
const inverter={days:1,energy,pairedChargeDischargeDays:1,chargeMinusDischargeKwh:2,
 comparison:{import:{days:1,inverterKwh:4.8,meterKwh:4.7,differenceKwh:.1},export:{days:1,inverterKwh:1,meterKwh:1,differenceKwh:0}}};
data.foxcloud={latestRetrievedAt:1797360300,lifetime:inverter,months:[{month:'2026-12',...inverter}],
 days:[{day:day.day,energy:{charge:7,discharge:5,load:8,pv:0,import:4.8,export:1},meter:{import:4.7,export:1}}]};
const sampleSummary={days:1,power:{charge:{kwh:7,days:1},discharge:{kwh:5,days:1},pv:{kwh:0,days:1},meter2:{kwh:1,days:1}},
 nominalAdjustedGap:{value:1,days:1},overlapExport:{value:.5,days:1},overlapRevenue:{value:.06,days:1},overlapIntervals:1};
data.foxcloudSamples={nominalCapacityKwh:10,lifetime:sampleSummary,months:[{month:'2026-12',...sampleSummary}]};
const demoSummary={days:1,matchedDays:1,completeDays:0,expectedIntervals:48,matchedIntervals:46,assumedRateIntervals:2,
 netGbp:-.15,houseAvoidedGbp:.20,assumedHouseKwh:1,attributedExportGbp:.12,attributedExportKwh:1,
 gridChargeCostGbp:.35,gridChargeKwh:5,solarOpportunityGbp:.12,otherChargeKwh:1,
 exportUpliftGbp:0,netWithoutHouseGbp:-.35,evExcludedKwh:1};
data.batteryDemo={lifetime:demoSummary,months:[{month:'2026-12',...demoSummary}],
 days:[{day:day.day,...demoSummary}],assumptions:['Fixture conditional assumption'],forecastReason:'No forecast from this conditional partial-interval demonstration.'};
data.householdLearning={fromDay:'2026-11-09',throughDay:'2026-12-20',eligibleIntervals:46,expectedIntervals:48,eligibleDays:5,counts:{supplierOnly:40,ohmeCorroborated:6,evBilled:2},readySlots:{weekday:1,weekend:0},profiles:{weekday:[{time:'00:00',medianKwh:.321,samples:5,ohmeCorroborated:1}],weekend:[{time:'00:00',medianKwh:null,samples:1,ohmeCorroborated:0}]}};
data.householdLearning.learningWindows={'42':{eligibleDays:5,eligibleIntervals:46,availableNormalDays:42},'365':{eligibleDays:8,eligibleIntervals:100,availableNormalDays:76}};
data.householdLearning.confirmedAbsences=[{from:'2026-11-01',through:'2026-11-14'}];
data.householdLearning.possibleAbsences=[{fromDay:'2026-12-01',throughDay:'2026-12-04'}];
data.householdLearning.ohmeUnconfirmed={noSnapshots:40};
data.householdLearning.validation={trainFrom:'2026-11-09',trainThrough:'2026-12-13',testFrom:'2026-12-14',testThrough:'2026-12-20',comparedIntervals:25,expectedIntervals:336,eligibleIntervals:30,completeDays:0,maeKwh:.123,baselineMaeKwh:.234,biasKwh:-.01,actualKwh:5,profileKwh:4.75,absoluteErrorPercent:61.5,ohmeCorroborated:0,days:[{day:'2026-12-14',comparedIntervals:25,expectedIntervals:48,actualKwh:5,profileKwh:4.75,maeKwh:.123}]};
let rootCreated=false;
const main=node('main');
const document={body:node(),querySelector:s=>s==='main'?main:null,readyState:'complete',querySelectorAll:()=>[],getElementById:()=>null,
 createElement:tag=>tag==='section'&&!rootCreated?(rootCreated=true,panel):node(tag),addEventListener(){},dispatchEvent(){}};
const window={};
const requests=[];
const ctx={document,window,Intl,Date,Set,CustomEvent:function(){},setInterval(){},setTimeout(){},
 fetch:async(path)=>{requests.push(path);return {ok:true,json:async()=>path==='/api/live'?{connected:false,readings:{}}:data};}};
const all=e=>[e.textContent,...e.children.flatMap(all)].join(' ');
(async()=>{
 vm.runInNewContext(fs.readFileSync('monitor-ui.js','utf8'),ctx);
 await new Promise(resolve=>setImmediate(resolve));
 assert(main.children.includes(panel));assert.equal(panel.id,'foxLocalMonitorDetails');assert.equal(window.FoxDailyDashboardData.finance,data.finance);
 const learning=main.children.find(e=>e.id==='foxHouseholdLearning');
 assert(learning);assert.match(all(learning),/46 \/ 48/);
 assert.match(all(learning),/0\.321/);assert.match(all(learning),/Learning…/);
 assert.match(all(learning),/physical EV use not independently ruled out/);
 assert.match(all(learning),/Octopus EV-billed energy: 2/);
 assert.match(all(learning),/Historical accuracy check/);
 assert.match(all(learning),/365 days · Full-year history/);
 assert.match(all(learning),/2026-11-01 to 2026-11-14 inclusive/);
 assert.match(all(learning),/possible absence; not excluded until confirmed/);
 assert.match(all(learning),/25 \/ 336/);
 assert.match(all(learning),/0\.123 kWh/);
 assert.match(all(learning),/lower than the flat benchmark/);
 assert.match(all(learning),/Partial-day sums are not full-day/);
 assert.match(all(learning),/No saved Ohme snapshots: 40/);
 const finance=slots['[data-finance]'];
 assert.match(all(finance),/£0\.33/);
 assert.match(all(finance),/48\/48 priced/);
 assert.match(all(finance),/Strict verified battery-only return .*Unavailable/);
 assert.match(all(finance),/all export, not battery profit/);
 assert.match(all(finance),/Net after standing & posted credits/);
 assert.match(all(finance),/£1\.51/);
 assert.match(all(finance),/Home billing category/);
 assert.match(all(finance),/Octopus refresh: Completed/);
 assert.match(all(finance),/Inverter daily energy reports/);
 assert.match(all(finance),/Charge minus discharge: 2.00 kWh/);
 assert.match(all(finance),/not a battery loss measurement/);
 assert.match(all(finance),/Gross discharge \/ charge ratio/);
 assert.match(all(finance),/SoC-adjusted reported energy gap: 1.00 kWh/);
 assert.match(all(finance),/not proof of battery origin or incremental battery income/);
 assert.match(all(finance),/Posted credits outside that matched subtotal: £0.00/);
 assert.match(all(finance),/EV billing category/);
 assert.match(all(finance),/Historical battery benefit · estimate only/);
 assert.match(all(finance),/46\/48 matched half-hours/);
 assert.match(all(finance),/−£0\.15/);
 assert.match(all(finance),/Physical EV exclusion is not verified/);
 assert.match(all(finance),/Daily estimated battery benefit/);
 assert.match(all(finance),/Aggregate amounts match within rounding tolerance/);
 assert.match(all(slots['[data-counters]']),/Unverified counter changes/);
 const selection=finance.children.find(e=>e.tagName==='select');
 selection.value='2026-11';selection.events.change();
 assert.match(all(finance),/0\/30 complete priced days/);
 assert(!all(finance).includes('£0.33'));
 assert.match(all(finance),/No matching power, meter and price intervals/);
 assert(!all(finance).includes('−£0.15'));
 assert.deepEqual(requests,['/api/live','/api/accounting']);
 console.log('LOCAL FINANCE UI PASS: monthly selection, daily table, coverage, missing data, separate estimate and read-only endpoints');
})().catch(e=>{console.error(e);process.exitCode=1;});
