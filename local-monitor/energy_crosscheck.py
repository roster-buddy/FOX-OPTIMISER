"""Read-only comparison of Fox daily kWh, sampled power and HA counters."""
from datetime import date, datetime, timedelta
import json
import sqlite3
from statistics import median
import time

import accounting
from battery_audit import meter
from financial_adapter import civil_start
from foxcloud_samples import integrate
from household_learning import zero_flow_slots

KEYS = ('charge','discharge','import','export','load')
DAY = timedelta(days=1)


def compare(db, day, grid):
    start, stop = civil_start(day), civil_start(day+DAY)
    daily = dict(db.execute('SELECT metric,kwh FROM foxcloud_daily WHERE day=?',(str(day),)))
    samples = {}
    quiet = []
    for key in KEYS:
        pts = db.execute('SELECT time,value FROM foxcloud_samples WHERE metric=? AND time BETWEEN ? AND ? ORDER BY time',
                         (key,start-450,stop+450)).fetchall()
        if key in ('charge','discharge','load'):
            quiet.append(zero_flow_slots(pts,start,stop))
        energy,seconds,_ = integrate(pts,start,stop)
        if seconds != stop-start or not accounting.number(energy) or key not in daily:
            return None
        samples[key]=energy
    if set.intersection(*quiet):
        return None
    octopus={}
    for key,values in grid.items():
        times=range(start,stop,1800)
        if all(t in values for t in times):
            octopus[key]=sum(values[t] for t in times)
    return daily,samples,octopus


def counters(db,day):
    start=civil_start(day)
    values={k:{} for k in ('charge_energy','discharge_energy','battery_throughput')}
    for t,payload in db.execute('SELECT time,payload FROM snapshots WHERE time BETWEEN ? AND ? ORDER BY time',
                                (start-900,start+DAY.total_seconds()+900)):
        readings=json.loads(payload).get('readings',{})
        for key,series in values.items():
            r=readings.get(key,{})
            try:
                stamp=datetime.fromisoformat((r.get('last_reported') or r['last_updated']).replace('Z','+00:00'))
                scale={'kWh':1,'Wh':.001}[r['unit']]
                if stamp.tzinfo and 0<=t-stamp.timestamp()<=900 and accounting.number(r['value']):
                    series[stamp.timestamp()]=r['value']*scale
            except (KeyError,TypeError,ValueError,AttributeError):
                continue
    return values


def change(series,start,stop):
    if not series:
        return 'unavailable'
    a,b=[min(series,key=lambda t:abs(t-edge)) for edge in (start,stop)]
    if max(abs(a-start),abs(b-stop))>360:
        return 'missing endpoint'
    points=[series[t] for t in sorted(series) if a<=t<=b]
    if any(y<x for x,y in zip(points,points[1:])):
        return 'reset or decrease'
    return round(series[b]-series[a],3)


def review(db,day,now):
    h=accounting.read(db)
    grid={k:meter(h['streams']['grid'+k.title()]) for k in ('import','export')}
    dates=[date.fromisoformat(d) for d, in db.execute('SELECT DISTINCT day FROM foxcloud_daily ORDER BY day')
           if civil_start(date.fromisoformat(d)+DAY)<=now]
    matched={}
    for d in dates:
        result=compare(db,d,grid)
        if result:
            matched[d]=result
    print('UK midnight days with continuous samples and reports',len(matched),'of',len(dates))
    print('kWh | Fox daily / sampled / daily minus sampled / median absolute daily gap')
    for k in KEYS:
        if not matched:
            break
        pairs=[(r[k],s[k]) for r,s,_ in matched.values()]
        a,b=map(sum,zip(*pairs))
        print(k,*[round(x,3) for x in (a,b,a-b,median(abs(x-y) for x,y in pairs))])
        if k in grid:
            rows=[(r[k],s[k],o[k]) for r,s,o in matched.values() if k in o]
            print('  Matched meter days',len(rows),'Fox daily / sampled / Octopus kWh',
                  *[round(sum(v),3) for v in zip(*rows)])
    print(day,'Fox daily / sampled / Octopus kWh')
    if day in matched:
        for k in KEYS:
            print(k,*[round(r[k],3) if k in r else '-' for r in matched[day]])
    else:
        print('Incomplete or suspected outage')
    print('HA counter changes kWh | 05:30–23:30 / 15:30–23:30 / 23:00–23:30')
    end=civil_start(day+DAY)-1800
    for k,series in counters(db,day).items():
        print(k,*[change(series,end-n*1800,end) for n in (36,16,1)],sep=' | ')
    print('Counter endpoints within six minutes. Fox sources may share sensors. No efficiency inferred.')


if __name__=='__main__':
    import argparse
    parser=argparse.ArgumentParser()
    parser.add_argument('day',type=date.fromisoformat)
    with sqlite3.connect('file:/data/readings.sqlite3?mode=ro',uri=True) as db:
        db.execute('BEGIN')
        review(db,parser.parse_args().day,time.time())
