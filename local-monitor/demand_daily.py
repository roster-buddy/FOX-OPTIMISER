"""Local typical demand profiles for comparison with the solar forecast."""
from collections import Counter
from datetime import date, datetime
import json
from pathlib import Path

import accounting
import overnight_target
import household_learning as learning
from solar_report import UK, DAY, slots


def forecast(history, solar):
    day = date.fromisoformat(solar['day'])
    if learning.absence_dates(history['confirmedAbsences'], day, day+DAY):
        return dict(day=str(day), status='confirmed absence', intervals=[])
    kind = 'weekday' if day.weekday() < 5 else 'weekend'
    rows = []
    for t in slots(day):
        local = datetime.fromtimestamp(t, UK)
        index = local.hour*2 + local.minute//30
        pv = solar['halfHours'][str(t)]
        row = dict(start=t, solarKwh=pv, loadKwh=None, windowDays=None)
        for window in (42, 90, 365):
            profile = history['learningWindows'][str(window)]['profiles'][kind][index]
            load = profile['medianKwh']
            if load is not None:
                row.update(loadKwh=load, windowDays=window, samples=profile['samples'],
                           shortfallKwh=max(0,load-pv), surplusKwh=max(0,pv-load))
                break
        rows.append(row)
    usable = [r for r in rows if r['loadKwh'] is not None]
    complete = len(usable) == len(rows)
    result = dict(day=str(day), status='complete' if complete else 'partial', kind=kind,
                  intervals=rows, coverage=len(usable), expected=len(rows),
                  windows=dict(Counter(r['windowDays'] for r in usable)),
                  coveredLoadKwh=sum(r['loadKwh'] for r in usable) if usable else None)
    for key in ('loadKwh','shortfallKwh','surplusKwh'):
        result[key] = sum(r[key] for r in rows) if complete else None
    return result


def save(db, store, solar, now, absence_path=Path('/data/household_absences.json')):
    target = date.fromisoformat(solar['day'])
    if target != now.astimezone(UK).date()+DAY:
        raise ValueError('Solar forecast is not for tomorrow')
    history = learning.report(db, accounting.read(db), now.timestamp(),
                              confirmed_absences=learning.load_absences(absence_path))
    current = store.execute('SELECT detail FROM latest WHERE day=?',
                            (str(now.astimezone(UK).date()),)).fetchone()
    today = forecast(history,json.loads(current[0])) if current else None
    result = forecast(history, solar)
    result['batterySimulation'] = overnight_target.scenarios(result, solar)
    result['solarIssued'] = solar['issued']
    result['issued'] = now.isoformat()
    with store:
        store.execute('CREATE TABLE IF NOT EXISTS demand_latest(day TEXT PRIMARY KEY, detail TEXT)')
        if today:
            store.execute('INSERT OR REPLACE INTO demand_latest VALUES (?,?)',
                          (today['day'],json.dumps(today,allow_nan=False)))
        store.execute('INSERT OR REPLACE INTO demand_latest VALUES (?,?)',
                      (str(target), json.dumps(result, allow_nan=False)))
    print('Typical household demand excluding known EV slots', target, result['status'])
    if result['intervals']:
        print('Covered half-hours',result['coverage'],'of',result['expected'],
              '| lookback days and counts',result['windows'])
        if result['status'] == 'complete':
            print('Load / shortfall after solar / surplus before storage kWh',
                  *[round(result[k],3) for k in ('loadKwh','shortfallKwh','surplusKwh')])
        else:
            print('Covered slots only kWh',result['coveredLoadKwh'])
    print('Simulation only | 10 kWh | assumed 95% each way | no EV, export or extra cheap slots')
    for name, plan in result['batterySimulation'].items():
        if plan['status'] == 'modelled':
            print(name, 'solar | target 05:30 / SOC 19:00 / SOC 23:30 (%)',
                  plan['target0530Pct'], plan['soc1900Pct'], plan['soc2330Pct'])
        else:
            print(name, plan['status'])
    return result
