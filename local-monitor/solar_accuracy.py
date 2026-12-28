"""Score saved predictions against external Meter 2 without revising past forecasts."""
from datetime import date, datetime
import json
import math
from statistics import mean
import sqlite3
from solar_report import DAY, UK, civil_start, readings, slots, periods


def prediction(raw, day, times, final):
    try:
        data=json.loads(raw)
        issued=datetime.fromisoformat(data['solarIssued' if final else 'issued'])
        if issued.tzinfo is None or data['day']!=str(day):
            return None
        local=issued.astimezone(UK)
        if local.date()!=day-DAY or local.hour<19:
            return None
        profile=data['solarProfile' if final else 'halfHours']
        values=[profile[str(t)] for t in times]
        if all(type(v) in (float,int) and math.isfinite(v) and v>=0 for v in values):
            return sum(values)
    except (KeyError,TypeError,ValueError,OverflowError):
        return None


def save(store,actual,today):
    bounds=(str(today-90*DAY),str(today))
    evening=dict(store.execute('SELECT day,detail FROM forecasts WHERE day>=? AND day<?',bounds))
    final={}
    if store.execute("SELECT 1 FROM sqlite_master WHERE name='strategy_history'").fetchone():
        final=dict(store.execute("SELECT day,plan FROM strategy_history WHERE stage='final' AND day>=? AND day<?",bounds))
    rows=[]
    for key in sorted(set(evening)|set(final),reverse=True):
        day=date.fromisoformat(key)
        # Same UTC window as calibration. Compare identical hours on both sides.
        times=[t for t in slots(day) if 3<=t//3600%24<22]
        first=prediction(evening.get(key),day,times,False)
        last=prediction(final.get(key),day,times,True)
        if first is None and last is None:
            continue
        missing=sum(t not in actual for t in times)
        measured=None if missing else sum(actual[t] for t in times)
        split={}
        if not missing:
            for label,part in zip(('morning','afternoon'),periods(times)):
                split[label]=dict(actual=sum(actual[t] for t in part),
                                  evening=prediction(evening.get(key),day,part,False),
                                  final=prediction(final.get(key),day,part,True))
        rows.append(dict(day=key,evening=first,final=last,actual=measured,missing=missing,split=split))
    windows=[]
    for n in (7,30,90):
        complete=[r for r in rows if r['day']>=str(today-n*DAY) and r['actual'] is not None]
        errors=[r['evening']-r['actual'] for r in complete if r['evening'] is not None]
        paired=[r for r in complete if r['evening'] is not None and r['final'] is not None]
        def mae(field):
            return mean(abs(r[field]-r['actual']) for r in paired) if paired else None
        split=[]
        for source in ('evening','final'):
            for label in ('morning','afternoon'):
                parts=[r['split'][label] for r in complete if r[source] is not None]
                if parts:
                    diffs=[p[source]-p['actual'] for p in parts]
                    split.append(dict(source=source,period=label,count=len(parts),
                                      bias=mean(diffs),mae=mean(map(abs,diffs))))
        windows.append(dict(split=split,days=n,count=len(errors),mae=mean(map(abs,errors)) if errors else None,
                            bias=mean(errors) if errors else None,paired=len(paired),
                            pairedEvening=mae('evening'),pairedFinal=mae('final')))
    report=dict(asOf=str(today),windows=windows,rows=rows)
    with store:
        store.execute('CREATE TABLE IF NOT EXISTS solar_accuracy(id INTEGER PRIMARY KEY, detail TEXT)')
        store.execute('INSERT OR REPLACE INTO solar_accuracy VALUES(1,?)',(json.dumps(report,allow_nan=False),))
    return report


if __name__=='__main__':
    today=datetime.now(UK).date()
    with sqlite3.connect('file:/data/readings.sqlite3?mode=ro',uri=True) as db, \
            sqlite3.connect('file:/data/solar_forecasts.sqlite3?mode=rw',uri=True,timeout=15) as store:
        actual=readings(db,civil_start(today-90*DAY),civil_start(today))
        report=save(store,actual,today)
        print('Solar forecast errors (kWh)',json.dumps(report['windows'],indent=2))
        for row in report['rows'][:7]:
            print(row)
