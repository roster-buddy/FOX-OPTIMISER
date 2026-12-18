/* Local monitor only: never loaded by the public GitHub Pages entry point. */
(function () {
  'use strict';
  var panel = document.createElement('section');
  panel.style.cssText = 'max-width:1074px;margin:16px auto;padding:20px;background:#122234;color:#edf5ff;border:1px solid #37506a;border-radius:14px;font:16px system-ui';
  panel.innerHTML = '<h2>HomeClaw measured readings</h2><p data-status>Connecting…</p><div data-readings></div><p>Monitoring only · Octopus retains battery control. Cloud readings can lag. Financial calendar and payback remain unavailable until historical accounting is connected and verified.</p>';
  document.body.prepend(panel);
  var labels = {solar:'Solar power',load:'Site load (EV scope not yet verified)',soc:'Battery charge',charge:'Battery charging',discharge:'Battery discharging',import:'Grid import',export:'Grid export',import_rate:'Current import rate',export_rate:'Current export rate'};
  async function refresh() {
    try {
      var response = await fetch('/api/live', {cache:'no-store',credentials:'same-origin'});
      if (!response.ok) throw new Error('Connection failed');
      var data = await response.json();
      var age = data.fetched_at ? Math.floor(Date.now()/1000-data.fetched_at) : null;
      panel.querySelector('[data-status]').textContent = data.connected && age !== null && age < 180 ? 'Home Assistant connected · last read '+age+' seconds ago' : 'Connection unavailable or stale · '+(data.error || 'waiting for a new reading');
      var box = panel.querySelector('[data-readings]');
      box.replaceChildren();
      Object.keys(labels).forEach(function (key) {
        var r = (data.readings || {})[key] || {};
        var row = document.createElement('p');
        var stamp = r.last_reported || r.last_updated;
        var stale = !stamp || Date.now()-Date.parse(stamp) > 20*60*1000;
        var value = typeof r.value === 'number' ? r.value+' '+(r.unit || '') : 'Unavailable';
        row.textContent = labels[key]+': '+value+(stale ? ' (sensor timestamp stale/unknown)' : '')+(stamp ? ' · reported '+new Date(stamp).toLocaleTimeString() : '');
        box.append(row);
      });
    } catch (_error) {
      panel.querySelector('[data-status]').textContent = 'Local connector unavailable. Previously shown readings may be stale.';
    }
  }
  refresh();
  setInterval(refresh, 30000);
}());
