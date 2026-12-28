/* Local monitor only: never loaded by the public GitHub Pages entry point. */
(function () {
  'use strict';
  var panel = document.createElement('section');
  panel.id='foxLocalMonitorDetails';panel.className='panel';
  panel.innerHTML = '<h2>HomeClaw measured readings</h2><p data-status>Connecting…</p><div data-readings></div><p>Monitoring only · Octopus retains battery control. Cloud readings can lag. Battery settings cannot be changed here.</p><h3>Recorded Octopus costs and earnings</h3><p data-history-status>Loading dated meter records…</p><div data-history></div><div data-finance></div><details><summary>Fox and Ohme counter diagnostics</summary><div data-counters></div></details>';
  var main=document.querySelector('main');
  if(main){panel.hidden=true;main.append(panel);}
  else document.body.append(panel);
  var learningPanel=document.createElement('section');
  learningPanel.id='foxHouseholdLearning';learningPanel.className='panel';learningPanel.hidden=true;
  if(main)main.append(learningPanel);else document.body.append(learningPanel);
  var learningDetailsOpen=false,replayDetailsOpen=false,omissionsOpen=false,ohmeDetailsOpen=false;
  function renderLearning(report,stale=false){
    const add=(parent,tag,text)=>{const el=document.createElement(tag);el.textContent=text;parent.append(el);return el;};
    learningPanel.replaceChildren();
    add(learningPanel,'h2','Household consumption learning');
    if(!report){
      add(learningPanel,'p','Awaiting reconciled Fox and Octopus history. No household forecast available.');
      return;
    }
    if(report.error){add(learningPanel,'p',report.error);return;}
    add(learningPanel,'p',report.fromDay+' to '+report.throughDay+' · UK calendar days · historical half-hour samples, not a prediction.');
    if(stale)add(learningPanel,'p','History refresh failed; displayed learning data may be stale.');
    const counts=report.counts||{};
    const tiles=document.createElement('div');tiles.className='fox-daily-cost-grid';learningPanel.append(tiles);
    for(const [label,value,note] of [
      ['Usable half-hours',report.eligibleIntervals+' / '+report.expectedIntervals,report.eligibleDays+' days with usable records'],
      ['Ohme corroborated',counts.ohmeCorroborated||0,'Fresh unplugged and near-zero power observations throughout the slot'],
      ['No Ohme confirmation',counts.supplierOnly||0,'No EV-billed import; physical EV use not independently ruled out'],
      ['Profile coverage',(report.readySlots?.weekday||0)+'/48 weekday · '+(report.readySlots?.weekend||0)+'/48 weekend','Minimum 5 weekday / 3 weekend samples per clock slot']
    ]){
      const tile=document.createElement('div');tile.className='fox-daily-cost-tile';tiles.append(tile);
      add(tile,'small',label);add(tile,'strong',String(value));add(tile,'span',note);
    }
    add(learningPanel,'p','Load is integrated from Fox power readings, checked against battery energy, third-party solar and Octopus meter totals. Known EV-charging intervals are excluded. Supplier-only samples remain provisional; they are not a verified EV-free household measurement.');
    if(report.learningWindows){
      add(learningPanel,'h3','Learning history');
      add(learningPanel,'p','The normal profile uses up to 42 non-holiday dates; up to 365 days are examined. Confirmed holidays are skipped, not deleted. Missing measurements are never filled.');
      const historyTiles=document.createElement('div');historyTiles.className='fox-daily-cost-grid';learningPanel.append(historyTiles);
      for(const [days,label] of [[7,'Recent pattern'],[42,'Normal pattern'],[90,'Longer history'],[365,'Full-year history']]){
        const w=report.learningWindows[String(days)];
        if(!w)continue;
        const tile=document.createElement('div');tile.className='fox-daily-cost-tile';historyTiles.append(tile);
        add(tile,'small',days+' days · '+label);
        add(tile,'strong',w.eligibleDays+' / '+days+' dates');
        add(tile,'span',w.eligibleIntervals+' usable half-hours · '+w.availableNormalDays+' non-holiday calendar dates available');
        if(w.validation&&Number.isFinite(w.validation.maeKwh))
          add(tile,'span','Held-out error: '+w.validation.maeKwh.toFixed(3)+' kWh/slot · '+w.validation.comparedIntervals+' compared');
      }
      add(learningPanel,'h3','Holiday exclusions');
      if(report.confirmedAbsences?.length){
        for(const range of report.confirmedAbsences)add(learningPanel,'p',range.from+' to '+range.through+' inclusive · confirmed, excluded from household learning only');
      }else add(learningPanel,'p','No confirmed holidays recorded.');
      for(const range of report.possibleAbsences||[])
        add(learningPanel,'p',range.fromDay+' to '+range.throughDay+' · sustained low consumption, possible absence; not excluded until confirmed.');
      add(learningPanel,'p','Battery charging, export and financial records are unaffected. The annual profile is historical only; a seasonal forecast is not yet available.');
    }
    const replay=report.validation;
    if(replay){
      add(learningPanel,'h3','Historical accuracy check');
      add(learningPanel,'p','Training: '+(replay.trainThrough?replay.trainFrom+' to '+replay.trainThrough:'insufficient earlier history')+' · test: '+replay.testFrom+' to '+replay.testThrough+'. The test days were not used to train this profile.');
      const fmt=(v,unit=' kWh')=>Number.isFinite(v)?v.toFixed(3)+unit:'Awaiting data';
      const checkTiles=document.createElement('div');checkTiles.className='fox-daily-cost-grid';learningPanel.append(checkTiles);
      for(const [label,value,note] of [
        ['Test coverage',replay.comparedIntervals+' / '+replay.expectedIntervals,replay.eligibleIntervals+' eligible · '+replay.completeDays+' complete days'],
        ['Average half-hour error',fmt(replay.maeKwh),'Absolute error against recorded candidate load'],
        ['Flat-profile error',fmt(replay.baselineMaeKwh),'Benchmark: one median per weekday/weekend category'],
        ['Average bias',fmt(replay.biasKwh),'Positive = profile overestimates; negative = underestimates']
      ]){
        const tile=document.createElement('div');tile.className='fox-daily-cost-tile';checkTiles.append(tile);
        add(tile,'small',label);add(tile,'strong',String(value));add(tile,'span',note);
      }
      if(replay.comparedIntervals>0){
        add(learningPanel,'p','Compared energy: recorded '+fmt(replay.actualKwh)+' · profile '+fmt(replay.profileKwh)+' · absolute error '+(Number.isFinite(replay.absoluteErrorPercent)?replay.absoluteErrorPercent.toFixed(1)+'% of compared energy':'unavailable')+'. '+replay.ohmeCorroborated+' test intervals corroborated by Ohme. Unmatched half-hours are excluded from both totals.');
        if(Number.isFinite(replay.maeKwh)&&Number.isFinite(replay.baselineMaeKwh)){
          const result=replay.maeKwh<replay.baselineMaeKwh?'lower':replay.maeKwh>replay.baselineMaeKwh?'higher':'equal';
          add(learningPanel,'p','Time-of-day profile error was '+result+' than the flat benchmark on the matched test readings. This is a historical comparison, not proof of future accuracy or physical EV exclusion.');
        }
      }
      const breakdown=document.createElement('details');breakdown.open=replayDetailsOpen;learningPanel.append(breakdown);breakdown.addEventListener('toggle',()=>{replayDetailsOpen=breakdown.open;});add(breakdown,'summary','Accuracy by test day');
      const wrap=document.createElement('div');wrap.style.overflowX='auto';breakdown.append(wrap);
      const table=document.createElement('table');table.style.cssText='width:100%;min-width:540px;border-collapse:collapse';wrap.append(table);
      const heading=table.createTHead().insertRow();
      for(const label of ['Date','Compared','Recorded kWh','Profile kWh','Mean error kWh']){
        const th=add(heading,'th',label);th.style.cssText='text-align:left;padding:6px';
      }
      const body=table.createTBody();
      for(const d of replay.days||[]){
        const row=body.insertRow();
        for(const value of [d.day,d.comparedIntervals+'/'+d.expectedIntervals,fmt(d.actualKwh,''),fmt(d.profileKwh,''),fmt(d.maeKwh,'')]){
          const cell=row.insertCell();cell.textContent=String(value);cell.style.padding='6px';
        }
      }
      add(breakdown,'p','Only matching half-hours are compared. Partial-day sums are not full-day household consumption.');
    }
    const details=document.createElement('details');details.open=learningDetailsOpen;learningPanel.append(details);
    details.addEventListener('toggle',()=>{learningDetailsOpen=details.open;});
    add(details,'summary','Historical profile by time of day');
    const wrap=document.createElement('div');wrap.style.overflowX='auto';details.append(wrap);
    const table=document.createElement('table');table.style.cssText='width:100%;min-width:480px;border-collapse:collapse';wrap.append(table);
    const header=table.createTHead().insertRow();
    for(const label of ['UK time','Weekday median (kWh)','Samples / Ohme','Weekend median (kWh)','Samples / Ohme']){
      const th=add(header,'th',label);th.style.cssText='text-align:left;padding:6px';
    }
    const body=table.createTBody();
    const format=x=>Number.isFinite(x)?x.toFixed(3):'Learning…';
    for(let i=0;i<48;i++){
      const w=report.profiles?.weekday?.[i],e=report.profiles?.weekend?.[i];
      if(!w||!e)continue;
      const row=body.insertRow();
      for(const value of [w.time,format(w.medianKwh),w.samples+' / '+w.ohmeCorroborated,format(e.medianKwh),e.samples+' / '+e.ohmeCorroborated]){
        const cell=row.insertCell();cell.textContent=String(value);cell.style.padding='6px';
      }
    }
    const omissions=document.createElement('details');omissions.open=omissionsOpen;learningPanel.append(omissions);omissions.addEventListener('toggle',()=>{omissionsOpen=omissions.open;});
    add(omissions,'summary','Why readings were excluded');
    for(const [key,label] of Object.entries({evObserved:'Ohme charging detected',evBilled:'Octopus EV-billed energy',missingMeterOrSupplier:'Missing meter or supplier records',unreconciledSupplier:'Supplier categories do not match meter',missingFox:'Missing Fox load or battery samples',unknownSolar:'Missing or inconsistent external solar',unbalancedEnergy:'Energy balance outside tolerance',clockChange:'Clock-change day (duplicate or missing local times)',confirmedHoliday:'Confirmed holiday half-hours (household learning only)'})){
      add(omissions,'p',label+': '+(counts[key]||0));
    }
    if(report.ohmeUnconfirmed){
      const ohme=document.createElement('details');ohme.open=ohmeDetailsOpen;learningPanel.append(ohme);ohme.addEventListener('toggle',()=>{ohmeDetailsOpen=ohme.open;});
      add(ohme,'summary','Why Ohme could not corroborate readings');
      for(const [key,label] of Object.entries({noSnapshots:'No saved Ohme snapshots',missingOhmeState:'Missing/unavailable Ohme state or power',staleOhmeState:'Ohme state or power not fresh',notUnplugged:'Not consistently unplugged at near-zero power',snapshotGap:'Unplugged observations too far apart'})){
        add(ohme,'p',label+': '+(report.ohmeUnconfirmed[key]||0));
      }
      add(ohme,'p','These are reasons for unconfirmed EV absence among usable readings, not additional exclusions or proof of EV charging.');
    }
    add(learningPanel,'p','No daily demand forecast, SOC forecast or battery instructions are generated from this profile yet.');
  }
  var lastLearning=null;
  renderLearning(null);
  var labels = {solar:'Solar power',load:'Site load (EV scope not yet verified)',soc:'Battery charge',charge:'Battery charging',discharge:'Battery discharging',import:'Grid import',export:'Grid export',import_rate:'Current import rate',export_rate:'Current export rate',ev_power:'Ohme EV charging power',ev_energy_estimated:'Ohme estimated EV energy (cumulative since helper setup, not today’s total)'};
  labels.battery_residual_energy = 'Reported battery residual energy (not validated for loss accounting)';
  labels.battery_throughput = 'Inverter battery throughput counter';
  labels.ev_charge_slots = 'Ohme reported charge slots (times only; dates not supplied)';
  labels.ev_status='Ohme connection / charging status';
  labels.ev_charge_mode='Ohme charge mode';
  var ohmeAvailable = false;
  window.FoxLocalEvState={data:null};
  var previousGuard=null;
  function renderSmartAdvice(advice){
    const anchor=document.getElementById('priceStatus');
    if(!anchor||!advice)return;
    let panel=document.getElementById('foxLiveSmartCharge');
    if(!panel){
      panel=document.createElement('div');
      panel.id='foxLiveSmartCharge';
      panel.className='status';
      panel.style.display='block';
      panel.style.marginTop='12px';
      anchor.after(panel);
    }
    const lines=[advice.title,advice.detail,advice.recommendation,
      advice.schedule?'Ohme reported schedule (UK clock times, dates unverified): '+advice.schedule:
        'Ohme schedule unavailable or stale.',
      'Future smart slots are conditional only; revised Ohme schedules replace the previous plan. No tariff or battery commands are inferred from a schedule alone.',
      advice.allowance].filter(Boolean);
    const signature=lines.join('\n');
    if(panel.dataset.signature===signature)return;
    panel.dataset.signature=signature;
    panel.replaceChildren(...lines.map((line,i)=>{
      const el=document.createElement(i===0?'strong':'p');
      el.textContent=line;
      return el;
    }));
  }
  function updateEvGuard(data){
    window.FoxLocalEvState.data=data;
    const guard=window.FoxChargeAdapter?.liveAdvice?.(data);
    renderSmartAdvice(guard);
    if(!guard)return;
    const key=JSON.stringify([guard.hold,guard.baseHold,guard.mode,guard.activeSmart,guard.windowHold,guard.window?.start,guard.window?.candidate,guard.schedule]);
    if(key!==previousGuard){
      previousGuard=key;
      window.foxReplanChargingV430?.();
    }
  }
  async function refresh() {
    try {
      var response = await fetch('/api/live', {cache:'no-store',credentials:'same-origin'});
      if (!response.ok) throw new Error('Connection failed');
      var data = await response.json();
      updateEvGuard(data);
      window.foxOctopusSessions?.setProviderSessions?.(data.octopusSessions,
        data.connected && Date.now()/1000-data.fetched_at<180);
      ohmeAvailable = data.connected && typeof data.readings?.ev_power?.value === 'number';
      connectionSummary();
      var age = data.fetched_at ? Math.floor(Date.now()/1000-data.fetched_at) : null;
      panel.querySelector('[data-status]').textContent = data.connected && age !== null && age < 180 ? 'Home Assistant connected · last read '+age+' seconds ago' : 'Connection unavailable or stale · '+(data.error || 'waiting for a new reading');
      var box = panel.querySelector('[data-readings]');
      box.replaceChildren();
      Object.keys(labels).forEach(function (key) {
        var r = (data.readings || {})[key] || {};
        var row = document.createElement('p');
        var stamp = r.last_reported || r.last_updated;
        var stale = !stamp || Date.now()-Date.parse(stamp) > 20*60*1000;
        var value = ['ev_charge_slots','ev_status','ev_charge_mode'].includes(key) && typeof r.value === 'string' ? r.value : typeof r.value === 'number' ? r.value+' '+(r.unit || '') : 'Unavailable';
        row.textContent = labels[key]+': '+value+(stale ? ' (sensor timestamp stale/unknown)' : '')+(stamp ? ' · reported '+new Date(stamp).toLocaleTimeString() : '');
        box.append(row);
      });
    } catch (_error) {
      updateEvGuard(null);
      window.foxOctopusSessions?.setProviderSessions?.(null,false);
      panel.querySelector('[data-status]').textContent = 'Local connector unavailable. Previously shown readings may be stale.';
    }
  }
  refresh();
  setInterval(refresh, 30000);
  var money = function(n) { return (n<0?'−£':'£')+Math.abs(n).toFixed(2); };
  var date = new Intl.DateTimeFormat('en-CA',{timeZone:'Europe/London',year:'numeric',month:'2-digit',day:'2-digit'});
  var historyCounts = null;
  function connectionSummary() {
    if (!historyCounts) return;
    document.querySelectorAll('#foxDashboardSummary .fox-summary-tile').forEach(function(tile){
      var name=tile.querySelector('small'),value=tile.querySelector('strong'),note=tile.querySelector('span');
      if(!name||!value||!note) return;
      if(name.textContent==='Recorded readings') {value.textContent=historyCounts.complete+' complete accounting days';note.textContent=historyCounts.periods+' Octopus reporting periods saved';}
      if(name.textContent==='Home Assistant') {value.textContent='Local monitor configured';note.textContent='Connection status in Advanced';}
      if(name.textContent==='Fox ESS EVO10') {value.textContent='Live snapshots';note.textContent='Battery savings history still unverified';}
      if(name.textContent==='Octopus / Ohme') {value.textContent='Octopus meter history';note.textContent=ohmeAvailable?'Ohme power connected; EV energy estimated':'Ohme readings unavailable';}
    });
  }
  document.addEventListener('click',function(event){if(event.target.closest('#foxDashboardNav, .fox-dashboard-shortcut'))setTimeout(connectionSummary,0);});
  function dayKey(t) {
    var p = Object.fromEntries(date.formatToParts(new Date(t)).map(function(x){return [x.type,x.value];}));
    return p.year+'-'+p.month+'-'+p.day;
  }
  function renderFinance(data) {
    const host=panel.querySelector('[data-finance]');host.replaceChildren();
    const finance=data.finance;
    if(!finance?.lifetime) return;
    const fmt=n=>Number.isFinite(n)?money(n):'Unavailable';
    const kwh=n=>Number.isFinite(n)?n.toFixed(2)+' kWh':'Unavailable';
    function paragraph(parent,text,tag='p'){
      const el=document.createElement(tag);el.textContent=text;parent.append(el);return el;
    }
    paragraph(host,'Financial accounting · recorded meter history','h3');
    paragraph(host,'Accounting dates end at 23:30 London time. Every total below is a subtotal of complete days; missing energy or price intervals are never counted as zero.');
    const sync=data.syncStatus;
    if(sync){
      const when=t=>Number.isFinite(t)?new Intl.DateTimeFormat('en-GB',{dateStyle:'medium',timeStyle:'short',timeZone:'Europe/London'}).format(new Date(t*1000)):'Not yet recorded';
      const state=sync.state==='success'?'Completed':sync.state==='failure'?'Failed — previous data retained':sync.state==='running'?(Date.now()/1000-sync.lastAttempt>1200?'Interrupted or overdue':'In progress'):'Unknown';
      paragraph(host,'Octopus refresh: '+state+' · Last success: '+when(sync.lastSuccess)+' · Last attempt: '+when(sync.lastAttempt));
    }else paragraph(host,'Octopus refresh: no recorded sync status yet.');
    const recent=(data.investmentRecovery?.days||[]).slice(-21).filter(d=>Number.isFinite(d.foxIntervals));
    if(recent.length){
      const incomplete=recent.filter(d=>['foxIntervals','meterImportIntervals','meterExportIntervals','supplierIntervals','exportIntervals','matchedIntervals'].some(k=>d[k]<d.expectedIntervals));
      paragraph(host,incomplete.length?'Data coverage: '+incomplete.length+' of '+recent.length+' recent completed accounting dates have gaps (automatic retries).':'Data coverage: all '+recent.length+' recent completed accounting dates have matched readings. Tariff certainty is separate.');
      if(incomplete.length){
        const gaps=document.createElement('details');
        paragraph(gaps,'Missing half-hours by source · last 21 days','summary');
        for(const d of incomplete.slice().reverse()){
          const missing=k=>d.expectedIntervals-d[k];
          paragraph(gaps,d.day+' · Fox '+missing('foxIntervals')+' · Octopus import '+missing('meterImportIntervals')+' · export '+missing('meterExportIntervals')+' · supplier estimates '+missing('supplierIntervals')+' · priced export '+missing('exportIntervals')+' · unmatched total '+missing('matchedIntervals'));
        }
        paragraph(gaps,'Missing intervals are not zero. The scheduled sync retries recent Fox sample gaps and supplier history; cloud delays or unavailable history may persist.');
        host.append(gaps);
      }
    }
    const selection=document.createElement('select');selection.setAttribute('aria-label','Financial accounting month');
    const previous=host.dataset.selectedMonth||finance.months[0]?.month||'all';
    for(const [value,label] of [['all','Since installation · 5 October 2026'],...finance.months.map(m=>[m.month,m.month])]){
      const option=document.createElement('option');option.value=value;option.textContent=label;selection.append(option);
    }
    selection.value=previous;host.append(selection);
    const output=document.createElement('div');host.append(output);
    const daily=document.createElement('details');daily.open=host.dataset.dailyOpen==='true';
    daily.addEventListener('toggle',()=>{host.dataset.dailyOpen=String(daily.open);});
    paragraph(daily,'Daily coverage and financial ledger','summary');
    const tableWrap=document.createElement('div');tableWrap.style.overflowX='auto';daily.append(tableWrap);host.append(daily);
    function render(){
      host.dataset.selectedMonth=selection.value;
      const info=selection.value==='all'?finance.lifetime:finance.months.find(x=>x.month===selection.value);
      if(!info)return;
      output.replaceChildren();tableWrap.replaceChildren();
      const tiles=document.createElement('div');tiles.style.cssText='display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:10px;margin:12px 0';output.append(tiles);
      const estimate=info.supplierEstimate;
      const primary=[
        ['Net energy incl. posted account credits',fmt(info.netEnergyWithKnownCreditsGbp),(info.netEnergyWithKnownCreditsGbpDays??0)+'/'+info.days+' matched days · estimate where applicable'],
        ['Net after standing & posted credits',fmt(info.netWithStandingAndCreditsGbp),(info.netWithStandingAndCreditsGbpDays??0)+'/'+info.days+' matched days · positive = benefit'],
      ];
      if(estimate)primary.push(
        ['Supplier-estimated import',fmt(estimate.gbp),estimate.days+'/'+info.days+' complete days'],
        ['Home billing category',fmt(estimate.homeGbp),kwh(estimate.homeKwh)+' · supplier estimate'],
        ['EV billing category',fmt(estimate.evGbp),kwh(estimate.evKwh)+' · supplier estimate']);
      for(const [title,value,coverage] of [...primary,
        ['Grid energy P&L',fmt(info.pnlGbp),info.pnlGbpDays+'/'+info.days+' complete priced days'],
        ['Recorded-rate import cost',fmt(info.import.gbp),info.import.pricedDays+'/'+info.days+' priced days'],
        ['Export earnings',fmt(info.export.gbp),info.export.pricedDays+'/'+info.days+' priced days'],
        ['Metered export vs 12p',fmt(info.exportVs12pGbp),info.exportVs12pGbpDays+'/'+info.days+' priced days · all export, not battery profit'],
        ['Standing charges',fmt(info.standingUsedGbp??info.standingGbp),(info.standingUsedGbpDays??info.standingGbpDays)+'/'+info.days+' provider dates · estimated where necessary'],
        ['Posted Charge Pack credits',fmt(info.chargePackCreditGbp),info.chargePackCreditGbpDays+' dated credit days · missing credits unknown'],
        ['Weekend Happy Hour',fmt(info.weekendHappyHourCreditGbp??null),'Posted since installation · included in investment recovery'],
        ['Posted redeemed Octopoints',fmt(info.octopointsCreditGbp??null),'Account credit on posting date'],
      ]){
        const tile=document.createElement('div');tile.style.cssText='background:#1a334a;padding:12px;border-radius:9px;overflow-wrap:anywhere';tiles.append(tile);
        paragraph(tile,title,'small');const amount=paragraph(tile,value,'strong');amount.style.cssText='display:block;font-size:1.3rem;margin:5px 0';paragraph(tile,coverage,'small');
      }
      paragraph(output,'Measured import: '+kwh(info.import.kwh)+' ('+info.import.measuredDays+' complete days); measured export: '+kwh(info.export.kwh)+' ('+info.export.measuredDays+' complete days). Import and export subtotals can cover different dates; the P&L uses only matched complete days.');
      if(estimate)paragraph(output,'Supplier-calculated interval estimates include the supplier’s Home/EV low and standard billing categories. They are not final bill amounts, physical EV-meter data or battery savings. Posted credits included in net with standing: '+fmt(info.creditsIncludedInNetWithStandingGbp)+'. Posted credits outside that matched subtotal: '+fmt(info.creditsOutsideNetWithStandingGbp)+'. No future rewards are assumed; historical rewards are retained after switching to Outgoing Agile.');
      if(selection.value==='all')for(const [day,amount] of Object.entries(finance.earlierHappyHourGbp||{}))
        paragraph(output,'Weekend Happy Hour · '+day+' · '+fmt(amount)+' before reporting period · excluded from totals');
      for(const conflict of finance.creditConflicts||[]){
        if(selection.value==='all'||conflict.day.startsWith(selection.value))
          paragraph(output,'Reward reconciliation needed on '+conflict.day+': statement '+fmt(conflict.statementGbp)+'; API '+fmt(conflict.apiGbp)+'. Statement amount retained; no duplicate credited.');
      }
      for(const bill of finance.statements||[]){
        if(selection.value!=='all'&&!(bill.startDay.slice(0,7)<=selection.value&&bill.endDay.slice(0,7)>=selection.value))continue;
        const check=document.createElement('details');output.append(check);
        paragraph(check,'Bill reconciliation · '+bill.startDay+' to '+bill.endDay+' (exclusive end)','summary');
        paragraph(check,'Statement: import '+fmt(bill.importGbp)+' · export '+fmt(bill.exportGbp)+' · standing '+fmt(bill.standingGbp)+' · cost before separate credits '+fmt(bill.importGbp+bill.standingGbp-bill.exportGbp));
        paragraph(check,'Supplier estimate: import '+fmt(bill.estimated.importGbp)+' · export '+fmt(bill.estimated.exportGbp)+' · standing '+fmt(bill.estimated.standingGbp)+' · '+bill.supplierIntervals+'/'+bill.expectedIntervals+' estimated import intervals.');
        paragraph(check,bill.aggregateMatches?'Aggregate amounts match within rounding tolerance; interval costs remain estimates.':'Not fully reconciled. Differences (estimate minus bill): import '+fmt(bill.differences.importGbp)+', export '+fmt(bill.differences.exportGbp)+', standing '+fmt(bill.differences.standingGbp)+'. No estimated prices are promoted to verified costs.');
      }
      const demo=data.batteryDemo;
      if(demo){
        const scenario=selection.value==='all'?demo.lifetime:demo.months.find(x=>x.month===selection.value);
        const section=document.createElement('section');section.style.cssText='border:1px solid #b99047;border-radius:10px;padding:12px;margin:14px 0;background:#302c24';output.append(section);
        paragraph(section,'Historical battery benefit · estimate only','h3');
        if(!scenario?.matchedIntervals)paragraph(section,'No matching power, meter and price intervals for this period.');
        else{
          paragraph(section,scenario.matchedIntervals+'/'+scenario.expectedIntervals+' matched half-hours across '+scenario.matchedDays+'/'+scenario.days+' sampled calendar dates · '+scenario.completeDays+' entirely matched days. Earlier dates without power samples are excluded. Partial coverage may omit costs or benefits.');
          const values=document.createElement('div');values.style.cssText='display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:10px;margin:12px 0';section.append(values);
          for(const [title,value,note] of [
            ['Conditional estimated benefit',fmt(scenario.netGbp),'Not verified battery savings'],
            ['Assumed household import avoided',fmt(scenario.houseAvoidedGbp),kwh(scenario.assumedHouseKwh)+' · EV-billed or observed charging excluded'],
            ['Attributed battery export receipts',fmt(scenario.attributedExportGbp),kwh(scenario.attributedExportKwh)+' · conditional origin'],
            ['Grid charging cost',fmt(scenario.gridChargeCostGbp),kwh(scenario.gridChargeKwh)],
            ['Foregone solar export value',fmt(scenario.solarOpportunityGbp),kwh(scenario.otherChargeKwh)+' · assumed exportable'],
            ['Export uplift vs 12p',fmt(scenario.exportUpliftGbp),'Included in export receipts; do not add again'],
            ['If no household benefit counted',fmt(scenario.netWithoutHouseGbp),'All matched charging debits still included'],
          ]){
            const tile=document.createElement('div');tile.style.cssText='background:#40372b;padding:12px;border-radius:9px;overflow-wrap:anywhere';values.append(tile);
            paragraph(tile,title,'small');const amount=paragraph(tile,value,'strong');amount.style.cssText='display:block;font-size:1.3rem;margin:5px 0';paragraph(tile,note,'small');
          }
          paragraph(section,'Excluded from household benefit: '+kwh(scenario.evExcludedKwh)+' of estimated discharge in EV-billed or observed charging intervals. Physical EV exclusion is not verified. '+scenario.assumedRateIntervals+' matched intervals used an assumed tariff band or a dated rate without interval confirmation.');
          const detail=document.createElement('details');section.append(detail);
          paragraph(detail,'Daily estimated battery benefit','summary');
          const wrap=document.createElement('div');wrap.style.overflowX='auto';detail.append(wrap);
          const table=document.createElement('table');table.style.cssText='width:100%;min-width:640px;border-collapse:collapse';wrap.append(table);
          const header=table.createTHead().insertRow();
          for(const label of ['Calendar day','Coverage','House avoided','Export receipts','Grid charge cost','Solar opportunity','Estimated net']){
            const th=document.createElement('th');th.textContent=label;th.style.cssText='text-align:left;padding:6px';header.append(th);
          }
          const body=table.createTBody();
          for(const d of demo.days.filter(x=>selection.value==='all'||x.day.startsWith(selection.value)).slice().reverse()){
            const row=body.insertRow();
            for(const value of [d.day,d.matchedIntervals+'/'+d.expectedIntervals,fmt(d.houseAvoidedGbp),fmt(d.attributedExportGbp),fmt(d.gridChargeCostGbp),fmt(d.solarOpportunityGbp),fmt(d.netGbp)]){
              const cell=row.insertCell();cell.textContent=value;cell.style.cssText='padding:6px;border-top:1px solid #8b754c';
            }
          }
        }
        const policy=document.createElement('details');section.append(policy);
        paragraph(policy,'How the estimate is calculated','summary');
        for(const assumption of demo.assumptions||[])paragraph(policy,assumption);
        paragraph(section,'Posted Charge Pack rewards and redeemed points remain included in the separate recorded electricity ledger, not added again here. '+demo.forecastReason);
      }
      const cloud=data.foxcloud;
      if(cloud){
        const report=selection.value==='all'?cloud.lifetime:cloud.months.find(x=>x.month===selection.value);
        if(report){
          const section=document.createElement('details');output.append(section);
          section.open=host.dataset.cloudOpen==='true';
          section.addEventListener('toggle',()=>{host.dataset.cloudOpen=String(section.open);});
          paragraph(section,'Inverter daily energy reports','summary');
          if(!cloud.latestRetrievedAt)paragraph(section,'No historical FoxCloud reports imported yet.');
          paragraph(section,'Provider-reported calendar dates; UK midnight assumed for comparison. These are daily aggregates, not half-hourly battery flows. Separate from your supplier ledger.');
          const reportTiles=document.createElement('div');reportTiles.style.cssText='display:grid;grid-template-columns:repeat(auto-fit,minmax(145px,1fr));gap:10px;margin:12px 0';section.append(reportTiles);
          for(const [key,label] of [['charge','Battery charged'],['discharge','Battery discharged'],['load','Inverter site load'],['pv','PV report channel'],['generation','Inverter generation']]){
            const item=report.energy[key],tile=document.createElement('div');
            tile.style.cssText='background:#1a334a;padding:12px;border-radius:9px';reportTiles.append(tile);
            paragraph(tile,label,'small');paragraph(tile,kwh(item.kwh),'strong');paragraph(tile,item.days+'/'+report.days+' reported days','small');
          }
          if(report.pairedChargeDischargeDays>0&&report.energy.charge.days===report.pairedChargeDischargeDays&&report.energy.discharge.days===report.pairedChargeDischargeDays&&report.energy.charge.kwh>0)paragraph(section,'Gross discharge / charge ratio: '+(100*report.energy.discharge.kwh/report.energy.charge.kwh).toFixed(1)+'% · not round-trip efficiency.');
          paragraph(section,'Charge minus discharge: '+kwh(report.chargeMinusDischargeKwh)+' across '+report.pairedChargeDischargeDays+' paired days. This includes changes in stored energy and is not a battery loss measurement.');
          if(report.energy.pv.kwh===0)paragraph(section,'The PV report channel is zero. It may be unsupported; this does not prove zero solar production.');
          for(const dir of ['import','export']){
            const cmp=report.comparison[dir];
            paragraph(section,'Matched calendar days · '+dir+': FoxCloud '+kwh(cmp.inverterKwh)+'; Octopus '+kwh(cmp.meterKwh)+'; difference '+kwh(cmp.differenceKwh)+' ('+cmp.days+' days). Differences may reflect meter scope, time zone or device reporting.');
          }
          const dates=document.createElement('details');section.append(dates);paragraph(dates,'Daily inverter readings','summary');
          const wrap=document.createElement('div');wrap.style.overflowX='auto';dates.append(wrap);
          const table=document.createElement('table');table.style.cssText='width:100%;min-width:650px;border-collapse:collapse';wrap.append(table);
          const header=table.createTHead().insertRow();
          for(const label of ['Date','Charged','Discharged','Load','PV report','Inverter import / meter','Inverter export / meter']){
            const th=document.createElement('th');th.textContent=label;th.style.cssText='text-align:left;padding:6px';header.append(th);
          }
          const body=table.createTBody();
          for(const d of cloud.days.filter(x=>selection.value==='all'||x.day.startsWith(selection.value)).slice().reverse()){
            const tr=body.insertRow();
            for(const value of [d.day,kwh(d.energy.charge),kwh(d.energy.discharge),kwh(d.energy.load),kwh(d.energy.pv),
              kwh(d.energy.import)+' / '+kwh(d.meter.import),kwh(d.energy.export)+' / '+kwh(d.meter.export)]){
              const td=tr.insertCell();td.textContent=value;td.style.cssText='border-top:1px solid #37506a;padding:8px 6px'; 
            }
          }
          const sampleReport=data.foxcloudSamples;
          if(sampleReport){
            const sample=selection.value==='all'?sampleReport.lifetime:sampleReport.months.find(x=>x.month===selection.value);
            const estimates=document.createElement('details');section.append(estimates);
            paragraph(estimates,'Timestamped inverter samples and estimates','summary');
            if(!sample||!sample.days)paragraph(estimates,'No usable timestamped sample history yet.');
            else{
              paragraph(estimates,sample.days+' sampled dates · integrated instantaneous power, requiring 95% daily coverage for energy subtotals. Gaps are not filled.');
              for(const [key,label] of [['charge','Estimated charged'],['discharge','Estimated discharged'],['pv','Estimated PV input'],['meter2','Estimated meter 2 (signed)']]){
                const m=sample.power[key];paragraph(estimates,label+': '+kwh(m.kwh)+' ('+m.days+' qualifying days)');
              }
              paragraph(estimates,'SoC-adjusted reported energy gap: '+kwh(sample.nominalAdjustedGap.value)+' ('+sample.nominalAdjustedGap.days+' paired days; assumes '+sampleReport.nominalCapacityKwh+' kWh nominal capacity). This is an approximate energy imbalance, not verified battery conversion loss.');
              paragraph(estimates,'Meter export during sampled battery discharge: '+kwh(sample.overlapExport.value)+' · '+fmt(sample.overlapRevenue.value)+' across '+sample.overlapIntervals+' eligible intervals. This is total metered export during those periods, not proof of battery origin or incremental battery income.');
            }
          }
          paragraph(section,'Neither export origin, physical EV exclusion nor storage conversion losses can be determined from daily totals alone. No battery financial benefit is inferred here.');
        }
      }
      paragraph(output,'Strict verified battery-only return (separate from calculated combined investment recovery): '+fmt(finance.battery.verifiedSavingsGbp)+'. '+finance.battery.reason+' Posted Charge Pack rewards since installation: '+fmt(finance.battery.knownChargePackRewardsGbp)+'. These count in net energy results and are shown separately from unverified battery savings; do not add them twice. No future rewards are assumed.');
      const table=document.createElement('table');table.style.cssText='width:100%;min-width:730px;border-collapse:collapse';
      const header=table.createTHead().insertRow();
      for(const label of ['End date','Import kWh · recorded cost','Supplier estimate','Export kWh · income','Grid P&L','Vs 12p','Standing¹','Posted credits¹','Net incl. standing & credits²']){const th=document.createElement('th');th.textContent=label;th.style.cssText='text-align:left;padding:6px';header.append(th);}
      const body=table.createTBody();
      for(const d of finance.days.filter(x=>selection.value==='all'||x.day.startsWith(selection.value)).slice().reverse()){
        const tr=body.insertRow();
        for(const value of [d.day,
          kwh(d.import.kwh)+' · '+fmt(d.import.gbp)+' ('+d.import.pricedIntervals+'/'+d.expected+' priced; '+d.import.intervals+' measured)',
          d.supplierEstimate?fmt(d.supplierEstimate.gbp)+' ('+d.supplierEstimate.intervals+'/'+d.expected+' matched) · Home '+fmt(d.supplierEstimate.homeGbp)+' · EV '+fmt(d.supplierEstimate.evGbp):'Unavailable',
          kwh(d.export.kwh)+' · '+fmt(d.export.gbp)+' ('+d.export.pricedIntervals+'/'+d.expected+' priced; '+d.export.intervals+' measured)',
          fmt(d.pnlGbp),fmt(d.exportVs12pGbp),fmt(d.standingUsedGbp??d.standingGbp),fmt(d.accountCreditGbp??d.chargePackCreditGbp),fmt(d.netWithStandingAndCreditsGbp)+(d.netCostContainsEstimate?' · est.':'')]){
          const td=tr.insertCell();td.textContent=value;td.style.cssText='border-top:1px solid #37506a;padding:8px 6px;vertical-align:top';
        }
      }
      tableWrap.append(table);
      paragraph(tableWrap,'¹ Standing charge and documented credits use their provider calendar dates, not the 23:30 energy window. The first installation accounting date may be partial. ² Includes posted account credits only and uses supplier estimates where available; rewards outside matched days are not included in this subtotal.');
    }
    selection.addEventListener('change',render);render();
    const counters=panel.querySelector('[data-counters]');counters.replaceChildren();
    paragraph(counters,data.counterDiagnostics?.note||'No counter history available.');
    for(const d of data.counterDiagnostics?.days||[]){
      const e=d.energy;
      paragraph(counters,d.day+' · '+d.samples+' recorded snapshots · '+d.changes+' non-reset counter changes. '+(e?
        'Solar '+kwh(e.solar)+'; site load '+kwh(e.load)+'; battery charge '+kwh(e.charge)+'; battery discharge '+kwh(e.discharge)+'; inverter import '+kwh(e.import)+'; inverter export '+kwh(e.export)+'; balance residual '+kwh(d.balanceResidualKwh)+'. ':
        'No usable simultaneous counter changes. ')+'Ohme estimated cumulative changes: '+kwh(d.evEstimatedKwh)+'. Not used to price electricity, establish losses, attribute export or subtract EV demand.');
    }
  }
  let historyBusy=false;
  async function history() {
    if(historyBusy)return;
    historyBusy=true;
    let stage='HomeClaw connection';
    const controller=typeof AbortController==='function'?new AbortController():null;
    const timeout=controller?setTimeout(()=>controller.abort(),90000):null;
    try {
      var response = await fetch('/api/accounting',{signal:controller?.signal,cache:'no-store',credentials:'same-origin'});
      stage='Accounting request (HTTP '+response.status+')';
      if (!response.ok) throw new Error('Unavailable');
      stage='Reading accounting data';
      var data = await response.json();
      if (!data.streams || !data.tariffs || !Array.isArray(data.providerDays)) throw new Error('Invalid history');
      const failed=data.reportFailures||[];
      window.FoxDailyDashboardData={
        finance:data.finance||window.FoxDailyDashboardData?.finance,
        stale:!data.finance||!data.investmentRecovery,
        issue:failed.length?'Unavailable reports · '+failed.join(', '):''};
      document.dispatchEvent(new CustomEvent('fox:daily-costs-updated'));
      stage='Battery recovery display';
      if(data.investmentRecovery)window.FoxCalendarPnl?.setRecovery?.(data.investmentRecovery);
      stage='Daily breakdown';
      window.FoxLocalAccounting = {input:{streams:data.streams,tariffs:data.tariffs,
        standingByDay:Object.fromEntries((data.finance?.days||[]).filter(d=>Number.isFinite(d.standingGbp)).map(d=>[d.day,d.standingGbp]))}};

      var days = new Set();
      Object.values(data.streams).forEach(function(rows){rows.forEach(function(r){days.add(dayKey(r.end));});});
      var complete = 0;
      Array.from(days).sort().forEach(function(day){
        var w=window.FoxActualCosts?.windowFor(day);
        if(!w)return;
        var slice=rows=>rows.filter(r=>r.start<w.end&&r.end>w.start);
        var input={streams:Object.fromEntries(Object.entries(data.streams).map(([k,v])=>[k,slice(v)])),
          tariffs:Object.fromEntries(Object.entries(data.tariffs).map(([k,v])=>[k,slice(v)])),
          standingByDay:window.FoxLocalAccounting.input.standingByDay};
        var report = window.FoxCalendarPnl?.recordDay(day,input);
        if (report?.gridBalance.available) complete++;
      });
      document.dispatchEvent(new CustomEvent('fox:local-accounting-updated'));
      historyCounts={complete:complete,periods:data.providerDays.length};connectionSummary();
      stage='Detailed reports';
      renderFinance(data);
      lastLearning=data.householdLearning;renderLearning(lastLearning);

      var status = panel.querySelector('[data-history-status]');
      status.textContent = data.providerDays.length+' matched Octopus reporting periods saved · '+complete+' complete actual-cost accounting days. Recorded investment recovery calculations are separate. Accounting days end at 23:30; adjacent midnight-based records are needed. Missing intervals stay unavailable. The separate financial accounting ledger includes posted account credits in matched-day net results.';
      var box = panel.querySelector('[data-history]');box.replaceChildren();
      ['import','export'].forEach(function(direction){
        var b=data.backfill?.[direction];if(!b?.intervals)return;
        var row=document.createElement('p');
        row.textContent='Historical '+direction+': '+b.intervals+' half-hour readings · '+dayKey(b.start)+' → '+dayKey(b.end-1)+' · '+b.pricedIntervals+' intervals with verified applicable pricing.'+(direction==='import'?' Other import costs await verification of Intelligent charging discounts.':'');
        box.append(row);
      });
      data.providerDays.slice(-7).reverse().forEach(function(d){
        var row = document.createElement('p');
        var pretty = new Intl.DateTimeFormat('en-GB',{timeZone:'Europe/London',day:'numeric',month:'short',hour:'2-digit',minute:'2-digit',hourCycle:'h23'});
        row.textContent = pretty.format(new Date(d.start))+' → '+pretty.format(new Date(d.end))+': import '+d.importKwh.toFixed(3)+' kWh / '+money(d.importCost)+'; export '+d.exportKwh.toFixed(3)+' kWh / '+money(d.exportIncome)+'; energy P&L '+money(d.pnl)+'; standing charge '+money(d.standingCharge)+'; net cost including standing '+money(d.netCostIncludingStanding)+'. Includes all metered import; EV not separated.';
        box.append(row);
      });
      var actual = document.getElementById('foxActualCosts');
      if(actual) {
        actual.querySelectorAll('li').forEach(function(li){
          if(li.textContent.startsWith('Octopus:')) li.textContent='Octopus: dated half-hour meter history connected through HomeClaw.';
          if(li.textContent.startsWith('Fox ESS:')) li.textContent='Fox ESS: live snapshots connected; battery source-cost history not yet verified.';
        });
        actual.querySelectorAll('p').forEach(function(p){
          if(p.textContent.startsWith('Waiting for your hardware')) p.textContent='Local monitoring is connected. Actual grid accounting and recorded investment recovery are shown separately.';
          if(p.textContent.startsWith('Confirmed import rates')) p.textContent='Actual costs use the rate supplied with each historical Octopus interval. Planner defaults and current rates are not used to price past consumption.';
          if(p.id==='foxActualPeriod') p.textContent=p.textContent.replace('No recorded readings connected.','Only complete recorded accounting periods are eligible.');
        });
      }
    } catch(_error) {
      window.FoxDailyDashboardData={...window.FoxDailyDashboardData,stale:true,
        issue:controller?.signal.aborted?'Accounting request timed out':stage+' failed'};
      document.dispatchEvent(new CustomEvent('fox:daily-costs-updated'));
      panel.querySelector('[data-history-status]').textContent='Dated history unavailable or refresh failed. Previously displayed results may be stale; live readings alone cannot calculate battery savings.';
      renderLearning(lastLearning,true);
    } finally {
      if(controller)clearTimeout(timeout);
      historyBusy=false;
    }
  }
  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',history); else history();
  setInterval(history,60000);
}());
