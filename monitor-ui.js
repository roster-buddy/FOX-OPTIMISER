/* Local monitor only: never loaded by the public GitHub Pages entry point. */
(function () {
  'use strict';
  var panel = document.createElement('section');
  panel.style.cssText = 'max-width:1074px;margin:16px auto;padding:20px;background:#122234;color:#edf5ff;border:1px solid #37506a;border-radius:14px;font:16px system-ui';
  panel.innerHTML = '<h2>HomeClaw measured readings</h2><p data-status>Connecting…</p><div data-readings></div><p>Monitoring only · Octopus retains battery control. Cloud readings can lag. Household battery savings and payback await verified charging costs, losses and house-only energy.</p><h3>Recorded Octopus costs and earnings</h3><p data-history-status>Loading dated meter records…</p><div data-history></div>';
  document.body.prepend(panel);
  var labels = {solar:'Solar power',load:'Site load (EV scope not yet verified)',soc:'Battery charge',charge:'Battery charging',discharge:'Battery discharging',import:'Grid import',export:'Grid export',import_rate:'Current import rate',export_rate:'Current export rate',ev_power:'Ohme EV charging power',ev_energy_estimated:'Ohme estimated EV energy (cumulative since helper setup, not today’s total)'};
  labels.ev_charge_slots = 'Ohme reported charge slots (times only; dates not supplied)';
  var ohmeAvailable = false;
  async function refresh() {
    try {
      var response = await fetch('/api/live', {cache:'no-store',credentials:'same-origin'});
      if (!response.ok) throw new Error('Connection failed');
      var data = await response.json();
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
        var value = key === 'ev_charge_slots' && typeof r.value === 'string' ? r.value : typeof r.value === 'number' ? r.value+' '+(r.unit || '') : 'Unavailable';
        row.textContent = labels[key]+': '+value+(stale ? ' (sensor timestamp stale/unknown)' : '')+(stamp ? ' · reported '+new Date(stamp).toLocaleTimeString() : '');
        box.append(row);
      });
    } catch (_error) {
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
      if(name.textContent==='Home Assistant') {value.textContent='Local monitor configured';note.textContent='Connection status shown above';}
      if(name.textContent==='Fox ESS EVO10') {value.textContent='Live snapshots';note.textContent='Battery savings history still unverified';}
      if(name.textContent==='Octopus / Ohme') {value.textContent='Octopus meter history';note.textContent=ohmeAvailable?'Ohme power connected; EV energy estimated':'Ohme readings unavailable';}
    });
  }
  document.addEventListener('click',function(event){if(event.target.closest('#foxDashboardNav, .fox-dashboard-shortcut'))setTimeout(connectionSummary,0);});
  function dayKey(t) {
    var p = Object.fromEntries(date.formatToParts(new Date(t)).map(function(x){return [x.type,x.value];}));
    return p.year+'-'+p.month+'-'+p.day;
  }
  async function history() {
    try {
      var response = await fetch('/api/accounting',{cache:'no-store',credentials:'same-origin'});
      if (!response.ok) throw new Error('Unavailable');
      var data = await response.json();
      if (!data.streams || !data.tariffs || !Array.isArray(data.providerDays)) throw new Error('Invalid history');
      window.FoxLocalAccounting = {input:{streams:data.streams,tariffs:data.tariffs}};
      var days = new Set();
      Object.values(data.streams).forEach(function(rows){rows.forEach(function(r){days.add(dayKey(r.end));});});
      var complete = 0;
      Array.from(days).sort().forEach(function(day){
        var report = window.FoxCalendarPnl?.recordDay(day,window.FoxLocalAccounting.input);
        if (report?.gridBalance.available) complete++;
      });
      document.dispatchEvent(new CustomEvent('fox:local-accounting-updated'));
      historyCounts={complete:complete,periods:data.providerDays.length};connectionSummary();
      var status = panel.querySelector('[data-history-status]');
      status.textContent = data.providerDays.length+' matched Octopus reporting periods saved · '+complete+' complete accounting days in the calendar. Calendar days end at 23:30; adjacent midnight-based records are needed. Missing intervals stay unavailable. Standing charges are separate. Charge Pack credits are not included.';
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
          if(p.textContent.startsWith('Waiting for your hardware')) p.textContent='Local monitoring is connected. Complete grid accounting uses dated Octopus half-hour records; battery benefits remain unavailable.';
          if(p.textContent.startsWith('Confirmed import rates')) p.textContent='Actual costs use the rate supplied with each historical Octopus interval. Planner defaults and current rates are not used to price past consumption.';
          if(p.id==='foxActualPeriod') p.textContent=p.textContent.replace('No recorded readings connected.','Only complete recorded accounting periods are eligible.');
        });
      }
    } catch(_error) {
      panel.querySelector('[data-history-status]').textContent='Dated history unavailable or refresh failed. Previously displayed results may be stale; live readings alone cannot calculate battery savings.';
    }
  }
  if(document.readyState==='loading') document.addEventListener('DOMContentLoaded',history); else history();
  setInterval(history,60000);
}());
