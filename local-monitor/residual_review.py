"""Compare historical residual-energy readings without rewriting telemetry."""
from bisect import bisect_left
from datetime import datetime, timezone
import json
import sqlite3
from statistics import median

import accounting
from financial_adapter import london_date


def pairs(cloud, reports):
    """One independent pair per Fox timestamp, closest HA report within 90 s."""
    times = sorted(cloud)
    result = {}
    for t,value in reports.items():
        i = bisect_left(times,t)
        for stamp in times[max(0,i-1):i+1]:
            gap = abs(t-stamp)
            if gap<=90 and (stamp not in result or gap<result[stamp][0]):
                result[stamp] = (gap,value)
    return [(cloud[t],v) for t,(_,v) in result.items()]


def reports(db):
    seen = {}
    for t,payload in db.execute('SELECT time,payload FROM snapshots ORDER BY time'):
        try:
            r=json.loads(payload)['readings']['battery_residual_energy']
            stamp=datetime.fromisoformat((r.get('last_reported') or r['last_updated']).replace('Z','+00:00'))
            factor={'kWh':1,'Wh':.001}[r['unit']]
            if (stamp.tzinfo and 0<=t-stamp.timestamp()<=900
                    and accounting.number(r['value']) and r['value']>=0):
                seen[stamp.timestamp()]=r['value']*factor
        except (ValueError,TypeError,KeyError,AttributeError):
            continue
    return seen


def review(db):
    cloud,soc={},{}
    for t,k,v in db.execute("SELECT time,metric,value FROM foxcloud_samples WHERE metric IN ('soc','residual')"):
        if accounting.number(v) and v>=0:
            (cloud if k=='residual' else soc)[t]=v
    ha=reports(db)
    matched=pairs(cloud,ha)
    for label,data in [('Fox stored',cloud),('HA kWh',ha)]:
        print(label,'count / distinct',len(data),len(set(data.values())))
        if data:
            print('  min / median / max',min(data.values()),median(data.values()),max(data.values()))
    print('Pairs within 90 seconds',len(matched))
    ratios=[v/x for x,v in matched if x>0 and v>0]
    if ratios:
        print('Median HA / Fox ratio',round(median(ratios),3))
        for scale in (1,100):
            print('Fox x',scale,'median absolute gap kWh',round(median(abs(x*scale-v) for x,v in matched),5))
    print('SOC band | samples | Fox median | x100 candidate | 22 Dec x100 candidate')
    for lo,hi in [(0,5),(5,20),(20,40),(40,60),(60,80),(80,95),(95,101)]:
        group=[(t,v) for t,v in cloud.items() if lo<=soc.get(t,-1)<hi]
        if not group:
            continue
        typical=median(v for _,v in group)
        dec=[100*v for t,v in group if str(london_date(t))=='2026-12-22']
        print(lo,hi-1,len(group),round(typical,5),round(100*typical,3),
              round(median(dec),3) if dec else '-',sep=' | ')
    print('22 Dec UK | SOC | stored | x100 candidate kWh')
    for t in sorted(cloud):
        local=datetime.fromtimestamp(t,timezone.utc)
        if local.date().isoformat()=='2026-12-22' and local.hour==23 and local.minute<=35:
            print(local.strftime('%H:%M:%S'),soc.get(t,'-'),cloud[t],round(100*cloud[t],3))
    print('Scale candidates only. No capacity, efficiency or ledger changes.')


if __name__=='__main__':
    with sqlite3.connect('file:/data/readings.sqlite3?mode=ro',uri=True) as db:
        db.execute('BEGIN')
        review(db)
