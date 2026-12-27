"""Read-only evening energy estimates conditional on a specified SOC swing."""
import json
import sqlite3
import time
from datetime import datetime
from statistics import median, mean

import accounting
from battery_audit import block, meter, finance


def temperature(db, start):
    for t,p in db.execute('SELECT time,payload FROM snapshots WHERE time BETWEEN ? AND ? ORDER BY time DESC',
                          (start-900,start)):
        r=json.loads(p)['readings'].get('bat_temperature',{})
        if r.get('unit')!='°C' or not accounting.number(r.get('value')):
            continue
        try:
            stamp=datetime.fromisoformat((r.get('last_reported') or r['last_updated']).replace('Z','+00:00'))
            if stamp.tzinfo and start-900 <= stamp.timestamp() <= t:
                return r['value']
        except (KeyError,ValueError,AttributeError):
            continue


def valid(r):
    if not r or r['startPct']-r['endPct']<30 or r['charge']>.1 or r['siteNet']<=0:
        return False
    tolerance=max(.15,.1*r['siteNet'])
    return (abs(r['difference'])<=tolerance and
            abs(r['octImport']-r['foxImport'])+abs(r['octExport']-r['foxExport'])<=tolerance)


def estimate(history, opening, closing, temp):
    """Rows are opening %, closing %, opening Celsius or None, inferred kWh."""
    if len(history)<10:
        return None
    pool=history
    mode='SOC'
    if temp is not None:
        measured=[r for r in history if r[2] is not None]
        if len(measured)>=10:
            pool=measured
            mode='SOC+temperature'
    def distance(r):
        return abs(opening-r[0])+abs(closing-r[1])+(2*abs(temp-r[2]) if mode!='SOC' else 0)
    def predict(rows):
        return (opening-closing)*median(kwh/(a-b) for a,b,_,kwh in rows)
    neighbours=sorted(reversed(pool),key=distance)[:7]
    return predict(history),predict(neighbours),mode


def score(rows):
    for i,(a,b,temp,kwh) in enumerate(rows):
        prediction=estimate(rows[:i],a,b,temp)
        if prediction:
            base,adaptive,mode=prediction
            yield abs(base-kwh),abs(adaptive-kwh),mode


def evenings(db,now,archive=None):
    streams=accounting.read(db)['streams']
    imp,exp=(meter(streams[k]) for k in ('gridImport','gridExport'))
    series={k:[] for k in ('soc','charge','discharge','load','meter2','import','export')}
    for t,k,v in db.execute('SELECT time,metric,value FROM foxcloud_samples ORDER BY time'):
        if k in series and accounting.number(v):
            series[k].append((t,v))
    days=sorted({finance.london_date(t) for t in imp if t<now})
    for day in days:
        end=finance.boundary(day)
        if end>now:
            continue
        start=end-8*3600
        r=block(series,imp,exp,start,end)
        if valid(r):
            temp=temperature(db,start)
            if temp is None and archive:
                temp=next((v for t,v in archive if start-900<=t<=start),None)
            yield day,(r['startPct'],r['endPct'],temp,r['siteNet'])


def run(db,now,archive=None):
    rows=[row for _,row in evenings(db,now,archive)]
    print('15:30–23:30 UK | eligible evenings',len(rows),'with opening temperature',sum(r[2] is not None for r in rows))
    errors=list(score(rows))
    print('Earlier evenings only | known SOC endpoints | mean absolute error kWh')
    for label in ('all','SOC','SOC+temperature'):
        pairs=[(x,y) for x,y,m in errors if label in ('all',m)]
        print(label,len(pairs),'median model / adaptive',
              [round(mean(col),3) for col in zip(*pairs)] if pairs else 'pending')
    print('Conditional reconstruction only. No capacity, tariff, payback or control changes.')


if __name__=='__main__':
    import sys
    archive=None
    if sys.argv[1:]==['--temperatures']:
        archive=sorted(json.load(sys.stdin),reverse=True)
    with sqlite3.connect('file:/data/readings.sqlite3?mode=ro',uri=True) as db:
        db.execute('BEGIN')
        run(db,time.time(),archive)
